"""Single-process, thread-safe attempt ledger. Expiry is monotonic, per key."""
from __future__ import annotations

import heapq
import threading
import time
from dataclasses import dataclass

_TTL = 90.0
_LOCK = threading.Lock()


@dataclass
class Attempt:
    expires: float
    status: str = "processing"
    active: bool = False


_ATTEMPTS: dict[tuple[str, str], Attempt] = {}
_EXPIRY: list[tuple[float, tuple[str, str]]] = []


def _cleanup_locked(now):
    while _EXPIRY and _EXPIRY[0][0] <= now:
        expires, key = heapq.heappop(_EXPIRY)
        item = _ATTEMPTS.get(key)
        if item and not item.active and item.expires == expires:
            del _ATTEMPTS[key]


def begin_attempt(learner_id, token, ttl=_TTL, *, active=False):
    if not token:
        return True
    key = (learner_id, token)
    with _LOCK:
        now = time.monotonic()
        _cleanup_locked(now)
        if key in _ATTEMPTS:
            return False
        item = Attempt(now + ttl, active=active)
        _ATTEMPTS[key] = item
        if not active:
            heapq.heappush(_EXPIRY, (item.expires, key))
        return True


def finish_attempt(learner_id, token, status="completed"):
    if not token:
        return
    key = (learner_id, token)
    with _LOCK:
        item = _ATTEMPTS.get(key)
        if item:
            if item.active:
                item.active = False
                item.expires = time.monotonic() + _TTL
                heapq.heappush(_EXPIRY, (item.expires, key))
            item.status = status


def attempt_status(learner_id, token):
    if not token:
        return None
    with _LOCK:
        _cleanup_locked(time.monotonic())
        item = _ATTEMPTS.get((learner_id, token))
        return item.status if item else None
