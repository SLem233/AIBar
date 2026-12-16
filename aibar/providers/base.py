"""Common data model for provider usage snapshots."""

import base64
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone


@dataclass
class RateWindow:
    """One rate-limit window (e.g. 5h session or weekly quota)."""

    label: str
    used_percent: float
    resets_at: datetime | None = None

    def reset_countdown(self, now: datetime | None = None) -> str:
        if self.resets_at is None:
            return ""
        now = now or datetime.now(timezone.utc)
        delta = self.resets_at - now
        total = int(delta.total_seconds())
        if total <= 0:
            return "сейчас"
        days, rem = divmod(total, 86400)
        hours, rem = divmod(rem, 3600)
        minutes = rem // 60
        if days:
            return f"{days}д {hours}ч"
        if hours:
            return f"{hours}ч {minutes}м"
        return f"{minutes}м"


@dataclass
class ResetTickets:
    """A provider-reported count of manual resets for one account or window."""

    count: int | None  # None: this source could not verify the balance
    label: str = ""
    account_ref: str = field(default="", repr=False)
    # Transient fingerprint of the displayed account (Codex) or coupon (Grok).
    target_digest: str = field(default="", repr=False)


def ticket_count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def grant_count(program: dict, *, cli: bool = False) -> int | None:
    """Count usable Claude grants. A malformed inventory is not an empty one."""
    if program.get("eligible") is False:
        return 0
    grants = program.get("grants")
    if program.get("eligible") is not True or not isinstance(grants, list):
        return None
    total = 0
    for grant in grants:
        if not isinstance(grant, dict):
            return None
        usable = grant.get("usableNow" if cli else "usable_now")
        left = ticket_count(grant.get("resetsLeft" if cli else "resets_left"))
        if type(usable) is not bool or left is None:
            return None
        if not usable or grant.get("paused"):
            continue
        if (grant.get("useRequiresLimit" if cli else "use_requires_limit")
                and program.get("atLimit" if cli else "at_limit") is not True):
            continue
        total += left
    return total


@dataclass(frozen=True)
class PoolAccount:
    key: str
    label: str
    hint: str = field(default="", repr=False)


@dataclass
class ProviderSnapshot:
    """Result of one usage poll for a provider."""

    provider: str
    plan: str = ""
    windows: list[RateWindow] = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    error: str | None = None
    http_status: int | None = None  # status of a failed fetch (403 -> geo check)
    paused: bool = False  # geo-blocked (no VPN): windows hold last good data
    stale: bool = False  # fetch failed: windows hold last good data, error shown
    fetched_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    reset_tickets: list[ResetTickets] = field(default_factory=list)
    source: str = ""
    profile_key: str = field(default="", repr=False)
    duplicate_account: bool = False
    pool_accounts: list[PoolAccount] = field(default_factory=list, repr=False)

    @property
    def display_name(self) -> str:
        if self.provider == "Codex 2":
            return "Codex_2"
        if self.provider == "Codex" and self.profile_key.startswith("email-"):
            return "Codex_1"
        return self.provider

    @property
    def dimmed(self) -> bool:
        return self.profile_key.startswith("email-") and bool(self.error or self.paused)

    @property
    def session_percent(self) -> float | None:
        return self.windows[0].used_percent if self.windows else None

    @property
    def weekly_percent(self) -> float | None:
        return self.windows[1].used_percent if len(self.windows) > 1 else None


def parse_iso8601(value: str | None) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def parse_unix(value: int | float | None) -> datetime | None:
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def format_date(dt: datetime | None) -> str:
    return dt.astimezone().strftime("%d.%m.%Y") if dt else ""


PERIOD_MONTHS = {"month": 1, "quarter": 3, "year": 12}

_MONTH_DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]


def add_months(dt: datetime, months: int) -> datetime:
    """Shift by whole months, clamping the day (31 Jan + 1 mo -> 28/29 Feb)."""
    total = dt.year * 12 + (dt.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    max_day = 29 if month == 2 and leap else _MONTH_DAYS[month - 1]
    return dt.replace(year=year, month=month, day=min(dt.day, max_day))


def parse_user_date(raw: str) -> datetime | None:
    """Parse a user-entered date (dd.mm.yyyy, yyyy-mm-dd or dd.mm.yy)."""
    if not isinstance(raw, str):
        return None
    raw = raw.strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d.%m.%y"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def next_renewal(raw: str, period: str, today: date | None = None) -> str:
    """Сохраняем день исходной даты после коротких месяцев и показываем оплату сегодня."""
    anchor = parse_user_date(raw)
    if not anchor:
        return ""
    today = today or date.today()
    step = PERIOD_MONTHS.get(str(period), 1)
    distance = (today.year - anchor.year) * 12 + today.month - anchor.month
    months = max(0, distance // step) * step
    candidate = add_months(anchor, months)
    if candidate.date() < today:
        candidate = add_months(anchor, months + step)
    return candidate.strftime("%d.%m.%Y")


def subscription_renewal(cfg: dict | None, prefix: str) -> str:
    """Next renewal date from user settings ('' if unset).

    For providers whose APIs expose no billing anchor: the user enters a paid
    date (<prefix>_renewal_date) and cycle (<prefix>_renewal_period:
    month/quarter/year); past dates roll forward by the cycle automatically.
    """
    return next_renewal(
        str((cfg or {}).get(f"{prefix}_renewal_date") or ""),
        (cfg or {}).get(f"{prefix}_renewal_period") or "month",
    )


def looks_like_api_key(value: str) -> bool:
    """True if the value could be an API key: one line of printable ASCII."""
    return (
        len(value) >= 8
        and all(33 <= ord(c) <= 126 for c in value)
    )


def decode_jwt_payload(token: str) -> dict:
    """Decode a JWT payload without verifying the signature."""
    if not isinstance(token, str):
        return {}
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload))
        return claims if isinstance(claims, dict) else {}
    except (ValueError, json.JSONDecodeError):
        return {}
