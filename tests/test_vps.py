"""Импорт реестра, проверка доступности и расписание без реальных сетевых запросов."""

import time
from datetime import date, datetime
from threading import Event, get_ident

import pytest
from PySide6.QtWidgets import QApplication

from aibar import config, vps
from aibar.vps import Server, VpsMonitor
from aibar.vps_ssh import Reading

NOTE = """### Шаблон
```md
## example
- **IP-адрес:** 192.0.2.99
- **Оплачено до: 2026-01-01**
```

## Серверы
<!-- блоки -->
---
## alpha
- **IP-адрес:** 192.0.2.1
- **Аккаунт:** private
- **Оплаченно до: 2026-12-15**
[ ] Продлить сервер **beta** 📅 2026-12-10
---
## beta
- **IP-адрес:** 192.0.2.2
- **Оплачено до:** 2027-01-11
## См. также
"""
ALPHA = Server("alpha", "192.0.2.1", date(2026, 12, 15))
BETA = Server("beta", "192.0.2.2", date(2027, 1, 11))


def test_import_only_server_fields_and_ignore_template():
    assert vps.parse_registry(NOTE) == {"alpha": ALPHA, "beta": BETA}
    assert ALPHA.as_dict() == {"name": "alpha", "ip": "192.0.2.1", "paid_until": "2026-12-15"}
    assert vps.parse_registry(NOTE.split("## Серверы")[0]) is None


def test_skip_unsafe_ips_and_invalid_dates():
    assert vps.parse_registry(NOTE.replace("192.0.2.1", "-t hostname")) == {"alpha": None, "beta": BETA}
    assert vps.parse_registry(NOTE.replace("2027-01-11", "2027-02-29")) == {"alpha": ALPHA, "beta": None}
    assert vps.load_servers([None, {}, ALPHA.as_dict(), {"ip": "oops"}]) == [ALPHA]
    assert vps.load_servers(None) == []


def test_billing_boundary_does_not_roll_forward():
    assert not BETA.payment_due(date(2026, 12, 31))
    assert BETA.payment_due(date(2027, 1, 1))
    assert BETA.payment_due(BETA.paid_until)
    assert BETA.payment_due(date(2027, 2, 1))


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    note = tmp_path / "Реестр VPS.md"
    note.write_text(NOTE, encoding="utf-8-sig")
    return note


def wait_until(app, predicate):
    end = time.monotonic() + 3
    while not predicate() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    assert predicate()


def test_cache_before_worker_then_sync_and_probe(app, registry, monkeypatch):
    cfg = {"vps_registry_path": str(registry), "vps_servers": [BETA.as_dict()]}
    gate = Event()
    worker_ids = []
    read = vps.read_registry

    def slow_read(path):
        worker_ids.append(get_ident())
        assert gate.wait(2)
        return read(path)

    monkeypatch.setattr(vps, "read_registry", slow_read)
    cfg["vps_ssh"] = {"beta": {"user": "reader"}}
    def probe(ip, profile):
        if ip == BETA.ip and profile == {"user": "reader"}:
            return Reading("OK", 42, 33)
        return Reading("Down")
    monkeypatch.setattr(vps, "probe", probe)
    monitor = VpsMonitor(cfg)
    reports = []
    monitor.changed.connect(reports.append)
    monitor.start()
    try:
        assert [s.server for s in reports[0]] == [BETA]
        assert reports[0][0].reading is None
        cfg["widget_mode"] = "mini"
    finally:
        gate.set()
    wait_until(app, lambda: len(reports[-1]) == 2 and reports[-1][-1].reading == Reading("OK", 42, 33))
    assert worker_ids and get_ident() not in worker_ids
    assert reports[-1][0].reading == Reading("Down")
    saved = config.load()
    assert saved["widget_mode"] == "mini"
    assert saved["vps_servers"] == [ALPHA.as_dict(), BETA.as_dict()]
    registry.write_text(NOTE.replace("2026-12-15", "2099-01-01"), encoding="utf-8")
    monitor.poll()
    wait_until(app, lambda: not monitor.busy)
    assert len(worker_ids) == 1
    monitor.sync()
    wait_until(app, lambda: not monitor.busy)
    assert not reports[-1][0].due
    assert config.load()["vps_servers"][0]["paid_until"] == "2099-01-01"


