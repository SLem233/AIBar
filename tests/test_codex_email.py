import base64
import json
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from aibar import config
from aibar.geoblock import GeoBlockGuard
from aibar.polling import poll_all
from aibar.providers import codex, opencodex
from aibar.ui.settings import SettingsDialog
from aibar.ui.dashboard import ProviderCard
from aibar.ui.tiles import GaugeTile


def login(folder, email):
    folder.mkdir(exist_ok=True)
    payload = base64.urlsafe_b64encode(json.dumps({"email": email}).encode()).decode()
    tokens = {"access_token": "fake-" + email, "id_token": f"x.{payload}.x"}
    (folder / "auth.json").write_text(json.dumps({"tokens": tokens}))


def test_switch_and_restart(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path / "cache")
    monkeypatch.setattr(opencodex, "_client_command", lambda: None)
    cfg = {"providers": ["Codex", "Codex 2"], "codex_email": "A@example.org",
           "codex_second_email": "b@example.org", "codex_home": str(tmp_path / "one"),
           "codex_second_home": str(tmp_path / "two")}
    calls = []

    def request(url, headers, **kwargs):
        calls.append(headers["Authorization"])
        value = 16 if calls[-1].endswith("a@example.org") else 85
        return SimpleNamespace(status_code=200, json=lambda: {
            "rate_limit_reset_credits": {"available_count": 1},
            "rate_limit": {"primary_window": {"used_percent": value}}})

    monkeypatch.setattr(codex.requests, "get", request)
    guard = GeoBlockGuard(lambda url: 200)
    login(tmp_path / "one", "b@example.org")
    a, b = poll_all(cfg, guard, {})
    assert a.error and not a.windows and b.session_percent == 85 and len(calls) == 1
    login(tmp_path / "one", "a@example.org")
    a, old = poll_all(cfg, guard, {})
    assert a.session_percent == 16 and old.stale and old.session_percent == 85
    assert old.fetched_at == b.fetched_at and not old.reset_tickets
    card, tile = ProviderCard(), GaugeTile(old.provider)
    card.update_snapshot(old)
    tile.update_snapshot(old)
    assert card.title.text() == "Codex_2" and tile._caption_text.startswith("Codex_2")
    assert not card.gauge.isEnabled() and not tile.gauge.isEnabled()
    assert old.fetched_at.astimezone().strftime("%H:%M") in str(old.extra)
    for path in config.CONFIG_DIR.iterdir():
        assert "fake-" not in path.read_text() and "@example" not in path.read_text()
    calls.clear()
    paused = poll_all(cfg, GeoBlockGuard(lambda url: 403), {})
    assert [s.session_percent for s in paused] == [16, 85] and not calls
    cfg["providers"] = ["Codex"]
    assert len(poll_all(cfg, guard, {})) == 1
    cfg["providers"].append("Codex 2")
    assert poll_all(cfg, guard, {})[1].session_percent == 85
    login(tmp_path / "two", "b@example.org")
    login(tmp_path / "one", "b@example.org")
    login(tmp_path / "two", "a@example.org")
    both = poll_all(cfg, guard, {})
    assert [s.session_percent for s in both] == [16, 85] and not any(s.error for s in both)
    cfg["codex_second_email"] = "unknown@example.org"
    assert not poll_all(cfg, guard, {})[1].windows


def test_email_settings(tmp_path):
    app = QApplication.instance() or QApplication([])
    cfg = {"providers": ["Codex"]}
    dialog = SettingsDialog(cfg)
    assert not dialog._checks["Codex 2"].isChecked()
    dialog.codex_email.setText("  One@example.org ")
    dialog.codex_second_email.setText("Two@example.org")
    dialog._checks["Codex 2"].setChecked(True)
    dialog.apply_to(cfg)
    assert cfg["providers"] == ["Codex", "Codex 2"]
    assert cfg["codex_email"] == "one@example.org"
    dialog._checks["Codex 2"].setChecked(False)
    dialog.apply_to(cfg)
    assert cfg["providers"] == ["Codex"] and cfg["codex_second_email"] == "two@example.org"


def test_login_uses_isolated_homes(monkeypatch, tmp_path):
    import os
    import shutil
    import subprocess
    from pathlib import Path
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setenv("CODEX_HOME", "original")
    monkeypatch.setattr(shutil, "which", lambda name: "codex.exe")
    launches = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: launches.append((args, kw["env"]["CODEX_HOME"])))
    dialog = SettingsDialog({"providers": ["Codex", "Codex 2"]})
    dialog.codex_email.setText("a@example.org")
    dialog.codex_second_email.setText("b@example.org")
    for button in dialog.login_buttons:
        button.click()
    assert len(launches) == 2 and launches[0][1] != launches[1][1]
    assert os.environ["CODEX_HOME"] == "original"
    for args, home in launches:
        assert args[:2] == ["codex.exe", "login"]
        assert Path(home).is_dir() and Path(home).is_relative_to(tmp_path)
    login(Path(launches[1][1]), "b@example.org")
    cfg = dialog.apply_to({})
    assert codex.matching_tokens(cfg, True)["access_token"] == "fake-b@example.org"


def test_tray_uses_card_names():
    from unittest.mock import Mock
    from aibar.main import AIBarApp
    from aibar.providers.base import ProviderSnapshot, RateWindow
    app = QApplication.instance() or QApplication([])
    controller = Mock()
    snapshots = [ProviderSnapshot(name, windows=[RateWindow("Неделя", 38)], profile_key="email-example")
                 for name in ("Codex", "Codex 2")]
    AIBarApp.on_snapshots(controller, snapshots)
    tooltip = controller.tray.setToolTip.call_args.args[0]
    assert "Codex_1" in tooltip and "Codex_2" in tooltip


def test_hiding_second_during_refresh_discards_old_result(monkeypatch):
    from aibar import main
    app = QApplication.instance() or QApplication([])
    poller = main.UsagePoller({"providers": ["Codex", "Codex 2"]})
    results = []
    poller.snapshots_ready.connect(results.append)

    def poll(cfg, guard, last_good):
        if "Codex 2" in cfg["providers"]:
            poller.set_config({"providers": ["Codex"]})
            poller.poll()
        return cfg["providers"]

    monkeypatch.setattr(main, "poll_all", poll)
    monkeypatch.setattr(main.threading.Thread, "start", lambda thread: thread.run())
    poller.poll()
    app.processEvents()
    assert results == [["Codex"]]
