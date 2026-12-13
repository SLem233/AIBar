"""Read quota and ticket summaries via the installed OpenCodex client."""

import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .base import ProviderSnapshot, RateWindow, ResetTickets, parse_unix, ticket_count

SOURCE = "OpenCodex"
TARGETS = {
    "openai": {"Codex", "Codex Пул"},
    "anthropic": {"Claude"},
    "xai": {"Grok"},
    "zai": {"Z.ai"},
}
_ACCOUNT_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")


def _client_path() -> Path | None:
    names = ("opencodex.exe", "ocx.exe", "opencodex.cmd", "ocx.cmd") if os.name == "nt" else (
        "opencodex", "ocx"
    )
    for entry in os.get_exec_path():
        directory = Path(entry)
        if not directory.is_absolute():
            continue
        for name in names:
            path = directory / name
            if path.is_file() and (path.suffix != ".cmd" or not re.search(r'[%"!&^()|<>\r\n]', str(path))):
                return path
    return None


def _read(client: Path, *args: str) -> dict:
    try:
        result = subprocess.run(
            [str(client), "account", *args, "--json"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            encoding="utf-8-sig",
            errors="replace",
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        data = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}
    return data if isinstance(data, dict) else {}


def quota_windows(quota: dict, *, codex: bool = False) -> list[RateWindow]:
    windows = []

    def add(label: str, percent: object, reset_at: object) -> None:
        if type(percent) in (float, int) and 0 <= percent <= 100:
            reset = parse_unix(reset_at) if type(reset_at) in (int, float) else None
            windows.append(RateWindow(label, float(percent), reset))

    prefix = "short" if codex else "fiveHour"
    seconds = quota.get("shortWindowSeconds")
    hours = int(seconds // 3600) if type(seconds) in (int, float) and 3600 <= seconds < 86400 else 5
    for key, label in ((prefix, f"Сессия ({hours}ч)"), ("weekly", "Неделя"), ("monthly", "Месяц")):
        add(label, quota.get(f"{key}Percent"), quota.get(f"{key}ResetAt"))

    for field in ("customWindows", "displayWindows"):
        custom = quota.get(field)
        if not isinstance(custom, list):
            continue
        for window in custom:
            if not isinstance(window, dict) or window.get("rejected") is True:
                continue
            label = window.get("displayLabel") or window.get("label")
            if isinstance(label, str) and label.strip():
                add(label.strip()[:48], window.get("percent"), window.get("resetAt"))
    return windows


def _plan(row: dict) -> str:
    plan = row.get("plan")
    return plan.replace("_", " ").capitalize()[:32] if isinstance(plan, str) else ""


def _ticket_summary(client: Path, provider: str, row: dict, quota: dict) -> int | None:
    account_id = row.get("id")
    if not isinstance(account_id, str) or not _ACCOUNT_ID.fullmatch(account_id):
        return None
    if provider == "openai":
        cached = ticket_count(quota.get("resetCredits"))
        if cached is not None:
            return cached
        reply = _read(client, "reset-credits", "main" if account_id == "__main__" else account_id)
        return ticket_count(reply.get("available_count"))
    if provider == "xai":
        reply = _read(client, "grok-reset-coupons", account_id)
        return ticket_count(reply.get("remaining")) if reply.get("accountId") == account_id else None
    if provider == "anthropic":
        reply = _read(client, "anthropic-reset-grants", account_id)
        grants = reply.get("grants")
        if reply.get("accountId") == account_id and isinstance(grants, list):
            if reply.get("eligible") is False:
                return 0
            if reply.get("eligible") is True:
                return sum(
                    ticket_count(grant.get("resetsLeft")) or 0
                    for grant in grants if isinstance(grant, dict) and grant.get("usableNow") is True
                )
    return None


def _source_snapshots(client: Path, provider: str, enabled: set[str]) -> dict[str, ProviderSnapshot]:
    rows = _read(client, "list", provider, "--quota").get("accounts")
    if not isinstance(rows, list):
        return {}
    rows = [row for row in rows if isinstance(row, dict) and row.get("provider") == provider]
    if provider != "openai":
        active = next((row for row in rows if row.get("active") is True), None)
        # If several accounts exist, honor the chosen account even when its quota is unavailable.
        rows = [active] if active is not None else rows if len(rows) == 1 else []

    snapshots = {}
    pool_index = 1
    for row in rows:
        account_id = row.get("id")
        name = "Codex" if account_id == "__main__" else "Codex Пул"
        if provider != "openai":
            name, = TARGETS[provider]
        if name not in enabled or row.get("needsReauth") is True:
            continue
        quota = row.get("quota")
        if not isinstance(quota, dict):
            continue
        windows = quota_windows(quota, codex=provider == "openai")
        if not windows:
            continue

        snap = snapshots.setdefault(name, ProviderSnapshot(name, source=SOURCE))
        plan = _plan(row)
        if plan and plan not in snap.plan.split(" + "):
            snap.plan = " + ".join(filter(None, (snap.plan, plan)))
        account = ""
        if name == "Codex Пул":
            pool_index += 1
            account = f"Аккаунт {pool_index}"
        for window in windows:
            if account:
                window.label = f"{window.label} · {account}"
        snap.windows.extend(windows)
        count = _ticket_summary(client, provider, row, quota)
        if count is not None:
            snap.reset_tickets.append(ResetTickets(count, account))
        if account and row.get("active") is True:
            snap.extra["Выбран"] = account
    return snapshots


def fetch(enabled: set[str]) -> dict[str, ProviderSnapshot]:
    targets = [(provider, enabled & names) for provider, names in TARGETS.items() if enabled & names]
    client = _client_path() if targets else None
    if client is None:
        return {}
    snapshots = {}
    with ThreadPoolExecutor(max_workers=len(targets)) as executor:
        for result in executor.map(lambda target: _source_snapshots(client, *target), targets):
            snapshots.update(result)
    return snapshots
