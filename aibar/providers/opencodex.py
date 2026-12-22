"""Read quota and ticket summaries via the installed OpenCodex client."""

import hashlib
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .base import ProviderSnapshot, RateWindow, ResetTickets, grant_count, parse_iso8601, parse_unix, ticket_count
from .pool_billing import accounts

SOURCE = "OpenCodex"
TARGETS = {
    "openai": {"Codex", "Codex Пул"},
    "anthropic": {"Claude"},
    "xai": {"Grok"},
    "zai": {"Z.ai"},
}
_ACCOUNT_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
_RECEIPT = re.compile(r"uai1_[0-9a-f]{64}")
_NPM_MODULES = ("@bitkyc08/opencodex", "opencodex")


def _client_command() -> tuple[str, ...] | None:
    directories = [Path(entry) for entry in os.get_exec_path() if Path(entry).is_absolute()]
    if os.name != "nt":
        return next(
            ((str(path),) for directory in directories for name in ("opencodex", "ocx")
             if (path := directory / name).is_file() and os.access(path, os.X_OK)),
            None,
        )

    return _windows_client_command(directories, os.environ)


def _windows_client_command(directories: list[Path], env) -> tuple[str, ...] | None:
    # Explorer and an existing terminal can have different PATH values.
    directories = list(directories)
    if prefix := env.get("NPM_CONFIG_PREFIX"):
        directories.append(Path(prefix))
    if appdata := env.get("APPDATA"):
        directories.append(Path(appdata) / "npm")
    directories = [directory for directory in dict.fromkeys(directories) if directory.is_absolute()]

    node_dirs = list(directories)
    if program_files := env.get("ProgramFiles"):
        node_dirs.append(Path(program_files) / "nodejs")
    node = next((p for folder in node_dirs if (p := folder / "node.exe").is_file()), None)

    for directory in directories:
        for name in ("opencodex.exe", "ocx.exe"):
            path = directory / name
            if path.is_file():
                return (str(path),)
        if node is not None:
            for package in _NPM_MODULES:
                script = directory / "node_modules" / package / "bin" / "ocx.mjs"
                if script.is_file():
                    return str(node), str(script)
        # Older installs may only have a wrapper with a different layout.
        for name in ("opencodex.cmd", "ocx.cmd"):
            path = directory / name
            if path.is_file() and not re.search(r'[%"!&^()|<>\r\n]', str(path)):
                return (str(path),)
    return None


