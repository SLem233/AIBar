"""Проверка связки фонового мониторинга с живым циклом Qt и конфигом AIBar."""

import time
from datetime import date

import pytest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from aibar import config, main, vps
from aibar.providers.base import ProviderSnapshot, RateWindow
from aibar.vps_ssh import Reading


def spin(app, predicate):
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not predicate():
        app.processEvents()
        time.sleep(0.005)
    assert predicate()


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def controller(app, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    registry = tmp_path / "registry.md"
    registry.write_text("## Серверы\n## new\n- **IP-адрес:** 192.0.2.2\n- **Оплачено до: 2099-12-01**",
                        encoding="utf-8")
    old = vps.Server("old", "192.0.2.1", date(2001, 1, 1))
    config.save(dict(vps_registry_path=str(registry), vps_servers=[old.as_dict()],
                     widget_mode="mini", providers=["Claude"], codex_pool_seen=True))
    monkeypatch.setattr(main.UpdateChecker, "check", lambda self: None)
    monkeypatch.setattr(main.QSystemTrayIcon, "show", lambda self: None)
    samples = [
        ProviderSnapshot(provider="Claude", windows=[RateWindow("Сессия", 23), RateWindow("Неделя", 41)]),
        ProviderSnapshot(provider="A", paused=True),
        ProviderSnapshot(provider="B", error="Ошибка"),
        ProviderSnapshot(provider="C", extra={"Кредиты": "50"}),
    ]
    monkeypatch.setattr(main, "poll_all", lambda *args: samples)
    probes = []
    def measure(ip, profile):
        probes.append(ip)
        return Reading("OK", 10, 12)
    monkeypatch.setattr(vps, "probe", measure)
    from unittest.mock import Mock
    monkeypatch.setattr(main, "StatsController", Mock())
    instance = main.AIBarApp(app)
    try:
        yield instance, probes
    finally:
        instance.timer.stop()
        instance.update_timer.stop()
        instance.widget._geometry_timer.stop()
        instance.widget.panel.close()
        instance.widget.close()
        instance.dashboard.close()
        instance.tray.hide()
        if instance._settings_dialog:
            instance._settings_dialog.close()
        spin(app, lambda: not instance.poller._busy and not instance.vps.busy)
        for obj in (instance.tray, instance.dashboard, instance.widget.panel, instance.widget, instance.vps):
            obj.deleteLater()
        app.processEvents()


def test_cached_then_live_both_views_and_refresh(app, controller):
    bar, probes = controller
    assert bar.widget.panel.vps.cards[0].title.toolTip() == "old"
    assert bar.dashboard.vps.cards[0].title.toolTip() == "old"
    spin(app, lambda: not bar.vps.busy and bool(bar.snapshots))
    assert probes == ["192.0.2.2"]
    assert bar.widget.panel.vps.cards[0].cpu.text() == "CPU 10%"
    assert bar.dashboard.vps.cards[0].title.toolTip() == "new"
    assert "23%" in bar.tray.toolTip()
    assert config.load()["vps_servers"][0]["name"] == "new"
    bar.on_tray_activated(QSystemTrayIcon.Trigger)
    assert bar.dashboard.isVisible()
    for count, trigger in enumerate([bar.dashboard.refresh_btn.clicked, bar.widget.panel.refresh_btn.clicked,
                                     bar.timer.timeout], start=2):
        trigger.emit()
        spin(app, lambda: not bar.vps.busy and not bar.poller._busy)
        assert len(probes) == count
    bar.show_dashboard()
    assert not bar.dashboard.isVisible()


def test_settings_geometry_and_provider_rebuild_keep_server_cache(app, controller):
    bar, _ = controller
    spin(app, lambda: not bar.vps.busy and bool(bar.snapshots))
    bar.set_widget_mode("full")
    bar.set_widget_autohide(False)
    bar.set_widget_enabled(False)
    assert not bar.widget_action.isChecked()
    bar.set_widget_enabled(True)
    bar.save_widget_geometry()
    bar.set_interval(900)
    saved = config.load()
    assert saved["widget_mode"] == "full" and len(saved["widget_geometry"]) == 4
    assert bar.timer.interval() == 900000
    bar.show_settings()
    dialog = bar._settings_dialog
    bar.show_settings()
    assert dialog is bar._settings_dialog
    dialog.interval.setValue(1)
    dialog.accept()
    spin(app, lambda: not bar.poller._busy and bool(bar.snapshots))
    assert bar.timer.interval() == 60000
    assert config.load()["vps_servers"] == saved["vps_servers"]
    assert bar.widget.panel.vps.cards[0].title.toolTip() == "new"
    assert bar.dashboard.vps.cards[0].title.toolTip() == "new"
