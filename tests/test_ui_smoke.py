"""主窗口离屏构造与导航测试。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_main_window_constructs_and_navigates(qapp, tmp_path: Path, monkeypatch) -> None:
    import eft_mod_manager.ui.main_window as mw
    import eft_mod_manager.core.snapshots as snaps

    settings_file = tmp_path / "settings.ini"
    monkeypatch.setattr(
        mw, "QSettings",
        lambda *_args, **_kwargs: QSettings(str(settings_file), QSettings.Format.IniFormat),
    )
    monkeypatch.setattr(mw.MainWindow, "_default_download_dir", staticmethod(lambda: tmp_path / "downloads"))
    monkeypatch.setattr(mw.MainWindow, "_default_manifest_path", staticmethod(lambda: tmp_path / "mod_list.json"))
    monkeypatch.setattr(snaps, "snapshot_dir", lambda: tmp_path / "snapshots")
    window = mw.MainWindow()
    try:
        assert window.pages.count() == 3
        assert list(window.sidebar.buttons) == ["local", "downloaded", "online"]
        # 客户端 / 服务端左右并排表格，无 tab 切换
        assert not hasattr(window, "downloaded_tabs")
        assert window.downloaded_client_table is not window.downloaded_server_table
        assert window.installed_client_table is not window.installed_server_table
        # 换版本迁移与已下载部署在同一页，且有部署按钮
        assert hasattr(window, "migration_table")
        assert hasattr(window, "deploy_selected_btn")
        # 程序缓存快照可直接保存与加载
        window._populate_manifest(
            [mw.ModRequirement("SAIN", "client", "1.0.0", "Forge Mod #123")]
        )
        saved = window._save_current_snapshot(label="测试快照")
        assert saved.name
        window._refresh_snapshots(saved.name)
        combo_text = window.snapshot_combo.itemText(0)
        assert "客户端" in combo_text and "服务端" in combo_text
        assert "2026" not in combo_text
        window._populate_manifest([])
        window._on_load_snapshot(saved.name)
        assert [r.name for r in window._collect_manifest()] == ["SAIN"]
        for key, idx in (("downloaded", 1), ("online", 2), ("local", 0)):
            window.sidebar.buttons[key].setChecked(True)
            window._on_nav_changed(key)
            assert window.pages.currentIndex() == idx
        # 右上角 X 信号确实能关闭窗口
        window.show()
        assert window.isVisible()
        window.titlebar.close_clicked.emit()
        assert not window.isVisible()
    finally:
        window.close()


def test_adopt_button_disables_until_installed_mods_change(qapp, tmp_path: Path, monkeypatch) -> None:
    import eft_mod_manager.ui.main_window as mw
    import eft_mod_manager.core.snapshots as snaps

    settings_file = tmp_path / "settings.ini"
    monkeypatch.setattr(
        mw, "QSettings",
        lambda *_args, **_kwargs: QSettings(str(settings_file), QSettings.Format.IniFormat),
    )
    monkeypatch.setattr(mw.MainWindow, "_default_download_dir", staticmethod(lambda: tmp_path / "downloads"))
    monkeypatch.setattr(mw.MainWindow, "_default_manifest_path", staticmethod(lambda: tmp_path / "mod_list.json"))
    monkeypatch.setattr(snaps, "snapshot_dir", lambda: tmp_path / "snapshots")

    game = tmp_path / "Client.1.3.5.1.48982"
    game.mkdir()
    current = [mw.InstalledMod("SAIN", "client", "1.0.0")]
    monkeypatch.setattr(mw, "scan_installed_mods", lambda path, include_builtin=False: list(current))

    window = mw.MainWindow()
    try:
        window.game_dir.set_value(game)
        window._on_scan()
        assert window.adopt_btn.isEnabled()
        assert window.adopt_btn.text() == "设为常用清单"
        window._on_adopt_installed()
        assert not window.adopt_btn.isEnabled()
        assert "已同步" in window.adopt_btn.text()
        assert "✓" in window.adopt_hint.text()

        # 再扫描一次结果未变化 → 仍禁用
        window._on_scan()
        assert not window.adopt_btn.isEnabled()

        # 新增一个 Mod → 自动启用
        current.append(mw.InstalledMod("SVM", "server", "2.2.3"))
        window._on_scan()
        assert window.adopt_btn.isEnabled()
        assert "有增删" in window.adopt_btn.text()
        window._on_adopt_installed()
        assert not window.adopt_btn.isEnabled()

        # 删除一个 Mod → 自动启用
        current.pop()
        window._on_scan()
        assert window.adopt_btn.isEnabled()
    finally:
        window.close()


def test_migration_check_shows_progress(qapp, tmp_path: Path, monkeypatch) -> None:
    """迁移校验在后台运行并实时更新进度提示。"""
    import eft_mod_manager.ui.main_window as mw
    import eft_mod_manager.core.snapshots as snaps

    settings_file = tmp_path / "settings.ini"
    monkeypatch.setattr(
        mw, "QSettings",
        lambda *_args, **_kwargs: QSettings(str(settings_file), QSettings.Format.IniFormat),
    )
    monkeypatch.setattr(mw.MainWindow, "_default_download_dir", staticmethod(lambda: tmp_path / "downloads"))
    monkeypatch.setattr(mw.MainWindow, "_default_manifest_path", staticmethod(lambda: tmp_path / "mod_list.json"))
    monkeypatch.setattr(snaps, "snapshot_dir", lambda: tmp_path / "snapshots")

    reqs = [mw.ModRequirement("SAIN", "client", "1.0.0", "Forge Mod #123")]
    monkeypatch.setattr(mw, "get_mod_versions", lambda _id: [
        mw.ForgeVersion(id=1, mod_id=123, version="1.0.0", link="https://x", spt_version_constraint="~5.0.0", published_at="2026-01-01")
    ])
    window = mw.MainWindow()
    try:
        window.imported_requirements = reqs
        window._populate_migration_table(reqs)
        window._on_migration_check()
        assert not window.migration_check_btn.isEnabled()
        window.check_worker.wait(5000)
        qapp.processEvents()
        assert "校验完成" in window.migration_summary.text()
        assert window.migration_check_btn.isEnabled()
        assert window.migration_table.item(0, 4).text() == "✓ 可下载"
    finally:
        window.close()


def test_main_window_starts_with_existing_settings(qapp, tmp_path: Path, monkeypatch) -> None:
    """已有本地设置值时（第二次启动）不应崩溃。"""
    import eft_mod_manager.ui.main_window as mw
    import eft_mod_manager.core.snapshots as snaps

    settings_file = tmp_path / "settings.ini"
    settings_file.write_text(
        "[General]\n"
        "game_dir=E:/EFT/1.3.5.1.48982\n"
        "download_dir=C:/Mods/downloads\n"
        "spt_version=5.0.0\n"
        "migration_spt=5.0.0\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        mw, "QSettings",
        lambda *_args, **_kwargs: QSettings(str(settings_file), QSettings.Format.IniFormat),
    )
    monkeypatch.setattr(mw.MainWindow, "_default_download_dir", staticmethod(lambda: tmp_path / "downloads"))
    monkeypatch.setattr(mw.MainWindow, "_default_manifest_path", staticmethod(lambda: tmp_path / "mod_list.json"))
    monkeypatch.setattr(snaps, "snapshot_dir", lambda: tmp_path / "snapshots")
    window = mw.MainWindow()
    try:
        assert window.game_dir.value() == Path("E:/EFT/1.3.5.1.48982")
        assert window.download_dir_input.text() == "C:/Mods/downloads"
    finally:
        window.close()
