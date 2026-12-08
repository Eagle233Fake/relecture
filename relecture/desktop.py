"""The Relecture app: the local server plus a native window that shows it."""

from __future__ import annotations

import logging
import socket
import threading
import time

import uvicorn
import webview

from . import config, dock, native, titlebar
from .config import DATA_DIR

PREFERRED_PORT = 8321


def _port() -> int:
    """8321 when free, so links stay the same between launches; any free port otherwise."""
    for port in (PREFERRED_PORT, 0):
        with socket.socket() as s:
            # Same option uvicorn sets, so a port left in TIME_WAIT by the last run counts as free.
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free port")


def _preload() -> None:
    """Load the modules the LLM client pulls in lazily on first use. A packaged app reads
    modules out of its own executable; if `brew upgrade` replaces the app while it runs, a
    first import after that reads the new file at the old offsets and fails with a zlib error.
    Building one client at startup gets them all loaded while the file is still ours."""
    try:
        from openai import OpenAI

        OpenAI(api_key="-", base_url="http://127.0.0.1:9").close()
    except Exception:
        logging.getLogger("relecture").exception("preloading the LLM client failed")


def run() -> None:
    logging.basicConfig(
        filename=DATA_DIR / "relecture.log", level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    from .app import app

    _preload()

    port = _port()
    # Bind to localhost only: the server holds a logged-in school session.
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None))
    threading.Thread(target=server.run, name="relecture-server", daemon=True).start()
    while not server.started:
        time.sleep(0.05)

    webview.settings["ALLOW_DOWNLOADS"] = True  # "下载文字稿" saves a .txt file
    # The page's top bar stands in for the title bar (see titlebar.py): dragging its empty
    # parts moves the window; its buttons and links work as usual.
    webview.settings["DRAG_REGION_SELECTOR"] = "mdui-top-app-bar, mdui-top-app-bar-title"
    webview.settings["DRAG_REGION_DIRECT_TARGET_ONLY"] = True
    glass = config.load()["ui"].get("shell") == "glass" and native.available()
    window = webview.create_window("Relecture", f"http://127.0.0.1:{port}/?mac", width=1280, height=840,
                                   min_size=(820, 560), hidden=glass)
    # Not private: the school login's cookies persist, so the user rarely signs in again.
    dock.enable()

    def started() -> None:
        dock.apply(config.load()["ui"]["icon"])
        titlebar.blend(window)
        native.start(window, port)

    webview.start(started, private_mode=False)
    server.should_exit = True
