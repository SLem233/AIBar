"""Calendar-day subscription urgency, separate from quota resets."""
from datetime import date

from ..providers.base import ProviderSnapshot, parse_user_date

COLORS = {3: "#facc15", 2: "#fb923c", 1: "#f87171", 0: "#f87171"}


def is_renewal_key(key: str) -> bool:
    return key in {"Продление", "Подписка до"} or key.startswith("Продление · ")


def renewal_dates(snap: ProviderSnapshot) -> list[date]:
    return [
        parsed.date()
        for key, value in snap.extra.items()
        if is_renewal_key(key) and (parsed := parse_user_date(str(value)))
    ]


def soonest_renewal(snap: ProviderSnapshot, today: date | None = None) -> date | None:
    today = today or date.today()
    return min((due for due in renewal_dates(snap) if due >= today), default=None)


def renewal_color(due: date | None, today: date | None = None) -> str | None:
    if due is None:
        return None
    return COLORS.get((due - (today or date.today())).days)


def row_renewal_color(key: str, value: str, today: date | None = None) -> str | None:
    parsed = parse_user_date(value) if is_renewal_key(key) else None
    return renewal_color(parsed.date() if parsed else None, today)


def ordered_by_renewal(
    snapshots: list[ProviderSnapshot], today: date | None = None
) -> list[ProviderSnapshot]:
    today = today or date.today()
    # sorted is stable, so ties and unknown dates preserve polling order.
    def key(snap: ProviderSnapshot) -> tuple[bool, date]:
        due = soonest_renewal(snap, today)
        return due is None, due or date.max
    return sorted(snapshots, key=key)
