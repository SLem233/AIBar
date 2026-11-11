"""Ошибки, согласованный снимок и повторные запросы статистики."""

import json
import sqlite3
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QTimer

from aibar import agentstats, stats_refresh
from aibar.stats_server import StatsServer
from test_agentstats import ledger, vault  # общие фикстуры настоящей SQLite/карточек
from test_stats_refresh_integration import running, spin, journal, payload


def status(server):
    with urlopen(server.url.replace("agentpulse_stats.html", "data.json")) as reply:
        return json.load(reply)


def test_collector_failure_keeps_snapshot_and_next_cycle_recovers(running):
    app, holder, _, root, _ = running
    before = status(holder.stats.server)
    config = root / "config" / "config.yaml"
    original = config.read_text(encoding="utf-8")
    config.write_text("invalid: [", encoding="utf-8")
    journal(root, "after-error")
    holder.stats.refresh()
    spin(app, lambda: not holder.stats.busy)
    failed = status(holder.stats.server)
    assert failed["error"] and not failed["refreshing"]
    assert failed["data"] == before["data"]
    assert failed["revision"] == before["revision"]
    config.write_text(original, encoding="utf-8")
    holder.stats.refresh()
    spin(app, lambda: not holder.stats.busy)
    recovered = status(holder.stats.server)
    assert not recovered["error"]
    assert "after-error" in {s["session_id"] for s in recovered["data"]["sessions"]}


def test_timeout_preserves_snapshot_and_releases_worker(running, monkeypatch):
    app, holder, _, _, _ = running
    before = status(holder.stats.server)
    monkeypatch.setattr(stats_refresh, "COLLECT_TIMEOUT", 0.001)
    holder.stats.refresh()
    spin(app, lambda: not holder.stats.busy)
    after = status(holder.stats.server)
    assert "120 секунд" in after["error"]
    assert after["data"] == before["data"]
    assert holder.stats._process is None


def test_missing_python_shows_cached_data_with_explicit_warning(running):
    app, holder, opened, root, _ = running
    holder.stats.set_config({**holder.cfg, "agentpulse_python": str(root / "missing.exe")})
    holder.show_stats()
    spin(app, lambda: bool(opened))
    assert "old-session" in {s["session_id"] for s in payload(opened[-1])["sessions"]}
    assert "agentpulse_python" in status(holder.stats.server)["error"]


def test_simultaneous_requests_keep_qt_responsive_and_start_only_one_process(running, monkeypatch):
    app, holder, opened, _, _ = running
    release = threading.Event()
    started = threading.Event()
    calls = []

    class SlowProcess:
        returncode = 0

        def __init__(self, *args, **kwargs):
            calls.append(args)
            started.set()

        def communicate(self, timeout=None):
            assert release.wait(5)
            return None, b""

        def kill(self):
            release.set()

    monkeypatch.setattr(stats_refresh.subprocess, "Popen", SlowProcess)
    beats = []
    heartbeat = QTimer()
    heartbeat.timeout.connect(lambda: beats.append(1))
    heartbeat.start(10)
    try:
        holder.show_stats()
        spin(app, started.is_set)
        for _ in range(10):
            holder.show_stats()
            holder.stats.refresh()
        spin(app, lambda: len(beats) >= 3)
        assert len(calls) == 1 and not opened
        release.set()
        spin(app, lambda: bool(opened))
        assert len(opened) == 1 and not holder.stats.busy
    finally:
        release.set()
        heartbeat.stop()


def test_close_stops_active_process_and_is_idempotent(running, monkeypatch):
    app, holder, _, _, _ = running
    release = threading.Event()
    started = threading.Event()
    killed = []

    class Process:
        returncode = 1

        def __init__(self, *args, **kwargs):
            started.set()

        def communicate(self, timeout=None):
            release.wait(5)
            return None, b""

        def kill(self):
            killed.append(True)
            release.set()

    monkeypatch.setattr(stats_refresh.subprocess, "Popen", Process)
    holder.stats.refresh()
    spin(app, started.is_set)
    holder.stats.close()
    holder.stats.close()
    holder.stats.refresh()
    assert killed == [True]
    assert not holder.stats._worker.is_alive()


def test_config_change_during_collect_is_applied_before_opening(running, monkeypatch):
    app, holder, opened, _, _ = running
    release = threading.Event()
    calls = []

    class Process:
        returncode = 0

        def __init__(self, command, **kwargs):
            calls.append(command)

        def communicate(self, timeout=None):
            assert release.wait(5)
            return None, b""

    monkeypatch.setattr(stats_refresh.subprocess, "Popen", Process)
    holder.show_stats()
    spin(app, lambda: len(calls) == 1)
    holder.stats.set_config({**holder.cfg, "agentpulse_outliers_since": "2026-11-01"})
    release.set()
    spin(app, lambda: bool(opened))
    assert len(calls) == 2
    assert payload(opened[0])["outliers_since"] == "2026-11-01"


