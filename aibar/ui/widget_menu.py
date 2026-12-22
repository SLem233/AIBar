from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu

from .. import __version__


def build_widget_menu(widget) -> QMenu:
    menu = QMenu(widget)
    version = QAction(f"AIBar v{__version__}", menu)
    version.setEnabled(False)
    menu.addAction(version)
    menu.addSeparator()
    refresh = QAction("Обновить", menu)
    refresh.triggered.connect(widget.refresh_requested)
    mini = QAction("Мини-режим (только у лимита)", menu, checkable=True)
    mini.setChecked(widget._mode == "mini")
    mini.toggled.connect(
        lambda on: widget.mode_changed.emit("mini" if on else "full")
    )
    autohide = QAction("Сворачивать у края экрана", menu, checkable=True)
    autohide.setChecked(widget.collapse.enabled)
    autohide.setToolTip(
        "Прижатый к краю виджет уезжает за край, оставляя тонкую полоску"
    )
    autohide.toggled.connect(widget.autohide_changed)
    stats = QAction("Статистика", menu)
    stats.triggered.connect(widget.stats_requested)
    settings = QAction("Настройки…", menu)
    settings.triggered.connect(widget.settings_requested)
    help_action = QAction("Справка", menu)
    help_action.triggered.connect(widget.help_requested)
    hide = QAction("Скрыть виджет (остаётся в трее)", menu)
    hide.triggered.connect(widget.hide_requested)
    quit_action = QAction("Выход", menu)
    quit_action.triggered.connect(widget.quit_requested)
    menu.addAction(refresh)
    menu.addAction(mini)
    menu.addAction(autohide)
    menu.addAction(stats)
    menu.addAction(settings)
    menu.addAction(help_action)
    menu.addAction(hide)
    menu.addSeparator()
    menu.addAction(quit_action)
    return menu
