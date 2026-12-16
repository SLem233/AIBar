"""Codex (ChatGPT) usage provider.

Reads OAuth tokens from ~/.codex/auth.json (maintained by the codex CLI) and
polls GET https://chatgpt.com/backend-api/wham/usage, the same endpoint
CodexBar uses. Tokens are refreshed by codex itself; we never write the file.
"""

import json
import os
from pathlib import Path

import requests

from ..codex_login import login_home
from ..codex_cache import identity

from .base import (
    ProviderSnapshot, RateWindow, ResetTickets, decode_jwt_payload, format_date,
    parse_iso8601, parse_unix, ticket_count,
)

USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"
TICKETS_URL = "https://chatgpt.com/backend-api/wham/rate-limit-reset-credits"

AUTH_PATH = Path.home() / ".codex" / "auth.json"


def _auth_claims(tokens: dict) -> dict:
    claims = decode_jwt_payload(tokens.get("id_token") or "").get("https://api.openai.com/auth")
    return claims if isinstance(claims, dict) else {}


def _account_id(tokens: dict) -> str | None:
    return tokens.get("account_id") or _auth_claims(tokens).get("chatgpt_account_id")


def _window_label(window: dict, fallback: str) -> str:
    seconds = window.get("limit_window_seconds") or 0
    if seconds >= 6 * 86400:
        return "Неделя"
    if seconds >= 3600:
        return f"Сессия ({seconds // 3600}ч)"
    return fallback


def _available_tickets(data: dict, headers: dict) -> int | None:
    summary = data.get("rate_limit_reset_credits")
    count = ticket_count(summary.get("available_count")) if isinstance(summary, dict) else None
    if count is not None:
        return count
    try:
        resp = requests.get(TICKETS_URL, headers=headers, timeout=8, allow_redirects=False)
        if resp.status_code == 200:
            body = resp.json()
            if isinstance(body, dict):
                nested = body.get("rate_limit_reset_credits")
                if isinstance(nested, dict) and "available_count" in nested:
                    return ticket_count(nested["available_count"])
                return ticket_count(body.get("available_count"))
    except (requests.RequestException, ValueError):
        pass
    return None


def _auth_path(cfg: dict, second: bool) -> Path:
    if second:
        home = cfg.get("codex_second_home") or "~/.codex-2"
    else:
        home = cfg.get("codex_home") or os.environ.get("CODEX_HOME", "").strip()
    return Path(home).expanduser() / "auth.json" if home else AUTH_PATH


def address(cfg, second):
    return (cfg.get("codex_second_email" if second else "codex_email") or "").strip().casefold()


def matching_tokens(cfg, second):
    wanted = address(cfg, second)
    for index in (second, not second):
        path = login_home(index) / "auth.json"
        if tokens := _match(path, wanted):
            return tokens
    for index in (second, not second):
        try:
            path = _auth_path(cfg, index)
        except (TypeError, ValueError, RuntimeError):
            continue
        if tokens := _match(path, wanted):
            return tokens
    return {}


def _match(path, wanted):
    try:
        tokens = json.loads(path.read_text(encoding="utf-8-sig"))["tokens"]
        claims = decode_jwt_payload(tokens["id_token"])
        if wanted and claims.get("email", "").strip().casefold() == wanted and tokens.get("access_token"):
            return tokens
    except (KeyError, AttributeError, TypeError, OSError, ValueError):
        pass
    return {}


def fetch(cfg: dict | None = None) -> ProviderSnapshot:
    return _fetch(cfg or {}, False)


def fetch_second(cfg: dict | None = None) -> ProviderSnapshot:
    return _fetch(cfg or {}, True)


def profile_key(cfg: dict, name: str) -> str:
    """Keep cached quota scoped to the selected login, including account switches."""
    if name not in ("Codex", "Codex 2"):
        return ""
    if email := address(cfg, name == "Codex 2"):
        return identity(email)
    try:
        path = _auth_path(cfg, name == "Codex 2")
    except (RuntimeError, TypeError, ValueError):
        return "invalid-profile"
    try:
        return f"{path}:{path.stat().st_mtime_ns}"
    except (OSError, ValueError):
        return str(path)


