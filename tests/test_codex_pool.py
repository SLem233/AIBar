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
    assert [t.count for t in snap.reset_tickets] == [0, 3]
    assert [w.label for w in snap.windows] == [
        f"Неделя · {t.label}" for t in snap.reset_tickets
    ]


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
    assert snaps["Codex Пул"].extra["Выбран"] == snaps["Codex Пул"].reset_tickets[0].label
    assert snaps["Codex"].reset_tickets[0].label == ""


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


@pytest.mark.parametrize("change", ["reorder", "missing", "reauth-or-expiry"])
def test_pool_labels_follow_identity_across_sources(ocx_home, monkeypatch, change):
    now_ms = int(time.time() * 1000)
    quota_a = {"weeklyPercent": 25, "resetCredits": 0, "updatedAt": now_ms}
    quota_b = {"weeklyPercent": 65, "resetCredits": 3, "updatedAt": now_ms}

    def live(accounts, needs_reauth=False):
        def read(_client, *args):
            assert args == ("list", "openai", "--quota")
            return {"accounts": [
                {"id": key, "provider": "openai", "quota": quota, "active": key == "pool-b",
                 "needsReauth": needs_reauth and key == "pool-a"}
                for key, quota in accounts
            ]}

        monkeypatch.setattr(opencodex, "_read", read)
        return opencodex._source_snapshots(("mock",), "openai", {"Codex Пул"})["Codex Пул"]

    def cached(accounts):
        path = ocx_home / codex_pool.QUOTA_CACHE
        path.write_text(json.dumps({"quotas": dict(accounts)}), encoding="utf-8")
        return codex_pool.fetch()

    baseline = [("pool-a", quota_a), ("pool-b", quota_b)]
    before = live(baseline)
    label_a, label_b = [ticket.label for ticket in before.reset_tickets]
    assert label_a != label_b
    assert "pool-a" not in label_a and "pool-b" not in label_b
    if change == "reorder":
        after_live = live(list(reversed(baseline)))
        after_cache = cached(list(reversed(baseline)))
    elif change == "missing":
        after_live = live(baseline[1:])
        after_cache = cached(baseline[1:])
    else:
        after_live = live(baseline, needs_reauth=True)
        expired_a = {**quota_a, "updatedAt": now_ms - 7 * 3600 * 1000}
        after_cache = cached([("pool-a", expired_a), ("pool-b", quota_b)])

    for snap in [after_live, after_cache]:
        assert next(w.label for w in snap.windows if w.used_percent == 65) == f"Неделя · {label_b}"
        assert next(t.label for t in snap.reset_tickets if t.count == 3) == label_b
        if change == "reorder":
            assert next(t.label for t in snap.reset_tickets if t.count == 0) == label_a
        else:
            assert len(snap.windows) == len(snap.reset_tickets) == 1
    assert after_live.extra["Выбран"] == label_b
