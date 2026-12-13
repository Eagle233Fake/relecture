"""Which interface the app shows: the Material web page in the pywebview window, or the native
Liquid Glass window (mac/Glass.swift, built into a library this module loads with ctypes).

Both live in this one process, so the Dock shows one app either way. The pywebview window
always exists, only hidden while the native one is up: the school login opens its windows
through pywebview and clears cookies through the first one."""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from pathlib import Path

from . import config

log = logging.getLogger("relecture")

SHELLS = ("web", "glass")
_LIB_NAME = "libRelectureGlass.dylib"
_EventFn = ctypes.CFUNCTYPE(None, ctypes.c_char_p)

_lib = None
_load_failed = False
_on_event_c = None  # kept here so ctypes doesn't free the callback Swift holds
_web = None  # the pywebview window
_port = 0


def _lib_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "relecture" / "native" / _LIB_NAME
    return Path(__file__).parent / "native" / _LIB_NAME


def _load():
    global _lib, _load_failed, _on_event_c
    if _lib or _load_failed:
        return _lib
    try:
        lib = ctypes.CDLL(str(_lib_path()))
        lib.relecture_glass_open.argtypes = [ctypes.c_int32, _EventFn]
        lib.relecture_glass_open.restype = None
        lib.relecture_glass_close.argtypes = []
        lib.relecture_glass_close.restype = None
    except OSError as e:  # not built, or macOS older than 26
        log.info("Liquid Glass interface unavailable: %s", e)
        _load_failed = True
        return None
    _on_event_c = _EventFn(_on_event)
    _lib = lib
    return lib


def available() -> bool:
    return _load() is not None


def offered() -> bool:
    """Whether settings should offer the choice: only in the desktop app, on macOS 26+."""
    return _web is not None and available()


def start(web_window, port: int) -> None:
    """Called once pywebview is running. Shows the interface chosen in settings."""
    global _web, _port
    _web, _port = web_window, port
    apply(config.load()["ui"].get("shell", "web"))


def apply(shell: str) -> None:
    if _web is None:  # not the desktop app (e.g. the server run on its own)
        return
    log.info("interface: %s (Liquid Glass %s)", shell, "available" if available() else "unavailable")
    if shell == "glass" and available():
        _main(lambda: _lib.relecture_glass_open(_port, _on_event_c))
        _web.hide()
    else:
        if _lib:
            _main(_lib.relecture_glass_close)
        _web.show()
        # The page sat hidden while the other interface was in use: the user may have signed
        # in there, or courses may have changed.
        try:
            _web.evaluate_js("loadSession(); loadCourses().then(route)")
        except Exception:
            log.exception("refreshing the page failed")


def _main(fn) -> None:
    from PyObjCTools import AppHelper

    AppHelper.callAfter(fn)


def _on_event(raw: bytes) -> None:
    event = raw.decode()
    # Called on the main thread from Swift. pywebview's window calls wait on the main thread,
    # so do the work elsewhere.
    threading.Thread(target=_handle, args=(event,), daemon=True).start()


def _handle(event: str) -> None:
    import webview

    if event == "closed":
        for w in list(webview.windows):
            w.destroy()
    elif event.startswith("web:"):
        config.save({"ui": {"shell": "web"}})
        apply("web")
        path = event[4:]
        if path:
            _web.evaluate_js(f"location.hash = {('#' + path)!r}")
