import json
import time

import pytest

from aibar import config
from aibar.providers import codex_pool, opencodex


@pytest.fixture
def ocx_home(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCODEX_HOME", str(tmp_path))
    return tmp_path


def test_offline_pool_excludes_main_and_expired_rows(ocx_home):
    now_ms = int(time.time() * 1000)
    cache = {
        "quotas": {
            "__main__": {"weeklyPercent": 1, "updatedAt": now_ms},
            "pool-a": {"weeklyPercent": 25, "resetCredits": 0, "updatedAt": now_ms},
            "pool-b": {"weeklyPercent": 32, "resetCredits": 3, "updatedAt": now_ms},
            "expired": {"weeklyPercent": 46, "updatedAt": now_ms - 7 * 3600 * 1000},
        },
    }
    (ocx_home / codex_pool.QUOTA_CACHE).write_text(json.dumps(cache), encoding="utf-8")
    (ocx_home / "codex-accounts.json").mkdir()  # No credentials are needed.
    snap = codex_pool.fetch()
    assert snap.error is None
    assert snap.source == "Кэш OpenCodex"
    assert [w.used_percent for w in snap.windows] == [25, 32]
    assert [(t.count, t.label) for t in snap.reset_tickets] == [(0, "Аккаунт 2"), (3, "Аккаунт 3")]


def test_missing_or_damaged_cache(ocx_home):
    assert codex_pool.fetch().error
    (ocx_home / codex_pool.QUOTA_CACHE).write_text("{", encoding="utf-8")
    assert codex_pool.fetch().error


def test_migration_adds_pool_once_and_respects_manual_removal(ocx_home):
    (ocx_home / codex_pool.QUOTA_CACHE).write_text("{}", encoding="utf-8")
    data = config._migrate({"providers": ["Claude", "Codex"]})
    assert data["providers"] == ["Claude", "Codex", "Codex Пул"]
    data["providers"].remove("Codex Пул")
    assert config._migrate(data)["providers"] == ["Claude", "Codex"]


def test_proxy_keeps_main_and_pool_separate_and_reads_only_ticket_summaries(monkeypatch):
    def read(_client, *args):
        if args == ("reset-credits", "main"):
            return {"available_count": 0}
        assert args == ("list", "openai", "--quota")
        return {"accounts": [
            {"id": "__main__", "provider": "openai", "quota": {"shortPercent": 18}},
            {"id": "pool-a", "provider": "openai", "active": True, "plan": "plus",
             "quota": {"weeklyPercent": 65, "resetCredits": 2}},
        ]}

    monkeypatch.setattr(opencodex, "_read", read)
    names = {"Codex", "Codex Пул"}
    snaps = opencodex._source_snapshots(None, "openai", names)
    assert snaps["Codex"].session_percent == 18
    assert snaps["Codex"].reset_tickets[0].count == 0
    assert snaps["Codex Пул"].session_percent == 65
    assert snaps["Codex Пул"].reset_tickets[0].count == 2
    assert snaps["Codex Пул"].extra["Выбран"] == "Аккаунт 2"


def test_ticket_lookup_refuses_shell_syntax_and_wrong_account(monkeypatch):
    calls = []

    def read(_client, *args):
        calls.append(args)
        return {"accountId": "different", "remaining": 1}

    monkeypatch.setattr(opencodex, "_read", read)
    assert opencodex._ticket_summary(None, "xai", {"id": "id & echo"}, {}) is None
    assert not calls
    assert opencodex._ticket_summary(None, "xai", {"id": "account"}, {}) is None
    assert calls == [("grok-reset-coupons", "account")]