def _fetch(cfg: dict, second: bool) -> ProviderSnapshot:
    snap = ProviderSnapshot(provider="Codex 2" if second else "Codex")
    if address(cfg, False) or address(cfg, True):
        if not address(cfg, second):
            snap.error = "Укажите email на вкладке «Codex»"
            return snap
        if second and address(cfg, True) == address(cfg, False) and "Codex" in cfg.get("providers", []):
            snap.error = "Укажите разные email"
            snap.duplicate_account = True
            return snap
        tokens = matching_tokens(cfg, second)
        if not tokens:
            snap.error = "Нет входа для этого email"
            return snap
        return _usage(snap, tokens)
    try:
        auth_path = _auth_path(cfg, second)
        auth = json.loads(auth_path.read_text(encoding="utf-8-sig"))
    except (FileNotFoundError, RuntimeError, TypeError):
        snap.error = "Нет auth.json — проверьте профиль на вкладке «Codex»"
        return snap
    except json.JSONDecodeError as exc:
        snap.error = f"auth.json повреждён: {exc}"
        return snap

    tokens = auth.get("tokens") or {}
    access_token = tokens.get("access_token")
    if not access_token:
        snap.error = "В auth.json нет access_token — выполните вход в codex"
        return snap

    account_id = _account_id(tokens)
    if second and "Codex" in cfg.get("providers", []):
        try:
            primary = json.loads(_auth_path(cfg, False).read_text(encoding="utf-8-sig"))
            other = primary.get("tokens") or {}
            if (account_id and account_id == _account_id(other)) or access_token == other.get("access_token"):
                snap.error = "Оба профиля подключены к одному аккаунту Codex"
                snap.duplicate_account = True
                return snap
        except (OSError, ValueError, AttributeError, RuntimeError, TypeError):
            pass  # An unavailable primary profile must not block the second.
    return _usage(snap, tokens)


def _usage(snap, tokens):
    headers = {
        "Authorization": f"Bearer {tokens['access_token']}",
        "Accept": "application/json",
        "User-Agent": "AIBar",
    }
    account_id = _account_id(tokens)
    if account_id:
        headers["ChatGPT-Account-Id"] = account_id

    try:
        resp = requests.get(USAGE_URL, headers=headers, timeout=30, allow_redirects=False)
    except requests.RequestException:
        snap.error = "Сетевая ошибка при чтении квот Codex"
        return snap

    if resp.status_code != 200:
        snap.http_status = resp.status_code
    if resp.status_code in (401, 403):
        snap.error = f"{resp.status_code} — запустите codex для повторной авторизации"
        return snap
    if resp.status_code != 200:
        snap.error = f"HTTP {resp.status_code}"
        return snap

    data = resp.json()
    count = _available_tickets(data, headers)
    if count is not None:
        snap.reset_tickets.append(ResetTickets(count))
    plan = data.get("plan_type") or ""
    snap.plan = plan.replace("_", " ").capitalize()

    rate_limit = data.get("rate_limit") or {}
    for key, fallback in (("primary_window", "Сессия"), ("secondary_window", "Неделя")):
        window = rate_limit.get(key)
        if not isinstance(window, dict) or window.get("used_percent") is None:
            continue
        snap.windows.append(
            RateWindow(
                label=_window_label(window, fallback),
                used_percent=float(window["used_percent"]),
                resets_at=parse_unix(window.get("reset_at")),
            )
        )

    credits = data.get("credits") or {}
    if credits.get("unlimited"):
        snap.extra["Кредиты"] = "безлимит"
    elif credits.get("balance") is not None:
        try:
            snap.extra["Кредиты"] = f"{float(credits['balance']):g}"
        except (TypeError, ValueError):
            snap.extra["Кредиты"] = str(credits["balance"])

    # Subscription period end lives in the id_token JWT, refreshed by codex CLI
    active_until = parse_iso8601(
        _auth_claims(tokens).get("chatgpt_subscription_active_until")
    )
    if active_until:
        snap.extra["Подписка до"] = format_date(active_until)

    if not snap.windows:
        snap.error = "API не вернул ни одного окна лимитов"
    return snap
