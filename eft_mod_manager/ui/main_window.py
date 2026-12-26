"""主窗口：本地 Mod 清单、已下载 Mod 分类、Forge 在线库与版本迁移。"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from PyQt6.QtCore import QSettings, Qt, QThread, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from eft_mod_manager.constants import (
    APP_NAME,
    APP_SUBTITLE,
    APP_VERSION,
    DEFAULT_SPT_VERSION,
    FORGE_API_DOCS_URL,
    FORGE_MODS_URL,
    ORG_NAME,
)
from eft_mod_manager.core.forge_api import (
    ForgeApiError,
    ForgeMod,
    ForgeVersion,
    ForgeVersionCompat,
    get_mod_versions,
    get_version_file_tree,
    search_mods,
)
from eft_mod_manager.core.mod_downloader import (
    DownloadedMod,
    DownloadedLibrary,
    download_forge_version,
    load_library,
    save_library,
)
from eft_mod_manager.core.modlist import (
    SIDE_LABELS,
    CheckResult,
    InstalledMod,
    ModListDocument,
    ModRequirement,
    build_document,
    check_requirements,
    format_mod_list_text,
    load_mod_list,
    requirements_from_installed,
    save_mod_list,
    scan_installed_mods,
    summarize_results,
)
from eft_mod_manager.core.snapshots import list_snapshots, load_snapshot, save_snapshot
from eft_mod_manager.core.version_detect import VersionInfo, detect_from_deployment
from eft_mod_manager.core.version_match import (
    best_compatible_version,
    classify_versions,
    matches_constraint,
    parse_spt_version,
)
from eft_mod_manager.ui.theme import apply_theme  # noqa: F401 - 保证主题模块可导入
from eft_mod_manager.ui.widgets import FieldCard, LogConsole, Sidebar, TitleBar


class ModLookupWorker(QThread):
    """后台查询 Forge 版本信息与文件树，避免阻塞界面。"""

    finished_lookup = pyqtSignal(object, str)

    def __init__(self, query: str, spt_version: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.query = query
        self.spt_version = spt_version
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            mods, _total = search_mods(self.query, per_page=50)
            rows: list[tuple[ForgeMod, list[ForgeVersionCompat]]] = []
            for mod in mods[:30]:
                if self._cancel.is_set():
                    break
                versions = get_mod_versions(mod.id)
                trees: dict[int, list[str]] = {}
                best = best_compatible_version(versions, self.spt_version)
                if best is not None and not self._cancel.is_set():
                    try:
                        trees[best.id] = get_version_file_tree(mod.id, best.id)
                    except ForgeApiError:
                        pass
                compat = classify_versions(versions[:8], self.spt_version, file_trees=trees)
                rows.append((mod, compat))
            self.finished_lookup.emit(rows, "")
        except Exception as exc:  # noqa: BLE001 - 交给界面显示
            self.finished_lookup.emit([], str(exc))


class DownloadWorker(QThread):
    """后台下载单个 Forge Mod 版本。"""

    status = pyqtSignal(float, str)
    finished_download = pyqtSignal(object, str)

    def __init__(
        self,
        mod: ForgeMod,
        version: ForgeVersion,
        download_dir: Path,
        known_side: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.mod = mod
        self.version = version
        self.download_dir = download_dir
        self.known_side = known_side
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            item = download_forge_version(
                self.mod,
                self.version,
                self.download_dir,
                known_side=self.known_side,
                on_progress=lambda p, s: self.status.emit(p, s),
                cancel_check=self._cancel.is_set,
            )
            self.finished_download.emit(item, "")
        except Exception as exc:  # noqa: BLE001
            self.finished_download.emit(None, str(exc))


class MigrationCheckWorker(QThread):
    """后台逐项校验清单中的 Mod 是否兼容目标 SPT 版本。"""

    item_done = pyqtSignal(int, str, str, str)  # row, target_version, status, reason
    progress = pyqtSignal(int, int, str)  # done, total, current_mod_name
    finished_check = pyqtSignal(int, int)  # ok_count, bad_count

    def __init__(self, reqs: list[ModRequirement], spt_version: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.reqs = list(reqs)
        self.spt = spt_version
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        ok_count = bad_count = 0
        total = len(self.reqs)
        for row, req in enumerate(self.reqs):
            if self._cancel.is_set():
                break
            self.progress.emit(row, total, req.name)
            try:
                m = re.search(r"#(\d+)", req.note or "")
                mod_id = int(m.group(1)) if m else None
                if mod_id is None:
                    match = MainWindow._find_forge_mod(req)
                    mod_id = match.id if match else None
                version = None
                reason = "Forge 未找到对应 Mod"
                if mod_id is not None:
                    versions = get_mod_versions(mod_id)
                    version = best_compatible_version(versions, self.spt)
                    if version is None:
                        constraints = sorted({v.spt_version_constraint for v in versions if v.spt_version_constraint})
                        reason = f"无兼容 SPT {self.spt} 的版本（已有：{', '.join(constraints[:4]) or '未知'}）"
                    else:
                        _, reason = matches_constraint(version.spt_version_constraint, self.spt)
            except Exception as exc:  # noqa: BLE001
                version = None
                reason = f"查询失败：{exc}"
            self.item_done.emit(row, version.version if version else "-", "✓ 可下载" if version else "✗ 不兼容", reason)
            if version:
                ok_count += 1
            else:
                bad_count += 1
            self.progress.emit(row + 1, total, req.name)
        self.finished_check.emit(ok_count, bad_count)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} · {APP_SUBTITLE}")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(1180, 760)
        self.resize(1320, 840)
        self.settings = QSettings(ORG_NAME, APP_NAME)

        self.installed_mods: list[InstalledMod] = []
        self.check_results: list[CheckResult] = []
        self.imported_requirements: list[ModRequirement] = []
        self.current_snapshot_name: str = ""
        self.downloaded_library: DownloadedLibrary = DownloadedLibrary()
        self._recent_downloaded: set[str] = set()
        self.lookup_rows: list[tuple[ForgeMod, list[ForgeVersionCompat]]] = []
        self.lookup_worker: ModLookupWorker | None = None
        self.download_worker: DownloadWorker | None = None
        self.check_worker: MigrationCheckWorker | None = None
        self.download_dir = self._default_download_dir()
        self.mod_manifest_path = self._default_manifest_path()
        self.mod_manifest_dirty = False
        self._manifest_load_failed = False
        self._adopted_signature = str(self.settings.value("adopted_signature", "") or "")
        self._close_requested = False

        self._build_ui()
        self._connect_signals()
        self._load_settings()
        self._load_manifest_into_table()
        self._update_adopt_button_state(self.installed_mods)
        self._refresh_snapshots()
        self._refresh_downloaded_library()
        self._on_nav_changed()
        self._fit_pair_height(self.installed_client_table, self.installed_server_table)
        self._fit_pair_height(self.downloaded_client_table, self.downloaded_server_table)
        self._fit_migration_table()
        self._sync_scroll_height()

    # ---------------- 基础路径 ----------------

    @staticmethod
    def _default_download_dir() -> Path:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "EFT MOD Manager" / "downloads"

    @staticmethod
    def _default_manifest_path() -> Path:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "EFT MOD Manager" / "mod_list.json"

    # ---------------- UI 构建 ----------------

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(8, 8, 8, 8)
        root = QFrame()
        root.setObjectName("root")
        outer.addWidget(root)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        self.titlebar = TitleBar()
        self.titlebar.minimize_clicked.connect(self.showMinimized)
        self.titlebar.maximize_clicked.connect(self._toggle_maximize)
        self.titlebar.close_clicked.connect(self.close)
        root_layout.addWidget(self.titlebar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        root_layout.addLayout(body, 1)
        self.sidebar = Sidebar()
        body.addWidget(self.sidebar)

        content = QFrame()
        content.setObjectName("content")
        body.addWidget(content, 1)
        c_layout = QVBoxLayout(content)
        c_layout.setContentsMargins(18, 14, 18, 14)
        c_layout.setSpacing(12)

        scroll = QScrollArea()
        self.scroll_area = scroll
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.pages = QStackedWidget()
        # 宽度铺满，高度按各页实际内容，超出时可滚动、到底无多余空白
        self.pages.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        scroll.setWidget(self.pages)
        c_layout.addWidget(scroll, 1)

        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFixedHeight(14)
        self.progress_label = QLabel("准备就绪")
        self.progress_label.setObjectName("statusLabel")
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setObjectName("danger")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setFixedWidth(84)
        bar.addWidget(self.progress, 3)
        bar.addWidget(self.progress_label, 2)
        bar.addWidget(self.cancel_btn)
        c_layout.addLayout(bar)

        self.log_console = LogConsole()
        self.log_console.setMaximumHeight(118)
        c_layout.addWidget(self.log_console, 0)

        self._build_local_page()
        self._build_downloaded_page()
        self._build_online_page()

    def _card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        return card

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def _section(self, layout: QVBoxLayout, title: str) -> None:
        label = QLabel(title)
        label.setObjectName("sectionTitle")
        layout.addSpacing(2)
        layout.addWidget(label)

    def _button(self, text: str, primary: bool = False, tooltip: str = "") -> QPushButton:
        btn = QPushButton(text)
        btn.setObjectName("primary" if primary else "secondary")
        if tooltip:
            btn.setToolTip(tooltip)
        return btn

    def _table(self, headers: tuple[str, ...], widths: tuple[int, ...]) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        for idx, width in enumerate(widths):
            table.setColumnWidth(idx, width)
        return table

    def _build_local_page(self) -> None:
        p = QWidget()
        p.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        lay = QVBoxLayout(p)
        self._section(lay, "1. 已部署目录扫描（自动忽略离线版自带组件）")
        self.game_dir = FieldCard(
            "游戏版本目录",
            "选择已解压好的 SPT 目录（含 EscapeFromTarkov.exe），如 E:\\EFT\\1.3.5.1.48982",
            kind="dir",
            placeholder="如 E:\\EFT\\1.3.5.1.48982",
        )
        lay.addWidget(self.game_dir)
        row = QHBoxLayout()
        self.scan_btn = self._button("扫描已安装 Mod", True)
        self.adopt_btn = self._button("设为常用清单")
        self.export_installed_btn = self._button("导出扫描结果 JSON…")
        self.scan_summary = QLabel("尚未扫描")
        self.scan_summary.setObjectName("hint")
        self.scan_summary.setWordWrap(True)
        row.addWidget(self.scan_btn)
        row.addWidget(self.adopt_btn)
        row.addWidget(self.export_installed_btn)
        row.addWidget(self.scan_summary, 1)
        lay.addLayout(row)
        self.adopt_hint = QLabel("")
        self.adopt_hint.setObjectName("hint")
        lay.addWidget(self.adopt_hint)
        split_row = QHBoxLayout()
        split_row.setSpacing(12)
        lay.addLayout(split_row)
        self.installed_client_table, self.installed_client_label = self._add_column(
            split_row, "客户端 Mod", ("Mod 名称", "版本", "路径"), (170, 90, 240)
        )
        self.installed_server_table, self.installed_server_label = self._add_column(
            split_row, "服务端 Mod", ("Mod 名称", "版本", "路径"), (170, 90, 240)
        )

        self._section(lay, "2. 我的常用 Mod 清单（程序缓存快照 · 直接选择加载）")
        snap_row = QHBoxLayout()
        snap_row.addWidget(QLabel("已保存的清单快照"))
        self.snapshot_combo = QComboBox()
        self.snapshot_combo.setMinimumWidth(320)
        self.load_snapshot_btn = self._button("加载所选缓存", True, "直接加载之前扫描/导入时自动保存的清单，无需导出 JSON")
        self.save_snapshot_btn = self._button("把当前清单存为缓存", False, "把当前清单立即保存到程序缓存，换版本后可直接加载")
        snap_row.addWidget(self.snapshot_combo, 1)
        snap_row.addWidget(self.load_snapshot_btn)
        snap_row.addWidget(self.save_snapshot_btn)
        lay.addLayout(snap_row)

        mrow = QHBoxLayout()
        self.import_btn = self._button("导入清单 JSON…")
        self.save_btn = self._button("保存清单")
        self.add_row_btn = self._button("添加一行")
        self.del_row_btn = self._button("删除选中")
        self.export_manifest_btn = self._button("导出清单 JSON…")
        for b in (self.import_btn, self.save_btn, self.add_row_btn, self.del_row_btn, self.export_manifest_btn):
            mrow.addWidget(b)
        mrow.addStretch(1)
        lay.addLayout(mrow)
        self.manifest_table = QTableWidget(0, 4)
        self.manifest_table.setHorizontalHeaderLabels(("Mod 名称", "端", "期望版本", "Forge Mod ID"))
        self.manifest_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.manifest_table.verticalHeader().setVisible(False)
        for idx, width in enumerate((240, 90, 130, 120)):
            self.manifest_table.setColumnWidth(idx, width)
        self.manifest_table.itemChanged.connect(self._on_manifest_changed)
        lay.addWidget(self.manifest_table)
        self.manifest_summary = QLabel(f"清单文件：{self.mod_manifest_path}")
        self.manifest_summary.setObjectName("hint")
        lay.addWidget(self.manifest_summary)

        self._section(lay, "3. 对照当前已安装 Mod 检查")
        crow = QHBoxLayout()
        self.check_btn = self._button("检查当前安装", True)
        self.check_summary = QLabel("尚未检查")
        self.check_summary.setObjectName("hint")
        self.check_summary.setWordWrap(True)
        crow.addWidget(self.check_btn)
        crow.addWidget(self.check_summary, 1)
        lay.addLayout(crow)
        self.check_table = self._table(("Mod", "端", "状态", "说明"), (220, 70, 100, 380))
        lay.addWidget(self.check_table)
        self.pages.addWidget(p)

    def _add_column(
        self, row_layout: QHBoxLayout, title: str,
        headers: tuple[str, ...], widths: tuple[int, ...],
    ) -> tuple[QTableWidget, QLabel]:
        """在给定的水平行布局中创建一列（标题 + 表格）。"""
        col = QVBoxLayout()
        label = QLabel(title)
        label.setObjectName("sectionTitle")
        col.addWidget(label)
        table = self._table(headers, widths)
        col.addWidget(table)
        row_layout.addLayout(col, 1)
        return table, label

    @staticmethod
    def _table_height(table: QTableWidget, rows: int, *, min_rows: int = 3, max_height: int = 320) -> int:
        row_h = max(28, table.verticalHeader().defaultSectionSize())
        header_h = table.horizontalHeader().height()
        return min(header_h + max(rows, min_rows) * row_h + 4, max_height)

    def _fit_pair_height(self, left: QTableWidget, right: QTableWidget, *, min_rows: int = 3) -> None:
        floor = max(180, int(self.scroll_area.viewport().height() * 0.38))
        height = max(
            floor,
            self._table_height(left, left.rowCount(), min_rows=min_rows),
            self._table_height(right, right.rowCount(), min_rows=min_rows),
        )
        left.setFixedHeight(height)
        right.setFixedHeight(height)
        self._sync_scroll_height()

    def _fit_migration_table(self) -> None:
        floor = max(110, int(self.scroll_area.viewport().height() * 0.22))
        height = max(floor, self._table_height(self.migration_table, self.migration_table.rowCount(), min_rows=2, max_height=400))
        self.migration_table.setFixedHeight(height)
        self._sync_scroll_height()

    def _build_downloaded_page(self) -> None:
        p = QWidget()
        p.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        lay = QVBoxLayout(p)
        info = QLabel(
            "一步闭环：从程序缓存或 JSON 加载旧版清单 → 设置目标 SPT 版本并校验 → 下载兼容项 → "
            "勾选已下载 Mod 一键部署进游戏目录。"
        )
        info.setObjectName("hint")
        info.setWordWrap(True)
        lay.addWidget(info)

        # ---- 第一层：目标版本 + 程序缓存清单 ----
        card = self._card()
        r = QHBoxLayout(card)
        r.setContentsMargins(16, 12, 16, 12)
        r.addWidget(QLabel("目标 SPT 版本"))
        self.migration_spt = QComboBox()
        self.migration_spt.setEditable(True)
        self.migration_spt.addItems(("5.0.0", "4.1.7", "4.1.6", "4.0.12", "3.11.4"))
        self.migration_spt.setCurrentText(DEFAULT_SPT_VERSION)
        self.migration_spt.setFixedWidth(140)
        r.addWidget(self.migration_spt)
        r.addSpacing(16)
        r.addWidget(QLabel("程序缓存清单"))
        self.migration_snapshot_combo = QComboBox()
        self.migration_snapshot_combo.setMinimumWidth(300)
        self.migration_load_snapshot_btn = self._button("加载缓存清单")
        r.addWidget(self.migration_snapshot_combo, 1)
        r.addWidget(self.migration_load_snapshot_btn)
        lay.addWidget(card)

        # ---- 第二层：校验 ----
        self._section(lay, "1. 换版本迁移：导入旧清单 → 校验")
        card = self._card()
        r = QHBoxLayout(card)
        r.setContentsMargins(16, 12, 16, 12)
        self.migration_import_btn = self._button("导入旧版清单 JSON…")
        self.migration_check_btn = self._button("校验全部", True)
        r.addWidget(self.migration_import_btn)
        r.addWidget(self.migration_check_btn)
        r.addStretch(1)
        lay.addWidget(card)
        self.migration_summary = QLabel("尚未加载清单")
        self.migration_summary.setObjectName("hint")
        self.migration_summary.setWordWrap(True)
        lay.addWidget(self.migration_summary)
        self.migration_table = QTableWidget(0, 6)
        self.migration_table.setHorizontalHeaderLabels(("选择", "Mod 名称", "端", "目标版本", "兼容状态", "说明"))
        self.migration_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.migration_table.verticalHeader().setVisible(False)
        for idx, width in enumerate((50, 210, 70, 110, 100, 280)):
            self.migration_table.setColumnWidth(idx, width)
        lay.addWidget(self.migration_table)

        # ---- 第三层：下载目录与下载按钮 ----
        card = self._card()
        r = QHBoxLayout(card)
        r.setContentsMargins(16, 12, 16, 12)
        r.addWidget(QLabel("下载保存目录"))
        self.download_dir_input = QLineEdit(str(self.download_dir))
        self.pick_download_dir_btn = self._button("浏览…")
        self.refresh_downloaded_btn = self._button("刷新已下载")
        self.migration_download_btn = self._button("下载选中（仅兼容项）", True)
        r.addWidget(self.download_dir_input, 1)
        r.addWidget(self.pick_download_dir_btn)
        r.addWidget(self.refresh_downloaded_btn)
        r.addWidget(self.migration_download_btn)
        lay.addWidget(card)

        # ---- 已下载 Mod + 一键部署 ----
        self._section(lay, "2. 已下载 Mod")
        dl_row = QHBoxLayout()
        dl_row.setSpacing(12)
        lay.addLayout(dl_row)
        self.downloaded_client_table, self.downloaded_client_label = self._add_column(
            dl_row, "客户端 Mod", ("选", "Mod 名称", "版本", "SPT 约束", "文件"), (35, 140, 70, 85, 190)
        )
        self.downloaded_server_table, self.downloaded_server_label = self._add_column(
            dl_row, "服务端 Mod", ("选", "Mod 名称", "版本", "SPT 约束", "文件"), (35, 140, 70, 85, 190)
        )
        # 部署按钮紧邻已下载表格，勾选后直接部署
        deploy_action_row = QHBoxLayout()
        deploy_action_row.addWidget(QLabel("部署目标游戏目录"))
        self.deploy_game_dir = QLineEdit()
        self.deploy_game_dir.setPlaceholderText("如 E:\\EFT\\1.3.5.1.48982（含 BepInEx 与 SPT 目录）")
        self.pick_deploy_dir_btn = self._button("浏览…")
        self.deploy_selected_btn = self._button("部署选中到游戏目录", True)
        deploy_action_row.addWidget(self.deploy_game_dir, 1)
        deploy_action_row.addWidget(self.pick_deploy_dir_btn)
        deploy_action_row.addWidget(self.deploy_selected_btn)
        lay.addLayout(deploy_action_row)
        deploy_summary_row = QHBoxLayout()
        self.deploy_summary = QLabel("")
        self.deploy_summary.setObjectName("hint")
        deploy_summary_row.addWidget(self.deploy_summary, 1)
        lay.addLayout(deploy_summary_row)
        self.downloaded_summary = QLabel("0 个")
        self.downloaded_summary.setObjectName("hint")
        lay.addWidget(self.downloaded_summary)
        self.pages.addWidget(p)

    def _build_online_page(self) -> None:
        p = QWidget()
        p.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        lay = QVBoxLayout(p)
        card = self._card()
        r = QHBoxLayout(card)
        r.setContentsMargins(16, 12, 16, 12)
        r.addWidget(QLabel("当前 SPT 版本"))
        self.spt_version_input = QComboBox()
        self.spt_version_input.setEditable(True)
        self.spt_version_input.addItems(("5.0.0", "4.1.7", "4.1.6", "4.0.12", "3.11.4"))
        self.spt_version_input.setCurrentText(DEFAULT_SPT_VERSION)
        self.spt_version_input.setFixedWidth(140)
        self.forge_query = QLineEdit()
        self.forge_query.setPlaceholderText("搜索 Forge Mod 名称（留空显示热门 Mod）")
        self.forge_search_btn = self._button("查询 Forge", True)
        self.forge_link = QLabel("Forge 官方 Mod 站")
        self.forge_link.setObjectName("link")
        self.forge_link.setCursor(Qt.CursorShape.PointingHandCursor)
        r.addWidget(self.spt_version_input)
        r.addWidget(self.forge_query, 1)
        r.addWidget(self.forge_search_btn)
        r.addWidget(self.forge_link)
        lay.addWidget(card)
        self.online_summary = QLabel("输入关键词或直接点「查询 Forge」；版本一致的 Mod 会跳过重复检查。")
        self.online_summary.setObjectName("hint")
        self.online_summary.setWordWrap(True)
        lay.addWidget(self.online_summary)
        self.online_table = self._table(
            ("Mod 名称", "最新兼容版本", "SPT 约束", "端", "状态", "作者"), (210, 110, 110, 70, 110, 120)
        )
        lay.addWidget(self.online_table, 1)
        hrow = QHBoxLayout()
        self.download_selected_btn = self._button("下载选中 Mod（自动匹配当前 SPT 版本）", True)
        hrow.addWidget(self.download_selected_btn)
        hrow.addStretch(1)
        lay.addLayout(hrow)
        self.pages.addWidget(p)

    # ---------------- 信号连接 ----------------

    def _connect_signals(self) -> None:
        self.sidebar.nav_group.idClicked.connect(self._on_nav_changed)
        self.scan_btn.clicked.connect(self._on_scan)
        self.adopt_btn.clicked.connect(self._on_adopt_installed)
        self.export_installed_btn.clicked.connect(self._on_export_installed)
        self.import_btn.clicked.connect(self._on_import_manifest)
        self.load_snapshot_btn.clicked.connect(self._on_load_snapshot)
        self.save_snapshot_btn.clicked.connect(self._on_save_snapshot)
        self.save_btn.clicked.connect(self._on_save_manifest)
        self.add_row_btn.clicked.connect(self._add_manifest_row)
        self.del_row_btn.clicked.connect(self._delete_manifest_rows)
        self.export_manifest_btn.clicked.connect(self._on_export_manifest)
        self.check_btn.clicked.connect(self._on_check_manifest)
        self.pick_download_dir_btn.clicked.connect(self._on_pick_download_dir)
        self.refresh_downloaded_btn.clicked.connect(self._refresh_downloaded_library)
        self.pick_deploy_dir_btn.clicked.connect(self._on_pick_deploy_dir)
        self.deploy_selected_btn.clicked.connect(self._on_deploy_selected)
        self.forge_search_btn.clicked.connect(self._on_forge_search)
        self.forge_query.returnPressed.connect(self._on_forge_search)
        self.forge_link.linkActivated.connect(lambda _url: QDesktopServices.openUrl(QUrl(FORGE_MODS_URL)))
        self.download_selected_btn.clicked.connect(self._on_download_selected_online)
        self.migration_import_btn.clicked.connect(self._on_migration_import)
        self.migration_load_snapshot_btn.clicked.connect(self._on_migration_load_snapshot)
        self.migration_check_btn.clicked.connect(self._on_migration_check)
        self.migration_download_btn.clicked.connect(self._on_migration_download)
        self.cancel_btn.clicked.connect(self._on_cancel)

    def _on_nav_changed(self, *_args) -> None:
        key = next((k for k, b in self.sidebar.buttons.items() if b.isChecked()), "local")
        index = {"local": 0, "downloaded": 1, "online": 2}.get(key, 0)
        self.pages.setCurrentIndex(index)
        self._sync_scroll_height()

    def _sync_scroll_height(self) -> None:
        """让滚动区高度贴合当前页内容，滚动到底正好是最后一行，不多出空白。"""
        key = next((k for k, b in self.sidebar.buttons.items() if b.isChecked()), "local")
        if key == "online":
            # 在线库页不整页滚动：表格内部滚动，下载按钮固定在表格下方
            self.pages.setFixedHeight(max(1, self.scroll_area.viewport().height()))
            return
        current = self.pages.currentWidget()
        self.pages.setFixedHeight(max(1, current.sizeHint().height()))

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._fit_pair_height(self.installed_client_table, self.installed_server_table)
        self._fit_pair_height(self.downloaded_client_table, self.downloaded_server_table)
        self._fit_migration_table()
        self._sync_scroll_height()

    # ---------------- 本地清单 ----------------

    @staticmethod
    def _installed_signature(mods: list[InstalledMod]) -> str:
        """用于检测已安装 Mod 是否发生增删（不依赖界面状态）。"""
        import hashlib

        raw = "\n".join(
            f"{m.name}|{m.side}|{m.version}"
            for m in sorted(mods, key=lambda x: (x.name.lower(), x.side, x.version))
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _update_adopt_button_state(self, mods: list[InstalledMod]) -> None:
        if not self._adopted_signature:
            self.adopt_btn.setEnabled(bool(mods))
            self.adopt_btn.setText("设为常用清单")
            self.adopt_btn.setToolTip(
                "用当前扫描到的已安装 Mod 替换「我的常用 Mod 清单」"
                if mods
                else "请先扫描已安装 Mod，再设为常用清单"
            )
            self.adopt_hint.setText("")
            return
        changed = bool(mods) and self._installed_signature(mods) != self._adopted_signature
        self.adopt_btn.setEnabled(changed)
        self.adopt_btn.setText("更新常用清单（有增删）" if changed else "✓ 已同步常用清单")
        self.adopt_btn.setToolTip(
            "检测到已安装 Mod 有新增或删除，点击更新「我的常用 Mod 清单」"
            if changed
            else "常用清单已与当前扫描结果同步（重新扫描后若有 Mod 增删会自动启用）"
        )
        self.adopt_hint.setText(
            "● 已安装 Mod 有变化，可点击「更新常用清单（有增删）」同步"
            if changed
            else "✓ 常用清单已是最新，无需重复设置（重新扫描后自动检测 Mod 增删）"
        )

    def _on_scan(self) -> None:
        path = self.game_dir.value()
        if not path or not path.is_dir():
            QMessageBox.information(self, "请选择目录", "请先选择已解压好的 SPT 游戏版本目录。")
            return
        try:
            mods = scan_installed_mods(path)
            builtin = len(scan_installed_mods(path, include_builtin=True)) - len(mods)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "扫描失败", str(exc))
            return
        self.installed_mods = mods
        self._update_adopt_button_state(mods)
        client_mods = [m for m in mods if m.side in ("client", "both", "any")]
        server_mods = [m for m in mods if m.side in ("server", "both", "any")]
        self._fill_installed_column(self.installed_client_table, client_mods)
        self._fill_installed_column(self.installed_server_table, server_mods)
        self.installed_client_label.setText(f"客户端 Mod（{len(client_mods)}）")
        self.installed_server_label.setText(f"服务端 Mod（{len(server_mods)}）")
        self._fit_pair_height(self.installed_client_table, self.installed_server_table)
        suffix = f"（已忽略 {builtin} 个内置组件）" if builtin else ""
        self.scan_summary.setText(f"发现 {len(mods)} 个第三方 Mod{suffix}")
        self.log_console.append(f"扫描完成：{path} → {len(mods)} 个第三方 Mod{suffix}", "ok")
        detected_spt = ""
        if self.game_dir.value():
            self.settings.setValue("game_dir", str(self.game_dir.value()))
            info = detect_from_deployment(self.game_dir.value())
            if info.spt:
                self.spt_version_input.setCurrentText(info.spt[:5] if len(info.spt) >= 5 else info.spt)
                detected_spt = info.spt
                self.log_console.append(f"从部署目录识别到 SPT 版本：{info.spt}", "info")
        # 扫描结果自动存入程序缓存，换版本后可直接加载，无需导出 JSON
        snap = self._save_current_snapshot(
            label=f"扫描 {detected_spt or '未识别版本'}",
            reqs=requirements_from_installed(mods),
            game_version=path.name,
        )
        self.log_console.append(f"已自动保存到程序缓存：{snap.name}", "info")

    @staticmethod
    def _fill_installed_column(table: QTableWidget, mods: list[InstalledMod]) -> None:
        table.setRowCount(0)
        for mod in mods:
            row = table.rowCount()
            table.insertRow(row)
            for col, value in enumerate((mod.name, mod.version, mod.path)):
                table.setItem(row, col, QTableWidgetItem(value))

    def _on_adopt_installed(self) -> None:
        reqs = requirements_from_installed(self.installed_mods)
        self._populate_manifest(reqs)
        self.mod_manifest_dirty = True
        self._on_save_manifest()
        self._save_current_snapshot(label="设为常用清单")
        self._adopted_signature = self._installed_signature(self.installed_mods)
        self.settings.setValue("adopted_signature", self._adopted_signature)
        self._update_adopt_button_state(self.installed_mods)
        self.log_console.append(f"已将 {len(reqs)} 个 Mod 设为常用清单", "ok")

    def _on_export_installed(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "导出扫描结果", "", "JSON (*.json)")
        if path:
            doc = build_document(requirements_from_installed(self.installed_mods))
            save_mod_list(Path(path), doc)

    def _populate_manifest(self, reqs: list[ModRequirement]) -> None:
        self.manifest_table.blockSignals(True)
        self.manifest_table.setRowCount(0)
        for req in reqs:
            row = self.manifest_table.rowCount()
            self.manifest_table.insertRow(row)
            forge_id = ""
            m = re.search(r"#(\d+)", req.note or "")
            if m:
                forge_id = m.group(1)
            for col, value in enumerate((req.name, req.side, req.version, forge_id)):
                self.manifest_table.setItem(row, col, QTableWidgetItem(value))
        self.manifest_table.blockSignals(False)
        self.manifest_summary.setText(f"当前清单：{len(reqs)} 条 · {self.mod_manifest_path}")

    def _load_manifest_into_table(self) -> None:
        if not self.mod_manifest_path.is_file():
            return
        try:
            doc = load_mod_list(self.mod_manifest_path)
        except ValueError as exc:
            self._manifest_load_failed = True
            self.log_console.append(f"读取常用 Mod 清单失败：{exc}", "warn")
            return
        self._manifest_load_failed = False
        self._populate_manifest(doc.mods)

    def _collect_manifest(self) -> list[ModRequirement]:
        reqs: list[ModRequirement] = []
        for row in range(self.manifest_table.rowCount()):
            name = (self.manifest_table.item(row, 0).text() if self.manifest_table.item(row, 0) else "").strip()
            if not name:
                continue
            side = (self.manifest_table.item(row, 1).text() if self.manifest_table.item(row, 1) else "any").strip()
            version = (self.manifest_table.item(row, 2).text() if self.manifest_table.item(row, 2) else "").strip()
            forge_id = (self.manifest_table.item(row, 3).text() if self.manifest_table.item(row, 3) else "").strip()
            note = f"Forge Mod #{forge_id}" if forge_id.isdigit() else ""
            reqs.append(ModRequirement(name=name, side=side, version=version, note=note))
        return reqs

    def _on_manifest_changed(self, *_args) -> None:
        self.mod_manifest_dirty = True

    def _add_manifest_row(self) -> None:
        row = self.manifest_table.rowCount()
        self.manifest_table.insertRow(row)
        for col in range(4):
            self.manifest_table.setItem(row, col, QTableWidgetItem(""))
        self.mod_manifest_dirty = True

    def _delete_manifest_rows(self) -> None:
        for row in sorted({i.row() for i in self.manifest_table.selectedIndexes()}, reverse=True):
            self.manifest_table.removeRow(row)
        self.mod_manifest_dirty = True

    def _on_import_manifest(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "导入 Mod 清单 JSON", "", "JSON (*.json)")
        if not path:
            return
        try:
            doc = load_mod_list(Path(path))
        except ValueError as exc:
            QMessageBox.warning(self, "导入失败", str(exc))
            return
        self._populate_manifest(doc.mods)
        self.mod_manifest_dirty = True
        self._on_save_manifest()
        self._save_current_snapshot(
            label=f"导入 {Path(path).stem}",
            reqs=doc.mods,
            game_version=doc.game_version or (self.game_dir.value().name if self.game_dir.value() else ""),
        )
        self.log_console.append(f"已导入清单：{len(doc.mods)} 条 ← {path}", "ok")
        self.imported_requirements = doc.mods
        self._populate_migration_table(doc.mods)

    # ---------------- 程序缓存快照 ----------------

    def _refresh_snapshots(self, preferred: str = "") -> None:
        snaps = list_snapshots()
        fallback_version = self.game_dir.value().name if self.game_dir.value() else ""
        labels = {
            s.name: (
                s.display_text
                if s.game_version
                else f"{fallback_version or s.spt_version or '未知版本'} · 客户端 {s.client_count} / 服务端 {s.server_count}"
            )
            for s in snaps
        }
        # 最终显示名相同的只保留一份，避免下拉出现重复条目
        seen_labels: set[str] = set()
        unique_snaps: list = []
        for s in snaps:
            if labels[s.name] in seen_labels:
                continue
            seen_labels.add(labels[s.name])
            unique_snaps.append(s)
        snaps = unique_snaps
        self.snapshot_combo.blockSignals(True)
        self.snapshot_combo.clear()
        for snap in snaps:
            self.snapshot_combo.addItem(labels[snap.name], snap.name)
        if preferred:
            idx = self.snapshot_combo.findData(preferred)
            if idx >= 0:
                self.snapshot_combo.setCurrentIndex(idx)
        self.snapshot_combo.blockSignals(False)
        self.migration_snapshot_combo.blockSignals(True)
        self.migration_snapshot_combo.clear()
        for snap in snaps:
            self.migration_snapshot_combo.addItem(labels[snap.name], snap.name)
        if preferred:
            idx = self.migration_snapshot_combo.findData(preferred)
            if idx >= 0:
                self.migration_snapshot_combo.setCurrentIndex(idx)
        self.migration_snapshot_combo.blockSignals(False)

    def _save_current_snapshot(
        self,
        *,
        label: str = "",
        reqs: list[ModRequirement] | None = None,
        game_version: str = "",
    ):
        reqs = reqs if reqs is not None else self._collect_manifest()
        if not game_version:
            game_dir = self.game_dir.value()
            game_version = game_dir.name if game_dir else str(self.settings.value("game_version", ""))
        return save_snapshot(
            reqs,
            label=label or "当前清单",
            game_version=game_version,
            spt_version=self.spt_version_input.currentText().strip(),
        )

    def _on_save_snapshot(self) -> None:
        before = len(list_snapshots())
        snap = self._save_current_snapshot(label="手动保存")
        self._refresh_snapshots(snap.name)
        if len(list_snapshots()) == before:
            self.log_console.append(f"清单与已有缓存一致，无需重复保存：{snap.display_text}", "info")
        else:
            self.log_console.append(f"已保存清单到程序缓存：{snap.display_text}（{len(snap.mods)} 条）", "ok")

    def _on_load_snapshot(self, name: str | None = None) -> None:
        key = name or self.snapshot_combo.currentData()
        if not key:
            QMessageBox.information(self, "暂无缓存", "程序缓存中还没有清单快照，请先扫描或保存一份。")
            return
        snap = load_snapshot(key)
        if snap is None:
            QMessageBox.warning(self, "加载失败", f"未找到缓存快照：{key}")
            return
        self.current_snapshot_name = snap.name
        self._populate_manifest(snap.mods)
        self.imported_requirements = snap.mods
        self._populate_migration_table(snap.mods)
        self.mod_manifest_dirty = True
        idx = self.snapshot_combo.findData(snap.name)
        if idx >= 0:
            self.snapshot_combo.setCurrentIndex(idx)
        self.log_console.append(f"已从程序缓存加载清单：{snap.name}（{len(snap.mods)} 条）", "ok")

    def _on_migration_load_snapshot(self) -> None:
        key = self.migration_snapshot_combo.currentData()
        if not key:
            QMessageBox.information(self, "暂无缓存", "程序缓存中还没有清单快照。")
            return
        snap = load_snapshot(key)
        if snap is None:
            return
        self.imported_requirements = snap.mods
        self._populate_migration_table(snap.mods)
        self.migration_summary.setText(
            f"已从程序缓存加载 {len(snap.mods)} 条（{snap.name}）；设置目标 SPT 版本后点「校验全部」"
        )
        self.log_console.append(f"迁移页已加载缓存清单：{snap.name}（{len(snap.mods)} 条）", "ok")

    def _on_save_manifest(self) -> None:
        doc = build_document(self._collect_manifest())
        try:
            save_mod_list(self.mod_manifest_path, doc)
        except OSError as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self.mod_manifest_dirty = False
        self.manifest_summary.setText(f"当前清单：{len(doc.mods)} 条 · 已保存 ✓")

    def _on_export_manifest(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "导出清单 JSON", "", "JSON (*.json)")
        if path:
            save_mod_list(Path(path), build_document(self._collect_manifest()))

    def _on_check_manifest(self) -> None:
        results = check_requirements(self._collect_manifest(), self.installed_mods)
        self.check_results = results
        self.check_table.setRowCount(0)
        for res in results:
            row = self.check_table.rowCount()
            self.check_table.insertRow(row)
            for col, value in enumerate(
                (res.requirement.name, res.requirement.side, res.status, res.message)
            ):
                self.check_table.setItem(row, col, QTableWidgetItem(value))
        self.check_table.setFixedHeight(
            self._table_height(self.check_table, self.check_table.rowCount(), min_rows=4, max_height=400)
        )
        self._sync_scroll_height()
        summary = summarize_results(results)
        self.check_summary.setText(
            f"共 {summary['total']} 条：已安装 {summary['installed']}，未安装 {summary['missing']}，"
            f"部分 {summary['partial']}，版本不一致 {summary['version_mismatch']}"
        )

    # ---------------- 已下载库 ----------------

    def _on_pick_download_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择下载保存目录", str(self.download_dir))
        if chosen:
            self.download_dir = Path(chosen)
            self.download_dir_input.setText(str(chosen))
            self.settings.setValue("download_dir", str(chosen))
            self._refresh_downloaded_library()

    def _refresh_downloaded_library(self) -> None:
        self.download_dir = Path(self.download_dir_input.text().strip() or self._default_download_dir())
        self.downloaded_library = load_library(self.download_dir)
        client = self.downloaded_library.by_side("client")
        server = self.downloaded_library.by_side("server")
        self._fill_downloaded_column(self.downloaded_client_table, client)
        self._fill_downloaded_column(self.downloaded_server_table, server)
        if self._recent_downloaded:
            for table in (self.downloaded_client_table, self.downloaded_server_table):
                for row in range(table.rowCount()):
                    item = table.item(row, 0)
                    if item is not None and str(item.data(Qt.ItemDataRole.UserRole)) in self._recent_downloaded:
                        item.setCheckState(Qt.CheckState.Checked)
            self._recent_downloaded.clear()
        self.downloaded_client_label.setText(f"客户端 Mod（{len(client)}）")
        self.downloaded_server_label.setText(f"服务端 Mod（{len(server)}）")
        self.downloaded_summary.setText(
            f"客户端 {len(client)} 个 · 服务端 {len(server)} 个（算法去重后共 {len(self.downloaded_library.mods)} 个）"
        )
        self._fit_pair_height(self.downloaded_client_table, self.downloaded_server_table)

    @staticmethod
    def _fill_downloaded_column(table: QTableWidget, items: list[DownloadedMod]) -> None:
        table.setRowCount(0)
        for mod in items:
            row = table.rowCount()
            table.insertRow(row)
            chk = QTableWidgetItem("")
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(Qt.CheckState.Unchecked)
            chk.setData(Qt.ItemDataRole.UserRole, mod.file_path)
            table.setItem(row, 0, chk)
            for col, value in enumerate(
                (mod.name, mod.version, mod.spt_version_constraint, mod.file_path), start=1
            ):
                table.setItem(row, col, QTableWidgetItem(value))

    def _on_pick_deploy_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "选择部署目标游戏目录", self.deploy_game_dir.text())
        if chosen:
            self.deploy_game_dir.setText(chosen)
            self.settings.setValue("deploy_game_dir", chosen)

    @staticmethod
    def _checked_downloaded_paths(table: QTableWidget) -> list[Path]:
        paths: list[Path] = []
        for row in range(table.rowCount()):
            item = table.item(row, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                paths.append(Path(str(item.data(Qt.ItemDataRole.UserRole) or "")))
        return paths

    def _on_deploy_selected(self) -> None:
        from eft_mod_manager.core.deploy_mods import deploy_mod_archive, inspect_deploy_conflicts

        game_dir = Path(self.deploy_game_dir.text().strip())
        if not game_dir.is_dir():
            QMessageBox.information(self, "请选择游戏目录", "请先选择已部署好的 SPT 游戏版本目录。")
            return
        paths = self._checked_downloaded_paths(self.downloaded_client_table) + \
            self._checked_downloaded_paths(self.downloaded_server_table)
        if not paths:
            QMessageBox.information(self, "未选择", "请先勾选要部署的已下载 Mod。")
            return
        # 部署前预检已存在文件，让用户决定是否备份
        conflicts = []
        for path in paths:
            if not path.is_file():
                continue
            info = inspect_deploy_conflicts(path, game_dir)
            if info.has_conflict:
                conflicts.append(info)
        backup, skip_existing = True, False
        if conflicts:
            total = sum(len(c.existing_files) for c in conflicts)
            sample = "\n".join(f"• {c.archive.name}：{', '.join(c.existing_files[:3])}" for c in conflicts[:5])
            if total > 15:
                sample += f"\n… 以及另外 {total - 15} 个文件"
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("检测到已存在文件")
            box.setText(
                f"选中的 {len(conflicts)} 个 Mod 将覆盖游戏目录中已存在的 {total} 个文件：\n\n{sample}\n\n"
                "请选择处理方式："
            )
            btn_backup = box.addButton("备份后覆盖（推荐）", QMessageBox.ButtonRole.AcceptRole)
            btn_overwrite = box.addButton("直接覆盖（不备份）", QMessageBox.ButtonRole.DestructiveRole)
            btn_skip = box.addButton("跳过已存在文件", QMessageBox.ButtonRole.ActionRole)
            btn_cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            clicked = box.clickedButton()
            if clicked is None or clicked is btn_cancel:
                self.log_console.append("已取消部署", "info")
                return
            if clicked == btn_skip:
                backup, skip_existing = False, True
            elif clicked == btn_overwrite:
                backup, skip_existing = False, False
            else:
                backup, skip_existing = True, False
        ok_count = 0
        for path in paths:
            if not path.is_file():
                self.log_console.append(f"跳过：归档不存在 {path}", "warn")
                continue
            res = deploy_mod_archive(path, game_dir, backup=backup, skip_existing=skip_existing)
            if res.ok:
                ok_count += 1
                extra = f"，已备份 {res.files_backed_up} 个旧文件" if res.files_backed_up else ""
                if res.skipped:
                    extra += f"，跳过 {len(res.skipped)} 个已存在文件"
                self.log_console.append(
                    f"已部署 {path.name} → {game_dir}（{res.files_written} 个文件{extra}）", "ok"
                )
            else:
                self.log_console.append(f"部署失败 {path.name}：{res.error}", "error")
        if ok_count:
            self.deploy_summary.setText(f"本次已部署 {ok_count} 个 Mod 到 {game_dir}")
        self.settings.setValue("deploy_game_dir", str(game_dir))

    # ---------------- Forge 在线查询与下载 ----------------

    def _current_spt_version(self) -> str:
        return self.spt_version_input.currentText().strip() or DEFAULT_SPT_VERSION

    def _on_forge_search(self) -> None:
        if self.lookup_worker and self.lookup_worker.isRunning():
            self.log_console.append("已有查询任务正在进行，请稍候", "warn")
            return
        query = self.forge_query.text().strip()
        spt = self._current_spt_version()
        self.online_summary.setText(f"正在查询 Forge（SPT {spt}）…")
        self.lookup_worker = ModLookupWorker(query, spt, self)
        self.lookup_worker.finished_lookup.connect(self._on_lookup_finished)
        self.lookup_worker.start()

    def _on_lookup_finished(self, rows: list, err: str) -> None:
        self.lookup_worker = None
        if err:
            self.online_summary.setText(f"Forge 查询失败：{err}")
            self.log_console.append(f"Forge 查询失败：{err}", "error")
            return
        self.lookup_rows = rows
        self.online_table.setRowCount(0)
        spt = self._current_spt_version()
        for mod, compat_list in rows:
            row = self.online_table.rowCount()
            self.online_table.insertRow(row)
            best = next((c for c in compat_list if c.compatible), None)
            sides = best.sides if best else ()
            side_text = "/".join(sides) if sides else "待识别"
            status = "✓ 兼容" if best else "✗ 无兼容版本"
            for col, value in enumerate(
                (mod.name, best.version.version if best else "-",
                 best.version.spt_version_constraint if best else "-",
                 side_text, status, mod.owner)
            ):
                self.online_table.setItem(row, col, QTableWidgetItem(value))
            self.online_table.item(row, 0).setData(Qt.ItemDataRole.UserRole, mod.id)
        self.online_summary.setText(
            f"找到 {len(rows)} 个 Mod · 当前 SPT {spt}；版本一致/兼容的会自动跳过重复检查，不兼容的已标记"
        )
        self.log_console.append(f"Forge 查询完成：{len(rows)} 个 Mod，SPT {spt}", "ok")

    def _on_download_selected_online(self) -> None:
        selected = {i.row() for i in self.online_table.selectedIndexes()}
        if not selected:
            QMessageBox.information(self, "未选择", "请先在列表中选择要下载的 Mod。")
            return
        spt = self._current_spt_version()
        queued: list[tuple[ForgeMod, ForgeVersion, str]] = []
        for row in sorted(selected):
            mod_id = self.online_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            pair = next(((m, c) for m, c in self.lookup_rows if m.id == mod_id), None)
            if not pair:
                continue
            mod, compat_list = pair
            best = next((c for c in compat_list if c.compatible), None)
            if best is None:
                self.log_console.append(f"跳过 {mod.name}：没有兼容 SPT {spt} 的版本", "warn")
                continue
            # 已下载同一版本 → 跳过重复下载
            if any(
                d.mod_id == mod.id and d.version == best.version.version and Path(d.file_path).is_file()
                for d in self.downloaded_library.mods
            ):
                self.log_console.append(f"跳过 {mod.name} {best.version.version}：已下载且文件存在", "info")
                continue
            queued.append((mod, best.version.version, best.sides[0] if best.sides else ""))
        if not queued:
            self.log_console.append("没有需要下载的兼容 Mod", "info")
            return
        self._start_download_queue(queued)

    def _start_download_queue(self, queue: list[tuple[ForgeMod, ForgeVersion | str, str]]) -> None:
        """queue 元素：(ForgeMod, ForgeVersion 或 目标版本号字符串, 已知端)。"""
        self._download_queue = list(queue)
        self._download_index = 0
        self.cancel_btn.setEnabled(True)
        self._start_next_download()

    def _start_next_download(self) -> None:
        if getattr(self, "_download_index", 0) >= len(getattr(self, "_download_queue", [])):
            self.cancel_btn.setEnabled(False)
            self.progress_label.setText("全部下载完成")
            self._refresh_downloaded_library()
            self.log_console.append("下载队列完成", "ok")
            return
        mod, target, known_side = self._download_queue[self._download_index]
        try:
            if isinstance(target, ForgeVersion):
                version = target
            else:
                versions = get_mod_versions(mod.id)
                version = next((v for v in versions if v.version == target), None)
                if version is None:
                    raise RuntimeError(f"未找到 {mod.name} 的版本 {target}")
        except Exception as exc:  # noqa: BLE001
            self.log_console.append(f"查询 {mod.name} 版本失败：{exc}", "error")
            self._download_index += 1
            self._start_next_download()
            return
        self.download_worker = DownloadWorker(mod, version, self.download_dir, known_side, self)
        self.download_worker.status.connect(self._on_download_progress)
        self.download_worker.finished_download.connect(
            lambda item, err, m=mod, v=version: self._on_one_download_finished(m, v, item, err)
        )
        self.progress_label.setText(f"下载 {mod.name} {version.version}…")
        self.log_console.append(f"开始下载：{mod.name} {version.version}（SPT {version.spt_version_constraint}）", "info")
        self.download_worker.start()

    def _on_download_progress(self, pct: float, label: str) -> None:
        self.progress.setValue(int(pct))
        self.progress_label.setText(label)

    def _on_one_download_finished(self, mod: ForgeMod, version: ForgeVersion, item, err: str) -> None:
        self.download_worker = None
        self.progress.setValue(100)
        if err:
            self.log_console.append(f"下载失败 {mod.name} {version.version}：{err}", "error")
        elif isinstance(item, DownloadedMod):
            self._recent_downloaded.add(item.file_path)
            self.log_console.append(
                f"已下载并归类：{item.name} {item.version} → {item.side} / {Path(item.file_path).name}", "ok"
            )
        self._download_index += 1
        self._start_next_download()

    def _on_cancel(self) -> None:
        if self.lookup_worker and self.lookup_worker.isRunning():
            self.lookup_worker.cancel()
        if self.check_worker and self.check_worker.isRunning():
            self.check_worker.cancel()
            self.progress_label.setText("正在取消校验…")
        if self.download_worker and self.download_worker.isRunning():
            self.download_worker.cancel()
            self.cancel_btn.setEnabled(False)
            self.progress_label.setText("正在取消下载…")

    # ---------------- 版本迁移 ----------------

    def _on_migration_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "导入旧版本 Mod 清单", "", "JSON (*.json)")
        if not path:
            return
        try:
            doc = load_mod_list(Path(path))
        except ValueError as exc:
            QMessageBox.warning(self, "导入失败", str(exc))
            return
        self.imported_requirements = doc.mods
        self._populate_manifest(doc.mods)
        self._save_current_snapshot(
            label=f"导入 {Path(path).stem}",
            reqs=doc.mods,
            game_version=doc.game_version or (self.game_dir.value().name if self.game_dir.value() else ""),
        )
        self._populate_migration_table(doc.mods)
        self.migration_summary.setText(
            f"已导入旧版清单 {len(doc.mods)} 条（原游戏 {doc.game_version or '未知'} / SPT {doc.spt_version or '未知'}）；"
            "请设置目标 SPT 版本后点「校验全部」"
        )
        self.log_console.append(f"已导入迁移清单：{len(doc.mods)} 条 ← {path}", "ok")

    def _populate_migration_table(self, reqs: list[ModRequirement]) -> None:
        self.migration_table.setRowCount(0)
        for req in reqs:
            row = self.migration_table.rowCount()
            self.migration_table.insertRow(row)
            chk = QTableWidgetItem("")
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
            chk.setCheckState(Qt.CheckState.Unchecked)
            self.migration_table.setItem(row, 0, chk)
            for col, value in enumerate((req.name, req.side, req.version or "-", "待校验", "尚未校验"), start=1):
                self.migration_table.setItem(row, col, QTableWidgetItem(value))
        self._fit_migration_table()

    def _on_migration_check(self) -> None:
        if not self.imported_requirements:
            QMessageBox.information(self, "清单为空", "请先导入旧版本的 Mod 清单 JSON。")
            return
        if self.check_worker and self.check_worker.isRunning():
            return
        spt = self.migration_spt.currentText().strip() or DEFAULT_SPT_VERSION
        if parse_spt_version(spt) is None:
            QMessageBox.warning(self, "版本无效", "请输入形如 5.0.0 的 SPT 版本号。")
            return
        self._populate_migration_table(self.imported_requirements)
        self.migration_check_btn.setEnabled(False)
        self.migration_download_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.progress.setValue(0)
        self.progress_label.setText("正在校验 Mod 版本…")
        self.migration_summary.setText(f"正在校验 0/{len(self.imported_requirements)} 个 Mod（SPT {spt}）…")
        self.check_worker = MigrationCheckWorker(self.imported_requirements, spt, self)
        self.check_worker.item_done.connect(self._on_migration_item_done)
        self.check_worker.progress.connect(self._on_migration_progress)
        self.check_worker.finished_check.connect(self._on_migration_check_finished)
        self.check_worker.start()

    def _on_migration_item_done(self, row: int, target_version: str, status: str, reason: str) -> None:
        if row >= self.migration_table.rowCount():
            return
        self.migration_table.item(row, 3).setText(target_version)
        status_item = self.migration_table.item(row, 4)
        status_item.setText(status)
        status_item.setForeground(Qt.GlobalColor.green if status.startswith("✓") else Qt.GlobalColor.red)
        self.migration_table.item(row, 5).setText(reason)
        self.migration_table.item(row, 0).setCheckState(
            Qt.CheckState.Checked if status.startswith("✓") else Qt.CheckState.Unchecked
        )

    def _on_migration_progress(self, done: int, total: int, name: str) -> None:
        pct = int(done / total * 100) if total else 100
        self.progress.setValue(pct)
        self.progress_label.setText(f"校验版本 {done}/{total}：{name}")
        self.migration_summary.setText(f"正在校验 {done}/{total} 个 Mod（当前：{name}）…")

    def _on_migration_check_finished(self, ok_count: int, bad_count: int) -> None:
        self.check_worker = None
        self.progress.setValue(100)
        self.migration_check_btn.setEnabled(True)
        self.migration_download_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        spt = self.migration_spt.currentText().strip() or DEFAULT_SPT_VERSION
        self.migration_summary.setText(
            f"校验完成（目标 SPT {spt}）：兼容 {ok_count} 个，不兼容/未找到 {bad_count} 个；仅兼容项已默认勾选"
        )
        self.progress_label.setText(f"校验完成：兼容 {ok_count} / {ok_count + bad_count}")
        self.log_console.append(
            f"迁移校验完成：SPT {spt}，兼容 {ok_count} 个，不兼容 {bad_count} 个", "ok"
        )

    @staticmethod
    def _find_forge_mod(req: ModRequirement) -> ForgeMod | None:
        """从本地 Mod 名（可能是 GUID 如 7Bpencil.BrighterInteriors）定位 Forge Mod。"""
        norm = re.sub(r"[^a-z0-9]", "", req.name.lower())
        queries = [req.name]
        if "." in req.name:
            queries.append(req.name.rsplit(".", 1)[-1])
            queries.append(req.name.replace(".", " "))
        queries.append(re.sub(r"[^A-Za-z0-9]+", " ", req.name).strip())
        seen: set[str] = set()
        for q in queries:
            q = q.strip()
            if not q or q.lower() in seen:
                continue
            seen.add(q.lower())
            try:
                found, _ = search_mods(q, per_page=8)
            except ForgeApiError:
                continue
            for item in found:
                item_norm = re.sub(r"[^a-z0-9]", "", (item.name or "").lower())
                guid_norm = re.sub(r"[^a-z0-9]", "", (item.guid or "").lower())
                if norm and (norm == item_norm or norm == guid_norm or norm.endswith(item_norm)):
                    return item
            if found:
                return found[0]
        return None

    def _on_migration_download(self) -> None:
        spt = self.migration_spt.currentText().strip() or DEFAULT_SPT_VERSION
        queue: list[tuple[ForgeMod, ForgeVersion, str]] = []
        for row, req in enumerate(self.imported_requirements):
            chk = self.migration_table.item(row, 0)
            if chk is None or chk.checkState() != Qt.CheckState.Checked:
                continue
            if (self.migration_table.item(row, 4).text() or "").startswith("✗"):
                continue
            target_ver = self.migration_table.item(row, 3).text()
            m = re.search(r"#(\d+)", req.note or "")
            try:
                mod = get_mod_from_id(int(m.group(1))) if m else None
                if mod is None:
                    mod = self._find_forge_mod(req)
                if mod is None:
                    continue
                version = next((v for v in get_mod_versions(mod.id) if v.version == target_ver), None)
                if version is None or not matches_constraint(version.spt_version_constraint, spt)[0]:
                    self.log_console.append(f"跳过 {req.name}：版本不符合 SPT {spt} 要求", "warn")
                    continue
                if any(
                    d.mod_id == mod.id and d.version == version.version and Path(d.file_path).is_file()
                    for d in self.downloaded_library.mods
                ):
                    self.log_console.append(f"跳过 {mod.name} {version.version}：已下载", "info")
                    continue
                side = req.side if req.side in ("client", "server") else ""
                queue.append((mod, version, side))
            except Exception as exc:  # noqa: BLE001
                self.log_console.append(f"准备下载 {req.name} 失败：{exc}", "error")
        if not queue:
            QMessageBox.information(self, "无可下载项", "请勾选兼容的 Mod，或先点「校验全部」。")
            return
        self._start_download_queue(queue)

    # ---------------- 设置与关闭 ----------------

    def _load_settings(self) -> None:
        s = self.settings
        for key, widget in (
            ("game_dir", self.game_dir),
            ("download_dir", self.download_dir_input),
            ("deploy_game_dir", self.deploy_game_dir),
        ):
            value = s.value(key)
            if isinstance(value, str) and value:
                if hasattr(widget, "set_value"):
                    widget.set_value(value)
                else:
                    widget.setText(value)
        if not self.deploy_game_dir.text().strip():
            self.deploy_game_dir.setText(self.game_dir.text())
        if isinstance(s.value("download_dir"), str):
            self.download_dir = Path(str(s.value("download_dir")))
        for key, widget in (("spt_version", self.spt_version_input), ("migration_spt", self.migration_spt)):
            value = s.value(key)
            if isinstance(value, str) and value:
                widget.setCurrentText(value)

    def _save_settings(self) -> None:
        s = self.settings
        s.setValue("game_dir", self.game_dir.text())
        s.setValue("download_dir", self.download_dir_input.text())
        s.setValue("deploy_game_dir", self.deploy_game_dir.text())
        s.setValue("spt_version", self.spt_version_input.currentText())
        s.setValue("migration_spt", self.migration_spt.currentText())

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if (
            (self.lookup_worker and self.lookup_worker.isRunning())
            or (self.check_worker and self.check_worker.isRunning())
            or (self.download_worker and self.download_worker.isRunning())
        ):
            self._close_requested = True
            self._on_cancel()
            event.ignore()
            return
        self._save_settings()
        if not self._manifest_load_failed and (
            self.manifest_table.rowCount() > 0 or self.mod_manifest_path.is_file()
        ):
            self._on_save_manifest()
        super().closeEvent(event)


# ---------------------------------------------------------------- 辅助

import re  # noqa: E402


def get_mod_from_id(mod_id: int) -> ForgeMod | None:
    from eft_mod_manager.core.forge_api import get_mod, ForgeApiError

    try:
        return get_mod(mod_id)
    except ForgeApiError:
        return None


__all__ = ["MainWindow", "DownloadWorker", "ModLookupWorker"]
