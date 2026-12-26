"""把已下载的 Mod 归档安全部署到 SPT 游戏目录。"""

from __future__ import annotations

import re
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from eft_mod_manager.core.version_match import sides_from_file_tree

BACKUP_SUFFIX = ".eft_mod_manager_bak"


@dataclass
class DeployResult:
    archive: Path
    game_dir: Path
    side: str = ""
    files_written: int = 0
    files_backed_up: int = 0
    skipped: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


@dataclass
class DeployConflict:
    """待部署归档与游戏目录已有文件的冲突信息（预检，不写盘）。"""

    archive: Path
    existing_files: list[str] = field(default_factory=list)
    error: str = ""

    @property
    def has_conflict(self) -> bool:
        return bool(self.existing_files)


def inspect_deploy_conflicts(archive: Path, game_dir: Path) -> DeployConflict:
    """预检某个归档会覆盖哪些已存在文件。"""
    archive = Path(archive)
    game_dir = Path(game_dir)
    conflict = DeployConflict(archive=archive)
    if not archive.is_file():
        conflict.error = f"归档不存在：{archive}"
        return conflict
    if not game_dir.is_dir():
        conflict.error = f"游戏目录不存在：{game_dir}"
        return conflict
    try:
        with zipfile.ZipFile(archive) as zf:
            entries = [i for i in zf.infolist() if not i.is_dir()]
            names = _strip_common_root([i.filename for i in entries])
            for name in names:
                target = _safe_target(game_dir, name)
                if target.is_file():
                    conflict.existing_files.append(name)
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        conflict.error = str(exc)
    return conflict


def _safe_target(dest: Path, member: str) -> Path:
    """防止 Zip Slip 路径穿越。"""
    normalized = member.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise ValueError(f"归档包含非法绝对路径：{member}")
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError(f"归档包含非法上级目录：{member}")
    return dest.joinpath(*parts)


def _strip_common_root(names: list[str]) -> list[str]:
    """若整个包被包在一层文件夹里（如 MyMod-1.0/BepInEx/plugins/...），剥掉该层。"""
    if not names:
        return names
    first_parts = names[0].replace("\\", "/").split("/")
    if len(first_parts) < 2:
        return names
    root = first_parts[0].lower()
    known_roots = {"bepinex", "spt", "spt_runtime", "user", "spt_data", "client", "server"}
    if root in known_roots:
        return names
    if any(n.replace("\\", "/").split("/")[0].lower() != root for n in names):
        return names
    stripped = ["/".join(n.replace("\\", "/").split("/")[1:]) for n in names]
    if any(not s for s in stripped):
        return names
    # 剥离后仍包含可识别的 Mod 路径，或剥离后仍有多层目录时剥离
    return stripped if sides_from_file_tree(stripped) else names


def deploy_mod_archive(
    archive: Path,
    game_dir: Path,
    *,
    dry_run: bool = False,
    backup: bool = True,
    skip_existing: bool = False,
) -> DeployResult:
    """把 zip 归档按原始相对路径部署到游戏目录。

    - backup=True：覆盖前备份为 .eft_mod_manager_bak（默认）
    - skip_existing=True：已存在文件直接跳过，不覆盖也不备份
    """
    archive = Path(archive)
    game_dir = Path(game_dir)
    result = DeployResult(archive=archive, game_dir=game_dir)
    if not archive.is_file():
        result.error = f"归档不存在：{archive}"
        return result
    if not game_dir.is_dir():
        result.error = f"游戏目录不存在：{game_dir}"
        return result
    try:
        with zipfile.ZipFile(archive) as zf:
            entries = [i for i in zf.infolist() if not i.is_dir()]
            names = _strip_common_root([i.filename for i in entries])
            sides = sides_from_file_tree(names)
            result.side = sides[0] if sides else "any"
            for info, name in zip(entries, names):
                target = _safe_target(game_dir, name)
                if dry_run:
                    result.files_written += 1
                    continue
                if target.is_file():
                    if skip_existing:
                        result.skipped.append(name)
                        continue
                    if backup:
                        backup_path = target.with_name(target.name + BACKUP_SUFFIX)
                        if not backup_path.exists():
                            shutil.copy2(target, backup_path)
                            result.files_backed_up += 1
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                result.files_written += 1
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        result.error = str(exc)
    return result