def test_first_open_with_missing_ledger_reports_error_without_empty_page(running, monkeypatch):
    app, holder, opened, root, _ = running
    warnings = []
    monkeypatch.setattr(agentstats.QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    controller = stats_refresh.StatsController({
        "agentpulse_db": str(root / "absent.db"), "agentpulse_python": str(root / "absent.exe"),
    })
    try:
        controller.open()
        spin(app, lambda: bool(warnings))
        assert "agentpulse_python" in warnings[0]
        assert not opened and not controller.server.has_data
    finally:
        controller.close()
        controller.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_server_only_exposes_snapshot_and_declared_cards(ledger, vault, tmp_path):
    data = agentstats.load_data(ledger, vault)
    out = agentstats.write_snapshot(data, tmp_path / "agentpulse_stats.html", vault)
    server = StatsServer()
    try:
        with pytest.raises(HTTPError) as absent:
            urlopen(server.url)
        assert absent.value.code == 503
        server.publish(data, out)
        assert "live.js" in urlopen(server.url).read().decode("utf-8")
        base = server.url.rsplit("/", 1)[0] + "/"
        assert "Описание" in urlopen(base + "cards/AIBar.html").read().decode("utf-8")
        assert "fetch(" in urlopen(base + "live.js").read().decode("utf-8")
        for route in ("config.json", "../ledger.db", "cards/../../config.json"):
            with pytest.raises(HTTPError) as denied:
                urlopen(base + route)
            assert denied.value.code == 404
        with pytest.raises(HTTPError) as wrong_host:
            urlopen(Request(server.url, headers={"Host": "untrusted.example"}))
        assert wrong_host.value.code == 403
        with pytest.raises(HTTPError) as no_token:
            urlopen(server.url.split(server._prefix)[0] + "/agentpulse_stats.html")
        assert no_token.value.code == 404
    finally:
        server.close()


def test_ledger_tables_are_read_from_one_snapshot(ledger, monkeypatch):
    connect = sqlite3.connect
    with connect(ledger) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
    modified = []

    def open_with_writer(*args, **kwargs):
        connection = connect(*args, **kwargs)

        def concurrent_write(sql):
            if "FROM daily_activity" in sql and not modified:
                with connect(ledger) as writer:
                    writer.execute("UPDATE sessions SET output_tokens=999 WHERE session_id='s1'")
                    writer.execute("UPDATE daily_activity SET output_tokens=999 WHERE session_id='s1'")
                modified.append(True)

        connection.set_trace_callback(concurrent_write)
        return connection

    monkeypatch.setattr(agentstats.sqlite3, "connect", open_with_writer)
    data = agentstats.load_data(ledger)
    assert modified
    assert next(s for s in data["sessions"] if s["session_id"] == "s1")["output_tokens"] == 200
    assert data["daily"][0]["output_tokens"] == 200
    assert agentstats.load_data(ledger)["daily"][0]["output_tokens"] == 999


def test_browser_address_survives_application_restart(tmp_path):
    endpoint = tmp_path / "stats_endpoint.json"
    first = StatsServer(endpoint)
    old_url = first.url
    first.close()
    second = StatsServer(endpoint)
    try:
        assert second.url == old_url
        assert status(second)["data"] is None  # новый процесс не выдаёт старые данные за свежие
    finally:
        second.close()


def test_invalid_endpoint_file_is_replaced_with_local_address(tmp_path):
    endpoint = tmp_path / "stats_endpoint.json"
    endpoint.write_text('{"port": -1, "token": "../../bad"}', encoding="utf-8")
    server = StatsServer(endpoint)
    try:
        assert server.url.startswith("http://127.0.0.1:")
        saved = json.loads(endpoint.read_text(encoding="utf-8"))
        assert saved["port"] > 0 and "/" not in saved["token"]
    finally:
        server.close()


def test_open_browser_reconnects_after_server_restart(ledger, vault, tmp_path):
    from playwright.sync_api import sync_playwright

    endpoint = tmp_path / "endpoint.json"
    data = agentstats.load_data(ledger, vault)
    out = agentstats.write_snapshot(data, tmp_path / "agentpulse_stats.html", vault)
    first = StatsServer(endpoint)
    first.publish(data, out)
    second = None
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True)
            try:
                page = browser.new_page()
                with page.expect_response("**/data.json"):
                    page.goto(first.url)
                first.close()
                data["sessions"][0]["title"] = "after-server-restart"
                agentstats.write_snapshot(data, out, vault)
                second = StatsServer(endpoint)
                second.publish(data, out)
                page.wait_for_function("document.body.innerText.includes('after-server-restart')", timeout=8000)
                assert page.url == first.url
            finally:
                browser.close()
    finally:
        if second is not None:
            second.close()
        else:
            first.close()
