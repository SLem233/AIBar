"""One poll cycle over the configured providers (pure logic, no Qt).

Wraps the provider registry with the geo-block guard: paused providers are
not fetched (no token leaves the machine), and their tiles keep the last
successfully fetched data, flagged with paused=True.

Обычная ошибка опроса (429 от Anthropic, 5xx, обрыв сети) обрабатывается тем же
приёмом, но флагом stale=True и с сохранением текста ошибки: кольца держат
последние удачные значения, а рядом висит ⚠. Гасить их в прочерк нельзя —
данные в памяти есть, и в мини-режиме провайдер без окон вообще пропадает из
виджета. Дезинформировать бесконечно тоже нельзя, поэтому у переживших данных
есть срок годности.
"""

from dataclasses import replace
from datetime import datetime, timezone

from .geoblock import GATED_PROVIDERS, GeoBlockGuard
from .providers import PROVIDERS, codex, opencodex
from .providers.base import ProviderSnapshot, subscription_renewal
from .providers.pool_billing import add_renewals
from . import codex_cache

# Дольше этого срока старые проценты — уже не «последнее известное», а вымысел.
STALE_MAX_AGE_SECONDS = 6 * 3600
_MANUAL_DATES = {"Claude": "claude", "Cursor": "cursor", "Z.ai": "zai", "Kimi": "kimi",
                 "Grok": "grok", "Copilot": "copilot", "Tavily": "tavily"}


def _with_renewals(snap: ProviderSnapshot, cfg: dict) -> ProviderSnapshot:
    """Billing settings are local. Never freeze them with stale provider data."""
    if prefix := _MANUAL_DATES.get(snap.provider):
        extra = dict(snap.extra)
        extra.pop("Продление", None)
        if due := subscription_renewal(cfg, prefix):
            extra["Продление"] = due
        return replace(snap, extra=extra)
    if snap.provider == "Codex Пул" and snap.pool_accounts:
        snap = replace(snap, extra=dict(snap.extra))
        add_renewals(snap, cfg)
    return snap


def _paused(name: str, last_good: ProviderSnapshot | None) -> ProviderSnapshot:
    if last_good is None:
        return ProviderSnapshot(provider=name, paused=True)
    return replace(last_good, paused=True, error=None, http_status=None, reset_tickets=[])


def _stale(
    snap: ProviderSnapshot,
    last_good: ProviderSnapshot | None,
    now: datetime | None = None,
) -> ProviderSnapshot:
    """Ошибочный снапшот, дополненный последними удачными окнами."""
    if last_good is None or not last_good.windows:
        return snap  # ничего удачного ещё не приходило — рисовать нечего
    now = now or datetime.now(timezone.utc)
    if not 0 <= (now - last_good.fetched_at).total_seconds() <= STALE_MAX_AGE_SECONDS:
        return snap
    return replace(
        snap,
        windows=last_good.windows,
        pool_accounts=last_good.pool_accounts,
        plan=snap.plan or last_good.plan,
        extra=snap.extra or last_good.extra,
        source=last_good.source,
        reset_tickets=[],
        fetched_at=last_good.fetched_at,
        stale=True,
    )


def poll_all(
    cfg: dict,
    guard: GeoBlockGuard,
    last_good: dict[str, ProviderSnapshot],
    registry: dict | None = None,
) -> list[ProviderSnapshot]:
    use_proxy = registry is None
    registry = PROVIDERS if use_proxy else registry
    names = [n for n in cfg.get("providers") or [] if n in registry]
    # The geo-block is shared, so one anonymous check decides for all gated
    # providers this cycle.
    gated = [n for n in names if n in GATED_PROVIDERS]
    blocked = bool(gated) and guard.geo_blocked()
    targets = set(names) - (set(gated) if blocked else set())
    if cfg.get("codex_home") or cfg.get("codex_email") or cfg.get("codex_second_email") or "Codex 2" in names:
        targets.discard("Codex")  # Never substitute OpenCodex's main account for a pinned profile.
    try:
        proxy = opencodex.fetch(targets) if use_proxy else {}
    except Exception:
        proxy = {}  # A failed CLI must not prevent native polling.
    snapshots = []
    for name in names:
        key = codex.profile_key(cfg, name) if use_proxy else ""
        previous = last_good.get(name)
        if previous and previous.profile_key != key:
            last_good.pop(name)
        if name not in last_good and (saved := codex_cache.load(name, key)):
            last_good[name] = saved
        if blocked and name in GATED_PROVIDERS:
            paused = _paused(name, last_good.get(name))
            snapshots.append(_with_renewals(_historical(paused, key), cfg))
            continue
        try:
            # Keep detailed native Codex/Z.ai readings when available.
            snap = proxy.get(name) if name not in ("Codex", "Z.ai") else None
            if snap is None:
                snap = registry[name](cfg)
                if snap.error and name in proxy:
                    snap = proxy[name]
        except Exception:  # do not expose exception details from a credentialed request
            snap = proxy.get(name) or ProviderSnapshot(provider=name, error="Не удалось прочитать квоты")
        if guard.is_geo_block(name, snap.http_status):
            snap = _paused(name, last_good.get(name))
        elif snap.duplicate_account:
            last_good.pop(name, None)
        elif snap.error:
            previous = last_good.get(name)
            if previous and key.startswith("email-"):
                snap = replace(previous, error=snap.error, stale=True, reset_tickets=[])
            else:
                snap = _stale(snap, previous)
        else:
            snap.profile_key = key
            last_good[name] = snap
            codex_cache.save(snap)
        snapshots.append(_with_renewals(_historical(snap, key), cfg))
    return snapshots


def _historical(snap, key):
    if not key.startswith("email-") or not (snap.error or snap.paused):
        return snap
    extra = {}
    if snap.windows:
        extra["Данные на"] = snap.fetched_at.astimezone().strftime("%d.%m.%Y %H:%M")
    return replace(snap, profile_key=key, extra=extra,
                   windows=[replace(w, resets_at=None) for w in snap.windows])
