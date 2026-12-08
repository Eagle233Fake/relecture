"""The app's icon in the Dock, in the style picked in settings.

Only the running app's Dock icon changes. Finder, Launchpad and the Dock while the app is
closed show the icon in the bundle (the macOS style): changing that would mean writing into
the signed app, which breaks its signature and brings back the Keychain prompts.
"""
from __future__ import annotations

from pathlib import Path

STYLES = ("macos", "fluent", "m1", "m2", "m3")
ICONS = Path(__file__).parent / "web" / "icons"
_enabled = False  # set by the desktop app; the dev server has no Dock icon to change


def enable() -> None:
    global _enabled
    _enabled = True


def apply(style: str) -> None:
    if not _enabled:
        return
    from AppKit import NSApplication, NSImage
    from PyObjCTools import AppHelper

    path = ICONS / f"{style if style in STYLES else 'macos'}.png"

    def set_icon() -> None:  # AppKit wants the main thread
        NSApplication.sharedApplication().setApplicationIconImage_(
            NSImage.alloc().initWithContentsOfFile_(str(path)))

    AppHelper.callAfter(set_icon)
