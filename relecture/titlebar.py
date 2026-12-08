"""Blend the Material window's title bar into the page: no system title bar, the web page's own
top bar reaches the top edge, and the close/minimize/zoom buttons sit inside it, centered on
its 64-point height. The page makes the bar draggable through pywebview's drag-region selector
(set in desktop.py) and leaves room for the buttons (html.mac-window in style.css).

AppKit lays the buttons out again on every resize and after full screen, so the position is
applied again after each of those."""

from __future__ import annotations

import AppKit
import objc
from Foundation import NSNotificationCenter, NSObject
from PyObjCTools import AppHelper

BAR_HEIGHT = 64  # mdui-top-app-bar
BUTTONS_X = 20  # left edge of the close button
BUTTON_GAP = 20  # from one button's left edge to the next

_observer = None  # kept alive here; NSNotificationCenter doesn't retain it


def _place_buttons(window) -> None:
    buttons = [window.standardWindowButton_(b) for b in
               (AppKit.NSWindowCloseButton, AppKit.NSWindowMiniaturizeButton, AppKit.NSWindowZoomButton)]
    if not buttons[0] or window.styleMask() & AppKit.NSWindowStyleMaskFullScreen:
        return
    container = buttons[0].superview().superview()  # the title bar's container view
    button = buttons[0].frame()
    # Buttons keep a fixed distance from the container's bottom, so the container's height
    # sets how far they are from the window's top.
    above_bottom = button.origin.y + buttons[0].superview().frame().origin.y
    top = (BAR_HEIGHT - button.size.height) / 2
    frame = container.frame()
    frame.size.height = top + button.size.height + above_bottom
    frame.origin.y = window.frame().size.height - frame.size.height
    container.setFrame_(frame)
    for i, b in enumerate(buttons):
        origin = b.frame().origin
        origin.x = BUTTONS_X + i * BUTTON_GAP
        b.setFrameOrigin_(origin)


class _Observer(NSObject):
    def relayout_(self, note):
        _place_buttons(note.object())


def blend(pywebview_window) -> None:
    def apply() -> None:
        global _observer
        window = pywebview_window.native
        window.setStyleMask_(window.styleMask() | AppKit.NSWindowStyleMaskFullSizeContentView)
        window.setTitlebarAppearsTransparent_(True)
        window.setTitleVisibility_(AppKit.NSWindowTitleHidden)
        _observer = _Observer.alloc().init()
        center = NSNotificationCenter.defaultCenter()
        for name in (AppKit.NSWindowDidResizeNotification, AppKit.NSWindowDidExitFullScreenNotification,
                     AppKit.NSWindowDidBecomeKeyNotification):
            center.addObserver_selector_name_object_(_observer, objc.selector(_Observer.relayout_, signature=b"v@:@"),
                                                     name, window)
        _place_buttons(window)

    AppHelper.callAfter(apply)
