"""Forge Mod 下载与本地归档分类管理（客户端 / 服务端）。"""

from __future__ import annotations

import hashlib
import json
import shutil
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from eft_mod_manager.constants import API_USER_AGENT
from eft_mod_manager.core.forge_api import ForgeMod, ForgeVersion
from eft_mod_manager.core.version_match import sides_from_file_tree


@dataclass
class DownloadedMod:
    mod_id: int
    name: str
    version: str
    spt_version_constraint: str
    side: str  # client | server | both | any
    file_path: str
    sha256: str = ""
    downloaded_at: str = ""
    detail_url: str = ""

    @property
    def path(self) -> Path:
        return Path(self.file_path)


@dataclass
class DownloadedLibrary:
    mods: list[DownloadedMod] = field(default_factory=list)

    def add_or_replace(self, item: DownloadedMod) -> None:
        self.mods = [m for m in self.mods if not (m.mod_id == item.mod_id and m.version == item.version)]
        self.mods.append(item)

    def by_side(self, side: str) -> list[DownloadedMod]:
        if side == "client":
            return [m for m in self.mods if m.side in ("client", "both", "any")]
        if side == "server":
            return [m for m in self.mods if m.side in ("server", "both", "any")]
        return list(self.mods)


def library_index_path(download_dir: Path) -> Path:
    return Path(download_dir) / "downloaded_mods.json"


def load_library(download_dir: Path) -> DownloadedLibrary:
    path = library_index_path(download_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return DownloadedLibrary()
    items = []
    for raw in data.get("mods", []) if isinstance(data, dict) else []:
        if isinstance(raw, dict):
            items.append(
                DownloadedMod(
                    mod_id=int(raw.get("mod_id", 0)),
                    name=str(raw.get("name") or ""),
                    version=str(raw.get("version") or ""),
                    spt_version_constraint=str(raw.get("spt_version_constraint") or ""),
                    side=str(raw.get("side") or "any"),
                    file_path=str(raw.get("file_path") or ""),
                    sha256=str(raw.get("sha256") or ""),
                    downloaded_at=str(raw.get("downloaded_at") or ""),
                    detail_url=str(raw.get("detail_url") or ""),
                )
            )
    return DownloadedLibrary(items)


def save_library(download_dir: Path, library: DownloadedLibrary) -> None:
    root = Path(download_dir)
    root.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": "eft-mod-manager-downloads/1",
        "mods": [
            {
                "mod_id": m.mod_id,
                "name": m.name,
                "version": m.version,
                "spt_version_constraint": m.spt_version_constraint,
                "side": m.side,
                "file_path": m.file_path,
                "sha256": m.sha256,
                "downloaded_at": m.downloaded_at,
                "detail_url": m.detail_url,
            }
            for m in library.mods
        ],
    }
    library_index_path(root).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_filename(name: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in "._- " else "_" for c in name).strip(" .")
    return cleaned or "mod"


def _archive_files(path: Path) -> list[str]:
    if path.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(path) as zf:
                return [i.filename for i in zf.infolist() if not i.is_dir()]
        except (zipfile.BadZipFile, OSError):
            return []
    return []


def detect_side_from_archive(path: Path) -> str:
    sides = sides_from_file_tree(_archive_files(path))
    if not sides:
        return "any"
    return sides[0]


def download_forge_version(
    mod: ForgeMod,
    version: ForgeVersion,
    download_dir: Path,
    *,
    known_side: str = "",
    on_progress=None,
    cancel_check=None,
) -> DownloadedMod:
    """下载一个 Forge Mod 版本并按客户端/服务端分类归档，同时登记到本地库。"""
    root = Path(download_dir)
    side_dir = "client" if known_side == "client" else ("server" if known_side == "server" else "other")
    target_dir = root / side_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{_safe_filename(mod.name)}_{_safe_filename(version.version)}_id{mod.id}.zip"
    target = target_dir / filename

    request = urllib.request.Request(
        version.link,
        headers={"User-Agent": API_USER_AGENT, "Accept": "*/*"},
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as resp, target.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or version.content_length or 0)
            done = 0
            while True:
                if cancel_check and cancel_check():
                    out.close()
                    target.unlink(missing_ok=True)
                    raise InterruptedError("用户取消了下载")
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if on_progress:
                    pct = (done / total * 100) if total else 0.0
                    on_progress(pct, f"{mod.name} {version.version} · {done / 1024:.0f} KB")
    except urllib.error.HTTPError as exc:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"下载失败（HTTP {exc.code}）：{mod.name} {version.version}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"下载失败：{exc}") from exc

    detected = detect_side_from_archive(target)
    item = DownloadedMod(
        mod_id=mod.id,
        name=mod.name,
        version=version.version,
        spt_version_constraint=version.spt_version_constraint,
        side=detected if detected != "any" else (known_side or "any"),
        file_path=str(target),
        sha256=file_sha256(target),
        downloaded_at=datetime.now().isoformat(timespec="seconds"),
        detail_url=mod.detail_url,
    )
    # 若通过文件树识别出与预选端不同，移动到正确分类目录
    expected_dir = "client" if item.side == "client" else ("server" if item.side == "server" else "other")
    if expected_dir != side_dir:
        moved = root / expected_dir / filename
        moved.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(target), str(moved))
        item.file_path = str(moved)

    library = load_library(root)
    library.add_or_replace(item)
    save_library(root, library)
    return item
