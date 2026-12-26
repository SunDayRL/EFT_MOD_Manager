"""Forge Mod 归档部署到游戏目录测试。"""

from __future__ import annotations

import zipfile
from pathlib import Path

from eft_mod_manager.core.deploy_mods import (
    BACKUP_SUFFIX,
    deploy_mod_archive,
    inspect_deploy_conflicts,
)


def test_deploy_mod_archive_with_backup_and_nested_root(tmp_path: Path) -> None:
    game = tmp_path / "game"
    game.mkdir()
    existing = game / "BepInEx" / "plugins" / "SAIN" / "SAIN.dll"
    existing.parent.mkdir(parents=True)
    existing.write_text("old", encoding="utf-8")

    archive = tmp_path / "sain.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("SAIN-1.0/BepInEx/plugins/SAIN/SAIN.dll", "new")
        zf.writestr("SAIN-1.0/BepInEx/plugins/SAIN/config.json", "{}")

    result = deploy_mod_archive(archive, game)
    assert result.ok
    assert result.side == "client"
    assert result.files_written == 2
    assert result.files_backed_up == 1
    assert existing.read_text(encoding="utf-8") == "new"
    assert (existing.parent / ("SAIN.dll" + BACKUP_SUFFIX)).read_text(encoding="utf-8") == "old"
    assert (game / "BepInEx" / "plugins" / "SAIN" / "config.json").is_file()


def test_deploy_mod_archive_rejects_zip_slip(tmp_path: Path) -> None:
    (tmp_path / "game").mkdir()
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../escape.txt", "bad")
    result = deploy_mod_archive(archive, tmp_path / "game")
    assert not result.ok
    assert ".." in result.error


def test_conflict_inspection_and_deploy_modes(tmp_path: Path) -> None:
    game = tmp_path / "game"
    existing = game / "BepInEx" / "plugins" / "SAIN" / "SAIN.dll"
    existing.parent.mkdir(parents=True)
    existing.write_text("old", encoding="utf-8")
    archive = tmp_path / "sain.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("BepInEx/plugins/SAIN/SAIN.dll", "new")
        zf.writestr("BepInEx/plugins/SAIN/new.json", "{}")

    info = inspect_deploy_conflicts(archive, game)
    assert info.has_conflict
    assert info.existing_files == ["BepInEx/plugins/SAIN/SAIN.dll"]

    # 跳过已存在文件
    res = deploy_mod_archive(archive, game, skip_existing=True)
    assert res.files_written == 1 and res.skipped == ["BepInEx/plugins/SAIN/SAIN.dll"]
    assert existing.read_text(encoding="utf-8") == "old"
    assert not (existing.parent / ("SAIN.dll" + BACKUP_SUFFIX)).exists()

    # 直接覆盖（不备份）
    res = deploy_mod_archive(archive, game, backup=False)
    assert res.files_backed_up == 0
    assert existing.read_text(encoding="utf-8") == "new"

    # 备份后覆盖
    existing.write_text("old2", encoding="utf-8")
    res = deploy_mod_archive(archive, game, backup=True)
    assert res.files_backed_up == 2  # SAIN.dll 与 new.json 均已存在
    assert (existing.parent / ("SAIN.dll" + BACKUP_SUFFIX)).read_text(encoding="utf-8") == "old2"
    assert existing.read_text(encoding="utf-8") == "new"

    clean = inspect_deploy_conflicts(archive, tmp_path / "empty_game")
    assert clean.error and not clean.has_conflict
