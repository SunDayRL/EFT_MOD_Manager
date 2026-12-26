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

    settings_file = tmp_path / "settings.ini"
    monkeypatch.setattr(
        mw, "QSettings",
        lambda *_args, **_kwargs: QSettings(str(settings_file), QSettings.Format.IniFormat),
    )
    monkeypatch.setattr(mw.MainWindow, "_default_download_dir", staticmethod(lambda: tmp_path / "downloads"))
    monkeypatch.setattr(mw.MainWindow, "_default_manifest_path", staticmethod(lambda: tmp_path / "mod_list.json"))
    window = mw.MainWindow()
    try:
        assert window.pages.count() == 4
        assert list(window.sidebar.buttons) == ["local", "downloaded", "online", "migration"]
        for key, idx in (("downloaded", 1), ("online", 2), ("migration", 3), ("local", 0)):
            window.sidebar.buttons[key].setChecked(True)
            window._on_nav_changed(key)
            assert window.pages.currentIndex() == idx
    finally:
        window.close()
