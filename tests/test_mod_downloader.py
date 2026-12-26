"""已下载 Mod 分类与本地库测试。"""

from __future__ import annotations

import zipfile
from pathlib import Path

from eft_mod_manager.core.mod_downloader import (
    DownloadedMod,
    detect_side_from_archive,
    load_library,
    save_library,
)


def test_detect_side_from_archive(tmp_path: Path) -> None:
    client = tmp_path / "client.zip"
    with zipfile.ZipFile(client, "w") as zf:
        zf.writestr("BepInEx/plugins/SAIN/SAIN.dll", "demo")
    server = tmp_path / "server.zip"
    with zipfile.ZipFile(server, "w") as zf:
        zf.writestr("SPT/user/mods/SVM/package.json", "{}")
    both = tmp_path / "both.zip"
    with zipfile.ZipFile(both, "w") as zf:
        zf.writestr("BepInEx/plugins/Test.dll", "demo")
        zf.writestr("SPT_Runtime/user/mods/Test/package.json", "{}")
    assert detect_side_from_archive(client) == "client"
    assert detect_side_from_archive(server) == "server"
    assert detect_side_from_archive(both) == "both"


def test_library_roundtrip_and_side_filter(tmp_path: Path) -> None:
    mods = [
        DownloadedMod(1, "A", "1.0.0", "~5.0.0", "client", str(tmp_path / "client" / "a.zip"), "aa"),
        DownloadedMod(2, "B", "2.0.0", "~5.0.0", "server", str(tmp_path / "server" / "b.zip"), "bb"),
    ]
    lib = load_library(tmp_path)
    for m in mods:
        lib.add_or_replace(m)
    save_library(tmp_path, lib)
    loaded = load_library(tmp_path)
    assert len(loaded.mods) == 2
    assert [m.name for m in loaded.by_side("client")] == ["A"]
    assert [m.name for m in loaded.by_side("server")] == ["B"]
    assert len(loaded.by_side("all")) == 2

    lib.add_or_replace(DownloadedMod(1, "A", "1.0.1", "~5.0.0", "client", str(tmp_path / "a2.zip"), "cc"))
    save_library(tmp_path, lib)
    loaded = load_library(tmp_path)
    # 同一 Mod 的不同版本可共存；同一 (mod_id, version) 会被替换
    assert len(loaded.mods) == 3
    assert {m.version for m in loaded.mods if m.mod_id == 1} == {"1.0.0", "1.0.1"}
    lib.add_or_replace(DownloadedMod(1, "A", "1.0.1", "~5.0.0", "client", str(tmp_path / "a3.zip"), "dd"))
    save_library(tmp_path, lib)
    assert len(load_library(tmp_path).mods) == 3
