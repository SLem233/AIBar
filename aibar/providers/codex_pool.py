"""Offline fallback for the Codex accounts listed by OpenCodex."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from . import opencodex
from .base import PoolAccount, ProviderSnapshot, ResetTickets, parse_unix, ticket_count
from .pool_billing import accounts

OCX_HOME = Path.home() / ".opencodex"
QUOTA_CACHE = "codex-quota-cache.json"
MAX_AGE_SECONDS = 6 * 3600


def cache_path() -> Path:
    override = os.environ.get("OPENCODEX_HOME", "").strip()
    home = Path(override).expanduser() if override else OCX_HOME
    return home / QUOTA_CACHE


def _cache():
    path = cache_path()
    try:
        with path.open(encoding="utf-8-sig") as file:
            # Та же точность, что у updatedAt. Округление NTFS до микросекунд
            # иногда сдвигает только что записанный файл в будущее.
            cache_time = parse_unix(os.fstat(file.fileno()).st_mtime_ns // 1_000_000 / 1000)
            data = json.load(file)
    except (OSError, ValueError):
        return {}, None
    quotas = data.get("quotas") if isinstance(data, dict) else None
    return (quotas if isinstance(quotas, dict) else {}), cache_time


def _cached_accounts(quotas: dict) -> dict[str, PoolAccount]:
    return accounts([{"id": key, "provider": "openai"} for key, q in quotas.items() if isinstance(q, dict)])


def discover() -> list[PoolAccount]:
    """Список для настроек без чтения файлов авторизации и без запроса квот."""
    client = opencodex._client_command()
    if client:
        rows = opencodex._read(client, "list", "openai").get("accounts")
        if isinstance(rows, list):
            return list(accounts(rows).values())
    quotas, _ = _cache()
    return list(_cached_accounts(quotas).values())


def fetch(cfg: dict | None = None) -> ProviderSnapshot:
    snap = ProviderSnapshot("Codex Пул", source="Кэш OpenCodex")
    quotas, cache_time = _cache()
    now = datetime.now(timezone.utc)
    if not quotas:
        snap.error = "Квоты пула недоступны — запустите OpenCodex"
        return snap

    pool = _cached_accounts(quotas)
    snap.pool_accounts = list(pool.values())
    for account_id, account in pool.items():
        quota = quotas[account_id]
        updated = quota.get("updatedAt")
        observed_at = parse_unix(updated / 1000) if type(updated) in (int, float) else cache_time
        if observed_at is None or not 0 <= (now - observed_at).total_seconds() <= MAX_AGE_SECONDS:
            continue
        windows = opencodex.quota_windows(quota, codex=True)
        if not windows:
            continue
        label = account.label
        for window in windows:
            window.label = f"{window.label} · {label}"
        snap.windows.extend(windows)
        count = ticket_count(quota.get("resetCredits"))
        if count is not None:
            snap.reset_tickets.append(ResetTickets(count, label))
        snap.fetched_at = min(snap.fetched_at, observed_at)

    if not snap.windows:
        snap.error = "Свежих квот пула нет — обновите лимиты в OpenCodex"
    return snap
