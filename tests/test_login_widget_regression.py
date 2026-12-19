import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest

from aibar import codex_login, config
from aibar.ui.widget import DesktopWidget


def test_login_after_desktop_upgrade(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "profiles")
    monkeypatch.setattr(codex_login.shutil, "which", lambda name: None)
    monkeypatch.setattr(codex_login.subprocess, "Popen", lambda args, **kw: (args, kw))
    for i in (1, 2):
        exe = tmp_path / "OpenAI" / "Codex" / "bin" / str(i) / "codex.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        os.utime(exe, (1000*i, 1000*i))
        args, options = codex_login.start_login(False)
        assert Path(args[0]) == exe
        assert options["env"]["CODEX_HOME"] == str(config.CONFIG_DIR / "codex-1")


def test_widget_right_click_once(qt_session):
    widget = DesktopWidget()
    widget.show()
    QTest.mouseClick(widget, Qt.RightButton)
    qt_session[0].processEvents()
    menu = widget._context_menu
    assert menu and menu.isVisible()
    pos = widget.rect().center()
    widget.contextMenuEvent(QContextMenuEvent(QContextMenuEvent.Mouse, pos, widget.mapToGlobal(pos)))
    assert widget._context_menu is menu
    calls = []
    widget.settings_requested.connect(lambda: calls.append(True))
    next(a for a in menu.actions() if a.text().startswith("Настройки")).trigger()
    assert calls == [True]
    menu.close()
