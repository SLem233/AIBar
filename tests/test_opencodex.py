import json
import time

from aibar.providers import opencodex


def test_windows_finds_npm_install_without_path(tmp_path):
    appdata = tmp_path / "Application Data"
    program_files = tmp_path / "Program Files"
    module = appdata / "npm/node_modules/@bitkyc08/opencodex/bin/ocx.mjs"
    node = program_files / "nodejs/node.exe"
    for path in (module, node):
        path.parent.mkdir(parents=True)
        path.touch()
    assert opencodex._windows_client_command([], {
        "APPDATA": str(appdata), "ProgramFiles": str(program_files),
    }) == (str(node), str(module))


def test_reads_recent_unambiguous_grok_cache_when_client_is_unavailable(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCODEX_HOME", str(tmp_path))
    monkeypatch.setattr(opencodex, "_client_command", lambda: None)
    cache = tmp_path / "provider-account-quota-cache.json"
    quota = {"weeklyPercent": 24, "updatedAt": int(time.time() * 1000)}
    cache.write_text(json.dumps({"version": 1, "rows": {"xai\0active": quota}}), encoding="utf-8")
    snap = opencodex.fetch({"Grok"})["Grok"]
    assert snap.session_percent == 24
    assert snap.source == "Кэш OpenCodex"
    assert snap.reset_tickets == []

    cache.write_text(json.dumps({
        "version": 1, "rows": {"xai\0active": quota, "xai\0other": quota},
    }), encoding="utf-8")
    assert opencodex.fetch({"Grok"}) == {}


def test_cli_quotas_and_tickets_for_all_sources(monkeypatch):
    from types import SimpleNamespace

    def run(command, **kwargs):
        assert command[0:2] == ["ocx", "account"] and command[-1] == "--json"
        action, target = command[2:4]
        if action == "list":
            quota = {"fiveHourPercent": 18, "shortPercent": 34,
                     "customWindows": [{"label": "Extra", "percent": 51}, {"rejected": True}]}
            data = {"accounts": [{"provider": target, "id": "a", "active": True,
                                  "quota": quota}]}
        else:
            data = {
                "reset-credits": {"available_count": 3},
                "anthropic-reset-grants": {"eligible": True, "accountId": "a",
                                           "grants": [{"usableNow": True, "resetsLeft": 2}]},
                "grok-reset-coupons": {"accountId": "a", "remaining": 0},
            }[action]
        return SimpleNamespace(returncode=0, stdout=json.dumps(data))

    monkeypatch.setattr(opencodex, "_client_command", lambda: ("ocx",))
    monkeypatch.setattr(opencodex.subprocess, "run", run)
    names = {"Claude", "Codex Пул", "Grok", "Z.ai"}
    result = opencodex.fetch(names)
    assert set(result) == names
    assert result["Codex Пул"].session_percent == 34
    assert result["Z.ai"].weekly_percent == 51
    assert [result[n].reset_tickets[0].count for n in ("Claude", "Codex Пул", "Grok")] == [2, 3, 0]
