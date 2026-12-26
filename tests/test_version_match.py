"""Forge 版本兼容与客户端/服务端归属测试。"""

from __future__ import annotations

from eft_mod_manager.core.forge_api import ForgeMod, ForgeVersion
from eft_mod_manager.core.version_match import (
    best_compatible_version,
    classify_versions,
    matches_constraint,
    sides_from_file_tree,
)


def test_matches_constraint_semver() -> None:
    assert matches_constraint("~5.0.0", "5.0.0")[0] is True
    assert matches_constraint("~5.0.0", "5.0.1")[0] is True
    assert matches_constraint("~5.0.0", "5.1.0")[0] is False
    assert matches_constraint("~4.0.12", "4.0.15")[0] is True
    assert matches_constraint("~4.0.12", "4.1.0")[0] is False
    assert matches_constraint("^5.0.0", "5.4.2")[0] is True
    assert matches_constraint("^5.0.0", "6.0.0")[0] is False
    assert matches_constraint(">=4.0.0", "5.0.0")[0] is True
    assert matches_constraint("*", "5.0.0")[0] is True
    assert matches_constraint("", "5.0.0")[0] is True
    assert matches_constraint("~5.0.0", "unknown")[0] is False


def test_matches_constraint_forge_real_world() -> None:
    """Forge 实际使用的约束写法（Brighter Interiors 1.1.2 等）。"""
    assert matches_constraint("4.1.* || 5.0.*", "5.0.0")[0] is True
    assert matches_constraint("4.1.* || 5.0.*", "4.1.7")[0] is True
    assert matches_constraint("4.1.* || 5.0.*", "4.0.12")[0] is False
    assert matches_constraint("4.0.*", "4.0.15")[0] is True
    assert matches_constraint("4.0.*", "4.1.0")[0] is False
    assert matches_constraint("5.0.x", "5.0.3")[0] is True
    assert matches_constraint("4.1.7", "4.1.7")[0] is True
    assert matches_constraint("4.1.7", "4.1.6")[0] is False
    assert matches_constraint(">=5.0.0 <5.1.0", "5.0.4")[0] is True
    assert matches_constraint(">=5.0.0 <5.1.0", "5.1.0")[0] is False


def test_sides_from_file_tree() -> None:
    assert sides_from_file_tree(["BepInEx/plugins/SAIN/SAIN.dll"]) == ("client",)
    assert sides_from_file_tree(["SPT/user/mods/SVM/package.json"]) == ("server",)
    assert sides_from_file_tree(
        ["BepInEx/plugins/ClassicMovement.dll", "SPT_Runtime/user/mods/ClassicMovement/Config/settings.jsonc"]
    ) == ("both",)
    assert sides_from_file_tree(["README.md"]) == ()


def test_classify_and_best_version() -> None:
    versions = [
        ForgeVersion(id=1, mod_id=10, version="1.0.0", link="https://a", spt_version_constraint="~4.0.0", published_at="2025-01-01"),
        ForgeVersion(id=2, mod_id=10, version="2.0.0", link="https://b", spt_version_constraint="~5.0.0", published_at="2026-01-01"),
        ForgeVersion(id=3, mod_id=10, version="1.5.0", link="https://c", spt_version_constraint="~5.0.0", published_at="2025-06-01"),
    ]
    best = best_compatible_version(versions, "5.0.0")
    assert best is not None and best.version == "2.0.0"
    results = classify_versions(
        versions,
        "5.0.0",
        file_trees={2: ["BepInEx/plugins/Test.dll"]},
    )
    assert [r.compatible for r in results] == [False, True, True]
    assert results[1].sides == ("client",)


def test_forge_mod_from_dict() -> None:
    mod = ForgeMod.from_dict(
        {"id": 1860, "name": "Classic Movement", "slug": "classic-movement",
         "owner": {"name": "Boogle"}, "category": {"title": "Movement"}, "fika_compatibility": True}
    )
    assert mod.id == 1860 and mod.owner == "Boogle" and mod.category == "Movement"
    assert mod.fika_compatibility is True
