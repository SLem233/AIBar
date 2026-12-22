from unittest.mock import Mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from aibar import main


def test_all_menu_actions(qt_session, monkeypatch):
    app = qt_session[0]
    cfg = dict(main.config.DEFAULTS, widget_enabled=True, widget_mode="full",
               widget_autohide=False)
    monkeypatch.setattr(main.config, "load", lambda: cfg)
    monkeypatch.setattr(main.config, "save", Mock())
    monkeypatch.setattr(main.UsagePoller, "poll", Mock())
    monkeypatch.setattr(main.VpsMonitor, "start", Mock())
    monkeypatch.setattr(main.VpsMonitor, "poll", Mock())
    monkeypatch.setattr(main.UpdateChecker, "check", Mock())
    monkeypatch.setattr(main.QSystemTrayIcon, "show", lambda self: None)
    monkeypatch.setattr(main, "open_help", Mock())
    monkeypatch.setattr(app, "quit", Mock())
    monkeypatch.setattr(main, "StatsController", Mock())
    h = main.AIBarApp(app)
    w = h.widget
    QTest.mouseClick(w, Qt.RightButton)
    assert w._context_menu.isVisible()
    for menu, widget in [(w._context_menu, True), (h.tray.contextMenu(), False)]:
        items = {a.text(): a for a in menu.actions() if not a.isSeparator()}
        assert not items.pop("AIBar v" + main.__version__).isEnabled()
        for fn in (h.poller.poll, h.vps.poll, main.open_help, app.quit):
            fn.reset_mock()
        items.pop("Обновить").trigger()
        h.poller.poll.assert_called_once()
        h.vps.poll.assert_called_once()
        if widget:
            items.pop("Мини-режим (только у лимита)").trigger()
            assert w._mode == "mini"
            items.pop("Сворачивать у края экрана").trigger()
            assert w.collapse.enabled
            items.pop("Скрыть виджет (остаётся в трее)").trigger()
            assert not w.isVisible()
        else:
            items.pop("Виджет поверх окон").trigger()
            assert w.isVisible()
            items.pop("Открыть дашборд").trigger()
            assert h.dashboard.isVisible()
            interval_action = items.pop("Интервал обновления")
            submenu = interval_action.menu()
            intervals = submenu.actions()
            assert len(intervals) == 3
            for action, seconds in zip(intervals, [60, 300, 900]):
                action.trigger()
                assert action.isChecked() and h.timer.interval() == seconds * 1000
        items.pop("Настройки…").trigger()
        assert h._settings_dialog.isVisible()
        h._settings_dialog.hide()
        items.pop("Справка").trigger()
        main.open_help.assert_called_once()
        items.pop("Выход").trigger()
        app.quit.assert_called_once()
        h.stats.open.reset_mock()
        items.pop("Статистика").trigger()
        h.stats.open.assert_called_once()
        assert not items, list(items)
        menu.close()
    h.timer.stop()
    h.update_timer.stop()
    h.stats.refresh.reset_mock()
    h.vps.poll.reset_mock()
    h.timer.timeout.emit()
    h.stats.refresh.assert_called_once()
    h.vps.poll.assert_called_once()
