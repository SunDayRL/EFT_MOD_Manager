"""程序缓存快照测试。"""

from __future__ import annotations

import json
from pathlib import Path

from eft_mod_manager.core.modlist import ModRequirement
from eft_mod_manager.core.snapshots import list_snapshots, load_snapshot, save_snapshot


def test_snapshot_save_list_load(tmp_path: Path) -> None:
    mods = [
        ModRequirement("SAIN", "client", "1.0.0", "Forge Mod #123"),
        ModRequirement("SVM", "server", "2.2.3"),
    ]
    snap = save_snapshot(
        mods,
        label="扫描 5.0.0",
        game_version="Client.1.3.5.1.48982",
        spt_version="5.0.0",
        directory=tmp_path,
    )
    assert snap.spt_version == "5.0.0"
    assert snap.display_text == "Client.1.3.5.1.48982 · 客户端 1 / 服务端 1"
    assert snap.name == "Client_1_3_5_1_48982_5_0_0"
    snaps = list_snapshots(tmp_path)
    assert len(snaps) == 1
    assert snaps[0].display_text == snap.display_text
    loaded = load_snapshot(snap.name, tmp_path)
    assert loaded is not None
    assert loaded.mods == mods
    assert loaded.game_version == "Client.1.3.5.1.48982"

    second = save_snapshot(
        [ModRequirement("SVM", "server", "2.2.3")],
        label="扫描 4.1.7",
        game_version="Client.1.3.5.1.48982",
        spt_version="4.1.7",
        directory=tmp_path,
    )
    snaps = list_snapshots(tmp_path)
    assert len(snaps) == 2
    # 最新快照排在最前
    assert snaps[0].name == second.name
    assert snaps[0].display_text == "Client.1.3.5.1.48982 · 客户端 0 / 服务端 1"


def test_identical_snapshot_is_not_saved_twice(tmp_path: Path) -> None:
    mods = [ModRequirement("SAIN", "client", "1.0.0", "Forge Mod #123")]
    first = save_snapshot(mods, label="扫描 5.0.0", game_version="Client.1.3.5.1.48982", spt_version="5.0.0", directory=tmp_path)
    second = save_snapshot(mods, label="手动保存", game_version="Client.1.3.5.1.48982", spt_version="5.0.0", directory=tmp_path)
    assert first.name == second.name
    assert len(list_snapshots(tmp_path)) == 1
    assert len(list(tmp_path.glob("*.json"))) == 1

    # 旧时间戳文件且内容相同 → 自动清理合并
    legacy = tmp_path / "20261226_231637_5_0_0.json"
    legacy.write_text(
        json.dumps({
            "name": "扫描",
            "created_at": "2026-12-26T23:16:37",
            "game_version": "",
            "spt_version": "5.0.0",
            "mods": [{"name": "SAIN", "side": "client", "version": "1.0.0", "note": "Forge Mod #123"}],
        }),
        encoding="utf-8",
    )
    third = save_snapshot(mods, label="重新扫描", game_version="Client.1.3.5.1.48982", spt_version="5.0.0", directory=tmp_path)
    assert third.name == first.name
    assert len(list_snapshots(tmp_path)) == 1
