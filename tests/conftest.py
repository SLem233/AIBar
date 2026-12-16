"""Shared test setup: project import path and headless Qt."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session", autouse=True)
def qt_session():
    """Сохраняем обёртки QScreen на всё время жизни виртуального дисплея Qt."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    return app, app.screens()


@pytest.fixture(autouse=True)
def dispose_test_windows(qt_session):
    """processEvents без app.exec не гарантирует обработку deleteLater."""
    from PySide6.QtCore import QEvent

    app, _ = qt_session
    before = set(app.topLevelWidgets())
    yield
    for window in set(app.topLevelWidgets()) - before:
        window.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
