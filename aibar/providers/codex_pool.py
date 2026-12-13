"""Offline fallback for the Codex accounts listed by OpenCodex."""

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .base import ProviderSnapshot, ResetTickets, parse_unix, ticket_count
from .opencodex import quota_windows

OCX_HOME = Path.home() / ".opencodex"
QUOTA_CACHE = "codex-quota-cache.json"
MAX_AGE_SECONDS = 6 * 3600


def cache_path() -> Path:
    override = os.environ.get("OPENCODEX_HOME", "").strip()
    home = Path(override).expanduser() if override else OCX_HOME
    return home / QUOTA_CACHE


def fetch(cfg: dict | None = None) -> ProviderSnapshot:
    snap = ProviderSnapshot("Codex Пул", source="Кэш OpenCodex")
    now = datetime.now(timezone.utc)
    path = cache_path()
    try:
        cache_time = parse_unix(path.stat().st_mtime)
        with path.open(encoding="utf-8-sig") as file:
            data = json.load(file)
    except (OSError, ValueError):
        data = None
    quotas = data.get("quotas") if isinstance(data, dict) else None
    if not isinstance(quotas, dict):
        snap.error = "Квоты пула недоступны — запустите OpenCodex"
        return snap

    account_number = 1  # The main account is shown separately.
    for account_id, quota in quotas.items():
        if account_id == "__main__" or not isinstance(quota, dict):
            continue
        updated = quota.get("updatedAt")
        observed_at = parse_unix(updated / 1000) if type(updated) in (int, float) else cache_time
        if observed_at is None or not 0 <= (now - observed_at).total_seconds() <= MAX_AGE_SECONDS:
            continue
        windows = quota_windows(quota, codex=True)
        if not windows:
            continue
        account_number += 1
        label = f"Аккаунт {account_number}"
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
