"""Регрессия: настоящий журнал → сбор AgentPulse → штатная статистика AIBar."""

import json
import os
import re
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from aibar import agentstats, main

AGENTPULSE = Path(os.environ.get(
    "AGENTPULSE_ROOT", Path(agentstats.DEFAULT_DB).parent.parent
))
PYTHON = AGENTPULSE / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def spin(app, predicate, timeout=15):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    assert predicate(), "Фоновое обновление не завершилось"


def journal(root, sid):
    ts = datetime.now(timezone.utc).isoformat()
    entries = [
        {"type": "session_meta", "payload": {"id": sid, "cwd": str(root)}},
        {"type": "event_msg", "payload": {"type": "user_message", "message": sid}},
        {"type": "event_msg", "payload": {"type": "token_count", "info": {
            "total_token_usage": {"input_tokens": 100, "output_tokens": 25}
        }}},
    ]
    path = root / "sessions" / f"rollout-{sid}.jsonl"
    path.write_text("\n".join(json.dumps({"timestamp": ts, **e}) for e in entries) + "\n",
                    encoding="utf-8")
    return path


@pytest.fixture
def running(tmp_path, monkeypatch):
    if not PYTHON.is_file():
        pytest.skip("Интеграция требует установленного AgentPulse (AGENTPULSE_ROOT)")
    app = QApplication.instance() or QApplication([])
    (tmp_path / "sessions").mkdir()
    cfgdir = tmp_path / "config"
    cfgdir.mkdir()
    db = tmp_path / "ledger.db"
    (cfgdir / "config.yaml").write_text(json.dumps({
        "sources": {"codex": str(tmp_path / "sessions"),
                    "claude_code": str(tmp_path / "none"),
                    "cursor_user_dir": str(tmp_path / "none"),
                    "grok": str(tmp_path / "none")},
        "cursor_usage": {"enabled": False}, "ledger_db": str(db),
    }), encoding="utf-8")
    (cfgdir / "projects.yaml").write_text(json.dumps({"projects": [
        {"name": "Freshness", "path": str(tmp_path)}
    ]}), encoding="utf-8")
    journal(tmp_path, "old-session")
    env = {**os.environ, "PYTHONUTF8": "1", "AGENTPULSE_CONFIG": str(cfgdir)}
    subprocess.run([str(PYTHON), "-m", "agentpulse.cli", "collect"],
                   cwd=AGENTPULSE, env=env, check=True, capture_output=True, timeout=30)
    cfg = {**main.config.DEFAULTS, "providers": [], "widget_enabled": False,
           "agentpulse_db": str(db), "agentpulse_cards": str(tmp_path / "cards"),
           "agentpulse_python": str(PYTHON), "agentpulse_config": str(cfgdir)}
    monkeypatch.setattr(main.config, "load", lambda: cfg)
    monkeypatch.setattr(main.config, "save", lambda _: None)
    monkeypatch.setattr(main, "poll_all", lambda *_: [])
    monkeypatch.setattr(main.UpdateChecker, "check", lambda _: None)
    monkeypatch.setattr(agentstats, "CONFIG_DIR", tmp_path / "output")
    opened = []
    monkeypatch.setattr(agentstats.QDesktopServices, "openUrl", lambda u: opened.append(u.toString()))
    holder = main.AIBarApp(app)
    if hasattr(holder, "stats"):
        spin(app, lambda: not holder.stats.busy)
    try:
        yield app, holder, opened, tmp_path, db
    finally:
        holder.timer.stop()
        holder.update_timer.stop()
        if hasattr(holder, "stats"):
            holder.stats.close()
        holder.tray.hide()
        holder.widget.close()
        holder.dashboard.close()
        # close() лишь скрывает окно. Удаляем QObject вместе с фильтрами topmost
        # до уничтожения QApplication, иначе Windows Qt падает на выгрузке.
        if hasattr(holder, "stats"):
            app.aboutToQuit.disconnect(holder.stats.close)
            holder.stats.deleteLater()
        for obj in (holder.widget, holder.dashboard, holder.tray, holder.timer,
                    holder.update_timer, holder.poller, holder.update_checker):
            obj.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def payload(url):
    with urlopen(url, timeout=5) as response:
        text = response.read().decode("utf-8")
    return json.loads(re.search(r"const RAW = (.*?);\s*\n", text).group(1))


def test_normal_stats_entry_collects_new_source_session(running):
    app, holder, opened, root, db = running
    journal(root, "fresh-session")  # новый источник после старого снимка
    holder.widget.show()
    QTest.mouseClick(holder.widget, Qt.RightButton)
    menu = holder.widget._context_menu
    next(a for a in menu.actions() if a.text() == "Статистика").trigger()
    menu.close()
    spin(app, lambda: bool(opened))
    data = payload(opened[-1])
    assert "fresh-session" in {s["session_id"] for s in data["sessions"]}
    with sqlite3.connect(db) as con:
        assert con.execute("SELECT project FROM sessions WHERE session_id='fresh-session'").fetchone() == ("Freshness",)
    assert any(d["session_id"] == "fresh-session" for d in data["daily"])


def test_open_browser_page_updates_from_timer_and_keeps_filters(running):
    from playwright.sync_api import sync_playwright

    app, holder, opened, root, _ = running
    menu = holder.tray.contextMenu()
    next(a for a in menu.actions() if a.text() == "Статистика").trigger()
    spin(app, lambda: bool(opened))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        try:
            page = browser.new_page()
            page.goto(opened[-1])
            page.evaluate("state.period=7; state.group='week'; state.actProject='Freshness'; render()")
            journal(root, "arrived-while-open")
            holder.timer.start(500)  # настоящий таймер приложения, без ручного collect
            spin(app, lambda: "arrived-while-open" in page.inner_text("body"), timeout=20)
            assert page.evaluate("state.period") == 7
            assert page.evaluate("state.group") == "week"
            assert page.evaluate("state.actProject") == "Freshness"
            assert len(opened) == 1  # вкладка обновилась, новая не открывалась
        finally:
            browser.close()
