"""The Relecture app: the local server plus a native window that shows it."""

from __future__ import annotations

import logging
import socket
import threading
import time

import uvicorn
import webview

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


def run() -> None:
    logging.basicConfig(
        filename=DATA_DIR / "relecture.log", level=logging.INFO,
        format="%(asctime)s %(name)s %(levelname)s %(message)s",
    )
    from .app import app

    port = _port()
    # Bind to localhost only: the server holds a logged-in school session.
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None))
    threading.Thread(target=server.run, name="relecture-server", daemon=True).start()
    while not server.started:
        time.sleep(0.05)

    webview.settings["ALLOW_DOWNLOADS"] = True  # "下载文字稿" saves a .txt file
    webview.create_window("Relecture", f"http://127.0.0.1:{port}/", width=1280, height=840,
                          min_size=(820, 560))
    # Not private: the school login's cookies persist, so the user rarely signs in again.
    webview.start(private_mode=False)
    server.should_exit = True