@pytest.mark.parametrize("content", [None, b"", b"\xff", b"## Servers"])
def test_unreadable_or_empty_registry_preserves_cached_servers(app, registry, content, monkeypatch):
    if content is None:
        registry.unlink()
    else:
        registry.write_bytes(content)
    cfg = {"vps_registry_path": str(registry), "vps_servers": [ALPHA.as_dict()]}
    monkeypatch.setattr(vps, "probe", lambda ip, profile: Reading("OK"))
    monitor = VpsMonitor(cfg)
    reports = []
    monitor.changed.connect(reports.append)
    monitor.start()
    wait_until(app, lambda: not monitor.busy)
    assert reports[-1][0].server == ALPHA and reports[-1][0].reading.status == "OK"
    assert not config.CONFIG_PATH.exists()


def test_daily_sync_once_and_midnight_warning(app, registry, monkeypatch):
    monitor = VpsMonitor({"vps_registry_path": str(registry), "vps_servers": [BETA.as_dict()]})
    calls, reports = [], []
    monkeypatch.setattr(monitor, "sync", lambda: calls.append(1))
    monitor.changed.connect(reports.append)
    monitor.start(datetime(2026, 12, 31, 15, 59))
    assert len(calls) == 1 and not reports[-1][0].due
    monitor.tick(datetime(2026, 12, 31, 16, 0))
    monitor.tick(datetime(2026, 12, 31, 16, 1))
    assert len(calls) == 2
    monitor.tick(datetime(2027, 1, 1, 0, 0))
    assert reports[-1][0].due
    monitor.tick(datetime(2027, 1, 1, 17, 4))
    assert len(calls) == 3


def test_sync_deferred_while_busy_no_rewrite_if_unchanged(app, registry, monkeypatch):
    cfg = {"vps_registry_path": str(registry), "vps_servers": [ALPHA.as_dict(), BETA.as_dict()]}
    monitor = VpsMonitor(cfg)
    attempts = []
    monkeypatch.setattr(vps, "probe", lambda ip, profile: attempts.append(ip) or Reading("OK"))
    monitor.start(datetime(2027, 1, 1, 18, 0))
    monitor.tick(datetime(2027, 1, 1, 18, 1))
    monitor.poll()
    monitor.sync()
    wait_until(app, lambda: not monitor.busy)
    assert len(attempts) == 4
    assert not config.CONFIG_PATH.exists()


def test_removing_overdue_server_including_last_removes_warning(app, registry, monkeypatch):
    cfg = {"vps_registry_path": str(registry), "vps_servers": [ALPHA.as_dict(), BETA.as_dict()]}
    monitor = VpsMonitor(cfg)
    reports = []
    monitor.changed.connect(reports.append)
    monkeypatch.setattr(vps, "probe", lambda ip, profile: Reading("OK"))
    registry.write_text(NOTE[:NOTE.index("## beta")], encoding="utf-8")
    monitor.start(datetime(2030, 1, 1))
    wait_until(app, lambda: not monitor.busy)
    assert len(reports[-1]) == 1 and reports[-1][0].due
    registry.write_text("## Серверы\n---\n## См. также\n", encoding="utf-8")
    monitor.sync()
    wait_until(app, lambda: not monitor.busy)
    assert reports[-1] == []
    assert config.load()["vps_servers"] == []


def test_unconfigured_app_does_not_poll_or_change_config(app, registry):
    monitor = VpsMonitor({})
    monitor.start()
    monitor.poll()
    assert not monitor.busy and not monitor._timer.isActive()
    assert not config.CONFIG_PATH.exists()


def test_incomplete_edit_preserves_due_date_and_adds_other_servers(app, registry, monkeypatch):
    cfg = {"vps_registry_path": str(registry), "vps_servers": [ALPHA.as_dict()]}
    registry.write_text(NOTE.replace("2026-12-15", "2026-12-"), encoding="utf-8")
    monkeypatch.setattr(vps, "probe", lambda ip, profile: Reading("Down"))
    monitor = VpsMonitor(cfg)
    monitor.start()
    wait_until(app, lambda: not monitor.busy)
    assert monitor.servers == [ALPHA, BETA]


def test_slow_first_server_does_not_hold_back_other_metrics(app, registry, monkeypatch):
    gate = Event()
    def probe(ip, profile):
        if ip == ALPHA.ip:
            gate.wait(6)
            return Reading("Down")
        return Reading("OK", 5, 31)

    monkeypatch.setattr(vps, "probe", probe)
    monitor = VpsMonitor({"vps_registry_path": str(registry)})
    reports = []
    monitor.changed.connect(reports.append)
    monitor.start()
    try:
        wait_until(app, lambda: len(reports[-1]) == 2 and reports[-1][1].reading is not None)
        assert reports[-1][0].reading is None
        assert reports[-1][1].reading == Reading("OK", 5, 31)
    finally:
        gate.set()
        wait_until(app, lambda: not monitor.busy)
    assert reports[-1][0].reading == Reading("Down")
