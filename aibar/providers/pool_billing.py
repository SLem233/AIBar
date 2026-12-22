"""Стабильная привязка ручных продлений к дополнительным аккаунтам OpenCodex."""

import hashlib

from .base import PoolAccount, ProviderSnapshot, next_renewal


def accounts(rows: list[dict]) -> dict[str, PoolAccount]:
    result = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("provider") != "openai":
            continue
        account_id = row.get("id")
        if not isinstance(account_id, str) or not account_id.strip() or account_id == "__main__":
            continue
        if account_id in result:
            continue
        key = hashlib.sha256(account_id.encode("utf-8")).hexdigest()
        alias = row.get("label")
        if not alias or alias == row.get("plan"):
            alias = row.get("email")
        hint = alias.strip() if isinstance(alias, str) else ""
        result[account_id] = PoolAccount(key, f"Аккаунт {len(result) + 2}", hint)
    return result


def add_renewals(snap: ProviderSnapshot, cfg: dict) -> None:
    renewals = cfg.get("codex_pool_renewals")
    if not isinstance(renewals, dict):
        return
    for account in snap.pool_accounts:
        entry = renewals.get(account.key)
        if not isinstance(entry, dict):
            continue
        text = next_renewal(str(entry.get("date", "")), str(entry.get("period", "")))
        if text:
            snap.extra[f"Продление · {account.label}"] = text