def _read(client: tuple[str, ...], *args: str) -> dict:
    try:
        result = subprocess.run(
            [*client, "account", *args, "--json"],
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


def target_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _can_spend(client) -> bool:
    return bool(client and not client[0].lower().endswith((".cmd", ".bat")))


def _credit_client() -> tuple[str, ...] | None:
    client = _client_command()
    # Do not pass a signed receipt to a Windows shell wrapper.
    return client if _can_spend(client) else None


def prepare_reset(account_id: str) -> tuple[tuple[str, ...], str] | None:
    """Get a short-lived receipt bound to this OpenCodex server and account."""
    if not _ACCOUNT_ID.fullmatch(account_id) or account_id in ("main", "__main__"):
        return None
    client = _credit_client()
    if not client:
        return None
    reply = _read(client, "reset-credits", account_id, "--confirm-account")
    receipt = reply.get("accountReceipt")
    count = ticket_count(reply.get("available_count"))
    if not count or not isinstance(receipt, str) or not _RECEIPT.fullmatch(receipt):
        return None
    return client, receipt


def spend_reset(prepared: tuple[tuple[str, ...], str], account_id: str) -> dict:
    """Spend once. On an uncertain result do not retry implicitly."""
    client, receipt = prepared
    op = str(uuid4())
    reply = _read(
        client, "reset-credits", account_id, "--consume", "--yes",
        "--account-receipt", receipt, "--operation-id", op,
    )
    if reply.get("code") in ("reset", "already_redeemed", "no_credit", "nothing_to_reset"):
        return reply
    return {"code": "unconfirmed", "operationId": op}


def _grok_inventory(client, account_id: str) -> list[tuple[datetime, str]] | None:
    """The CLI's remaining is tokens.length, not a count of usable coupons."""
    reply = _read(client, "grok-reset-coupons", account_id)
    if reply.get("accountId") != account_id:
        return None
    tokens = reply.get("tokens")
    if not isinstance(tokens, list):
        return [] if tokens is None and ticket_count(reply.get("remaining")) == 0 else None
    if "remaining" in reply and ticket_count(reply["remaining"]) != len(tokens):
        return None
    now = datetime.now(timezone.utc)
    live = []
    seen = set()
    for row in tokens:
        if not isinstance(row, dict):
            return None
        coupon = row.get("tokenId")
        if (not isinstance(coupon, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,255}", coupon)
                or coupon in seen):
            return None
        seen.add(coupon)
        try:
            start, end = (datetime.fromisoformat(row[k].replace("Z", "+00:00"))
                          for k in ("validityStart", "validityEnd"))
        except (AttributeError, KeyError, TypeError, ValueError):
            return None
        if not start.tzinfo or not end.tzinfo or start >= end:
            return None
        if start <= now < end:
            live.append((end, coupon))
    return live


def prepare_grok_reset(account_id: str) -> tuple[tuple[str, ...], str] | None:
    """Lock the choice to a fresh, currently valid coupon on this exact account."""
    if not _ACCOUNT_ID.fullmatch(account_id) or account_id in ("main", "__main__"):
        return None
    client = _credit_client()
    live = _grok_inventory(client, account_id) if client else None
    return (client, min(live)[1]) if live else None


def spend_grok_reset(prepared: tuple[tuple[str, ...], str], account_id: str) -> dict:
    client, token = prepared
    op = str(uuid4())
    reply = _read(client, "grok-reset-coupons", account_id, "--consume", "--yes",
                  "--token-id", token, "--operation-id", op)
    if (reply.get("code") == "redeemed" and reply.get("accountId") == account_id
            and reply.get("tokenId") == token and reply.get("operationId") == op):
        return {"code": "reset"}
    if not reply:
        return {"code": "unconfirmed", "operationId": op}
    return {}


def _reset_time(value: object) -> datetime | None:
    """Квоты Claude и Grok используют миллисекунды, Codex обычно отдаёт секунды."""
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return parse_iso8601(value.strip())
    if type(value) not in (int, float) or not 0 < value < 10**15:
        return None
    return parse_unix(value / 1000 if value > 10_000_000_000 else value)


def quota_windows(quota: dict, *, codex: bool = False) -> list[RateWindow]:
    windows = []

    def add(label: str, percent: object, reset_at: object) -> None:
        if type(percent) in (float, int) and 0 <= percent <= 100:
            windows.append(RateWindow(label, float(percent), _reset_time(reset_at)))

    # OpenCodex projects both spellings; newer Codex rows can be 5h-only.
    prefix = "short" if codex and quota.get("shortPercent") is not None else "fiveHour"
    seconds = quota.get("shortWindowSeconds")
    hours = 5
    if prefix == "short" and type(seconds) in (int, float) and 3600 <= seconds < 86400:
        hours = int(seconds // 3600)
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


def _ticket_summary(client, provider: str, row: dict, quota: dict, label: str = "") -> ResetTickets | None:
    account_id = row.get("id")
    if not isinstance(account_id, str) or not _ACCOUNT_ID.fullmatch(account_id):
        return None
    actionable = (_can_spend(client) and account_id not in ("main", "__main__")
                  and not row.get("paused") and not row.get("validationPending"))
    if provider == "openai":
        count = ticket_count(quota.get("resetCredits"))
        if count is None:
            reply = _read(client, "reset-credits", "main" if account_id == "__main__" else account_id)
            count = ticket_count(reply.get("available_count"))
        if count is None:
            return None
        # A slot can be re-authorized between rendering the card and clicking.
        # Modern OpenCodex uses the same opaque key for list and --confirm-account.
        key = row.get("upstreamAccountKey")
        if actionable and isinstance(key, str) and _RECEIPT.fullmatch(key):
            return ResetTickets(count, label, account_id, target_digest(key))
        return ResetTickets(count, label)
    if provider == "xai":
        live = _grok_inventory(client, account_id)
        if live is None:
            return None
        alias = row.get("label") or row.get("email")
        if isinstance(alias, str):
            label = " ".join(alias.split())[:48]
        if live and actionable:
            return ResetTickets(len(live), label, account_id, target_digest(min(live)[1]))
        return ResetTickets(len(live), label)
    if provider == "anthropic":
        reply = _read(client, "anthropic-reset-grants", account_id)
        if reply.get("accountId") == account_id and (count := grant_count(reply, cli=True)) is not None:
            return ResetTickets(count)
    return None


def _cached_grok() -> dict[str, ProviderSnapshot]:
    override = os.environ.get("OPENCODEX_HOME", "").strip()
    home = Path(override).expanduser() if override else Path.home() / ".opencodex"
    try:
        data = json.loads((home / "provider-account-quota-cache.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    rows = data.get("rows") if isinstance(data, dict) and data.get("version") == 1 else None
    if not isinstance(rows, dict):
        return {}

    matches = []
    now = datetime.now(timezone.utc)
    for key, quota in rows.items():
        if not key.startswith("xai\0") or not isinstance(quota, dict):
            continue
        updated = quota.get("updatedAt")
        observed_at = parse_unix(updated / 1000) if type(updated) in (float, int) else None
        if observed_at is None or not 0 <= (now - observed_at).total_seconds() <= 6 * 3600:
            continue
        windows = quota_windows(quota)
        if windows:
            matches.append(ProviderSnapshot(
                "Grok", windows=windows, source="Кэш OpenCodex", fetched_at=observed_at,
            ))
    # Without the current roster, only use an unambiguous single cached account.
    return {"Grok": matches[0]} if len(matches) == 1 else {}


def _source_snapshots(client: tuple[str, ...], provider: str, enabled: set[str]) -> dict[str, ProviderSnapshot]:
    rows = _read(client, "list", provider, "--quota").get("accounts")
    if not isinstance(rows, list):
        return _cached_grok() if provider == "xai" else {}
    rows = [row for row in rows if isinstance(row, dict) and row.get("provider") == provider]
    if provider != "openai":
        active = next((row for row in rows if row.get("active") is True), None)
        # If several accounts exist, honor the chosen account even when its quota is unavailable.
        rows = [active] if active is not None else rows if len(rows) == 1 else []

    snapshots = {}
    pool = accounts(rows) if provider == "openai" else {}
    for row in rows:
        account_id = row.get("id")
        name = "Codex" if account_id == "__main__" else "Codex Пул"
        if provider != "openai":
            name, = TARGETS[provider]
        if name not in enabled or row.get("needsReauth") is True or row.get("quotaUnavailable") is True:
            continue
        quota = row.get("quota")
        if not isinstance(quota, dict):
            continue
        windows = quota_windows(quota, codex=provider == "openai")
        if not windows:
            continue

        if name == "Codex Пул" and (not isinstance(account_id, str) or account_id not in pool):
            continue
        snap = snapshots.setdefault(name, ProviderSnapshot(name, source=SOURCE))
        plan = _plan(row)
        if plan and plan not in snap.plan.split(" + "):
            snap.plan = " + ".join(filter(None, (snap.plan, plan)))
        account = ""
        if name == "Codex Пул":
            if not snap.pool_accounts:
                snap.pool_accounts = list(pool.values())
            account = pool[account_id].label
        for window in windows:
            if account:
                window.label = f"{window.label} · {account}"
        snap.windows.extend(windows)
        ticket = _ticket_summary(client, provider, row, quota, account)
        if ticket is not None:
            snap.reset_tickets.append(ticket)
        if account and row.get("active") is True:
            snap.extra["Выбран"] = account
    return snapshots


def fetch(enabled: set[str]) -> dict[str, ProviderSnapshot]:
    targets = [(provider, enabled & names) for provider, names in TARGETS.items() if enabled & names]
    client = _client_command() if targets else None
    if client is None:
        return _cached_grok() if "Grok" in enabled else {}
    snapshots = {}
    with ThreadPoolExecutor(max_workers=len(targets)) as executor:
        for result in executor.map(lambda target: _source_snapshots(client, *target), targets):
            snapshots.update(result)
    return snapshots
