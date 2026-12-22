import json
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from aibar.geoblock import GeoBlockGuard
from aibar.polling import poll_all
from aibar.providers import codex, opencodex
from aibar.ui.dashboard import DashboardWindow
from aibar.ui.settings import SettingsDialog
from aibar.ui.widget import DesktopWidget


def test_pinned_profiles_are_independent(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    cfg = {"providers": ["Codex", "Codex 2"]}
    for name in ("first", "second"):
        folder = tmp_path / name
        folder.mkdir()
        tokens = {"account_id": name, "access_token": "fake-" + name}
        (folder / "auth.json").write_text(json.dumps({"tokens": tokens}))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "second"))
    dialog = SettingsDialog(cfg)
    dialog.codex_home.setText(str(tmp_path / "first"))
    dialog.codex_second_home.setText(str(tmp_path / "second"))
    dialog.apply_to(cfg)
    assert cfg["providers"] == ["Codex", "Codex 2"]
    assert "fake-" not in json.dumps(cfg)
    monkeypatch.setattr(opencodex, "_client_command", lambda: None)
    usage = {"first": 14, "second": 78}
    calls = []

    def request(url, headers, **kwargs):
        key = headers["ChatGPT-Account-Id"]
        calls.append((url, key, headers["Authorization"]))
        return SimpleNamespace(status_code=200 if key in usage else 401, json=lambda: {
            "plan_type": "plus",
            "rate_limit": {"primary_window": {"used_percent": usage[key]},
                           "secondary_window": {"used_percent": 22, "limit_window_seconds": 604800}},
            "rate_limit_reset_credits": {"available_count": int(key == "second")},
        })

    monkeypatch.setattr(codex.requests, "get", request)
    guard = GeoBlockGuard(lambda url: 200)
    last = {}
    snaps = poll_all(cfg, guard, last)
    assert calls == [(codex.USAGE_URL, k, "Bearer fake-" + k) for k in usage]
    assert [s.session_percent for s in snaps] == [14, 78]
    dashboard, widget = DashboardWindow(), DesktopWidget()
    dashboard.update_snapshots(snaps)
    widget.update_snapshots(snaps)
    assert list(dashboard._cards) == list(widget._tiles) == cfg["providers"]
    assert [c.tickets.text() for c in dashboard._cards.values()] == ["🎟 0", "🎟 1"]
    usage.pop("second")
    usage["first"] = 25
    first, second = poll_all(cfg, guard, last)
    assert first.session_percent == 25 and not first.stale
    assert second.stale and second.session_percent == 78 and not second.reset_tickets
    calls.clear()
    assert all(s.paused for s in poll_all(cfg, GeoBlockGuard(lambda url: 403), last))
    assert not calls
    cfg["codex_home"] = str(tmp_path / "second")
    duplicate = poll_all(cfg, guard, last)[1]
    assert duplicate.error and not duplicate.windows
    cfg["codex_home"] = str(tmp_path / "first")
    calls.clear()
    cfg["codex_second_home"] = cfg["codex_home"]
    assert poll_all(cfg, guard, {})[1].error
    assert len(calls) == 1

    cfg["codex_second_home"] = str(tmp_path / "missing")
    changed = poll_all(cfg, guard, last)[1]
    assert changed.error and not changed.windows


def test_second_profile_tickets_and_broken_login(tmp_path, monkeypatch):
    cfg = {"codex_second_home": str(tmp_path)}
    auth = tmp_path / "auth.json"
    auth.write_text("{")
    assert codex.fetch_second(cfg).error
    auth.write_text("{}")
    assert codex.fetch_second(cfg).error
    auth.write_text(json.dumps({"tokens": {"access_token": "fake"}}))

    def request(url, **kwargs):
        assert not kwargs["allow_redirects"]
        if url == codex.TICKETS_URL:
            return SimpleNamespace(status_code=200, json=lambda: {"available_count": 3})
        return SimpleNamespace(status_code=200, json=lambda: {
            "rate_limit": {"primary_window": {"used_percent": 1, "limit_window_seconds": 18000}},
            "credits": {"balance": 5},
        })

    monkeypatch.setattr(codex.requests, "get", request)
    snap = codex.fetch_second(cfg)
    assert snap.reset_tickets[0].count == 3 and snap.extra["Кредиты"] == "5"
    assert snap.windows[0].label == "Сессия (5ч)"


def test_broken_proxy_does_not_stop_native_providers(monkeypatch):
    def broken(names):
        raise ValueError("malformed response")

    monkeypatch.setattr(opencodex, "fetch", broken)
    cfg = {"providers": ["Codex 2"], "codex_second_home": "missing"}
    assert poll_all(cfg, GeoBlockGuard(lambda url: 200), {})[0].error


def test_invalid_profile_does_not_break_polling(monkeypatch):
    monkeypatch.setattr(opencodex, "_client_command", lambda: None)
    cfg = {"providers": ["Codex 2"], "codex_second_home": "~invalid/path"}
    assert poll_all(cfg, GeoBlockGuard(lambda url: 200), {})[0].error
