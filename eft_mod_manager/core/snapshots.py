"""程序缓存中的 Mod 清单快照：自动保存、随时加载，无需手动导出/导入 JSON。"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from eft_mod_manager.core.modlist import ModRequirement, normalize_side

SNAPSHOT_DIR_NAME = "mod_snapshots"


@dataclass
class ModSnapshot:
    name: str
    created_at: str
    game_version: str = ""
    spt_version: str = ""
    mods: list[ModRequirement] = field(default_factory=list)

    @property
    def path(self) -> Path:
        return Path(self.name)


def snapshot_dir() -> Path:
    base = Path.home() / "AppData" / "Local"
    return Path(os.environ.get("LOCALAPPDATA") or base) / "EFT MOD Manager" / SNAPSHOT_DIR_NAME


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_\-]+", "_", text or "").strip("_")
    return cleaned or "snapshot"


def save_snapshot(
    mods: list[ModRequirement],
    *,
    label: str = "",
    game_version: str = "",
    spt_version: str = "",
    directory: Path | None = None,
) -> ModSnapshot:
    """把一份清单写入程序缓存；同名快照覆盖更新，按时间戳命名。"""
    root = Path(directory or snapshot_dir())
    root.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    stamp = now.strftime("%Y%m%d_%H%M%S")
    name = f"{stamp}_{_slug(label or spt_version or 'mods')}"
    path = root / f"{name}.json"
    payload = {
        "schema": "eft-mod-manager-snapshot/1",
        "name": label or name,
        "created_at": now.isoformat(timespec="seconds"),
        "game_version": game_version,
        "spt_version": spt_version,
        "mods": [
            {
                "name": m.name,
                "side": m.side,
                "version": m.version,
                "note": m.note,
            }
            for m in mods
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return ModSnapshot(
        name=name,
        created_at=payload["created_at"],
        game_version=game_version,
        spt_version=spt_version,
        mods=list(mods),
    )


def list_snapshots(directory: Path | None = None) -> list[ModSnapshot]:
    root = Path(directory or snapshot_dir())
    if not root.is_dir():
        return []
    out: list[ModSnapshot] = []
    for path in sorted(root.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            mods = [
                ModRequirement(
                    name=str(x.get("name") or ""),
                    side=normalize_side(x.get("side", "any")),
                    version=str(x.get("version") or ""),
                    note=str(x.get("note") or ""),
                )
                for x in data.get("mods", [])
                if isinstance(x, dict) and x.get("name")
            ]
            out.append(
                ModSnapshot(
                    name=path.stem,
                    created_at=str(data.get("created_at") or ""),
                    game_version=str(data.get("game_version") or ""),
                    spt_version=str(data.get("spt_version") or ""),
                    mods=mods,
                )
            )
        except (OSError, ValueError):
            continue
    return out


def load_snapshot(name: str, directory: Path | None = None) -> ModSnapshot | None:
    for snap in list_snapshots(directory):
        if snap.name == name:
            return snap
    return None
