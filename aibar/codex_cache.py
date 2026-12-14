"""Последние квоты закреплённых аккаунтов. Авторизация в кэш не попадает."""

import hashlib
import json
from datetime import datetime, timezone

from . import config
from .providers.base import ProviderSnapshot, RateWindow


def _path(key):
    return config.CONFIG_DIR / f"quota-{key}.json"


def identity(email):
    return "email-" + hashlib.sha256(email.encode()).hexdigest()


def save(snap):
    if not snap.profile_key.startswith("email-") or not snap.windows:
        return
    path = _path(snap.profile_key)
    data = {"time": snap.fetched_at.isoformat(),
            "windows": [[w.label, w.used_percent] for w in snap.windows]}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data), encoding="utf-8")
        temp.replace(path)
    except OSError:
        pass  # Read-only local storage must not interrupt live polling.


def load(name, key):
    if not key.startswith("email-"):
        return None
    try:
        data = json.loads(_path(key).read_text(encoding="utf-8"))
        observed = datetime.fromisoformat(data["time"])
        if observed > datetime.now(timezone.utc):
            return None
        windows = []
        for label, value in data["windows"]:
            if not isinstance(label, str) or type(value) not in (float, int) or not 0 <= value <= 100:
                return None
            windows.append(RateWindow(label, value))
        if windows:
            return ProviderSnapshot(name, windows=windows, fetched_at=observed, profile_key=key)
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        pass
    return None
