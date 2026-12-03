"""Keep macOS from throttling Relecture while it downloads or transcribes.

When the app's window is behind other windows, macOS App Nap lowers its priority. For
Whisper that meant 1-3% of a lecture per minute instead of about 12% (measured on an M4
Pro). Declaring user-initiated work turns App Nap off until the work ends; the display and
system may still sleep.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager

_lock = threading.Lock()
_count = 0
_token = None


@contextmanager
def working(reason: str = "Relecture is transcribing lectures"):
    global _count, _token
    with _lock:
        _count += 1
        if _count == 1:
            _token = _begin(reason)
    try:
        yield
    finally:
        with _lock:
            _count -= 1
            if _count == 0 and _token is not None:
                _end(_token)
                _token = None


def _begin(reason: str):
    try:
        from Foundation import NSActivityUserInitiatedAllowingIdleSystemSleep, NSProcessInfo

        return NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
            NSActivityUserInitiatedAllowingIdleSystemSleep, reason)
    except Exception:  # not macOS, or no PyObjC: nothing to hold
        return None


def _end(token) -> None:
    from Foundation import NSProcessInfo

    NSProcessInfo.processInfo().endActivity_(token)
