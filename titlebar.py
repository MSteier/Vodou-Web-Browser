"""Vodou's own title bar on Windows: a faded Mist-gradient strip that replaces
the system caption, while Windows still treats the window as a normal one.

How it works (the same technique Chrome, Edge and VS Code use):

* The window is created frameless (Qt.FramelessWindowHint), then the native
  styles WS_CAPTION / WS_THICKFRAME / WS_MINIMIZEBOX / WS_MAXIMIZEBOX are added
  back. Keeping those styles is what keeps the drop shadow, Windows 11 rounded
  corners, minimize/maximize animations, Aero Snap and Snap Layouts.
* WM_NCCALCSIZE is answered with "no non-client area", so Qt paints the whole
  window, the caption strip included. A maximized window is inset by the
  resize-border thickness, because Windows pushes it that far off-screen.
* WM_NCHITTEST tells Windows what each point is: resize edges, HTCAPTION for
  the empty part of the bar (drag, double-click to maximize, right-click for
  the system menu, drag-to-snap), HTMAXBUTTON over our maximize button (which
  makes Windows 11 show the Snap Layouts flyout), and HTCLIENT elsewhere.
  Because Windows owns clicks on HTMAXBUTTON, the button's hover/press/click
  are driven from the WM_NC* mouse messages instead of Qt's mouse events.

Only active on Windows; elsewhere (Linux, the Docker image) ENABLED is False
and the window keeps its native decorations.
"""

from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes
from typing import Callable

from PyQt6.QtCore import QAbstractNativeEventFilter, QSize, Qt
from PyQt6.QtGui import QCursor, QIcon
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QMainWindow, QSizePolicy, QToolButton, QWidget,
)

# Set VODOU_CUSTOM_TITLEBAR=0 to fall back to the native Windows title bar.
ENABLED = (sys.platform == "win32"
           and os.environ.get("VODOU_CUSTOM_TITLEBAR", "1") != "0")


def _user32():
    """user32 with argument types declared, so 64-bit window handles are
    passed as pointers instead of overflowing a C int."""
    # A private handle on user32: setting argtypes on the shared
    # ctypes.windll.user32 would change them for every other module too.
    u = ctypes.WinDLL("user32", use_last_error=True)
    HWND = wintypes.HWND
    u.GetWindowLongPtrW.argtypes = [HWND, ctypes.c_int]
    u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    u.SetWindowLongPtrW.argtypes = [HWND, ctypes.c_int, ctypes.c_ssize_t]
    u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    u.SetWindowPos.argtypes = [HWND, HWND, ctypes.c_int, ctypes.c_int,
                               ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.IsZoomed.argtypes = [HWND]
    u.GetDpiForWindow.argtypes = [HWND]
    u.GetDpiForWindow.restype = ctypes.c_uint
    u.GetSystemMetricsForDpi.argtypes = [ctypes.c_int, ctypes.c_uint]
    return u


_U32 = _user32() if ENABLED else None

BAR_HEIGHT = 34
BUTTON_WIDTH = 46          # Windows' own caption-button width
RESIZE_BORDER = 6          # grab zone (logical px) inside the window edge

# Window messages / hit-test codes.
WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCMOUSEMOVE = 0x00A0
WM_NCLBUTTONDOWN = 0x00A1
WM_NCLBUTTONUP = 0x00A2
WM_NCLBUTTONDBLCLK = 0x00A3
WM_NCMOUSELEAVE = 0x02A2
HTCLIENT, HTCAPTION, HTMAXBUTTON = 1, 2, 9
HTLEFT, HTRIGHT, HTTOP, HTTOPLEFT, HTTOPRIGHT = 10, 11, 12, 13, 14
HTBOTTOM, HTBOTTOMLEFT, HTBOTTOMRIGHT = 15, 16, 17
_HANDLED = {WM_NCCALCSIZE, WM_NCHITTEST, WM_NCMOUSEMOVE, WM_NCLBUTTONDOWN,
            WM_NCLBUTTONUP, WM_NCLBUTTONDBLCLK, WM_NCMOUSELEAVE}


class _MARGINS(ctypes.Structure):
    _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int),
                ("top", ctypes.c_int), ("bottom", ctypes.c_int)]


class _NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]


class _WindowFilter(QAbstractNativeEventFilter):
    """App-level native filter for one window's messages.

    Used instead of overriding QWidget.nativeEvent: with PyQt6 6.12 that
    override crashed Vodou (access violation) as soon as the native window
    was created, even when it only forwarded to super()."""

    def __init__(self, window: QMainWindow):
        super().__init__()
        self.window = window
        self.hwnd = 0
        self.bar: "TitleBar | None" = None

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        try:
            if not self.hwnd or message is None:
                return False, 0
            msg = wintypes.MSG.from_address(int(message))
            if (msg.hWnd or 0) != self.hwnd:
                return False, 0
            result = _handle_msg(self.window, self.bar, msg)
            return result if result is not None else (False, 0)
        except Exception:
            import traceback
            _log(traceback.format_exc())
            return False, 0


def make_frameless(window: QMainWindow) -> None:
    """Call once from the window's __init__, before it is shown."""
    if not ENABLED:
        return
    window.setWindowFlags(window.windowFlags()
                          | Qt.WindowType.FramelessWindowHint)
    try:
        hwnd = int(window.winId())  # forces the native window into existence
        from PyQt6.QtWidgets import QApplication
        flt = _WindowFilter(window)
        flt.hwnd = hwnd
        QApplication.instance().installNativeEventFilter(flt)
        window._titlebar_filter = flt  # keep it alive with the window
        GWL_STYLE = -16
        WS_THICKFRAME, WS_CAPTION = 0x00040000, 0x00C00000
        WS_MINIMIZEBOX, WS_MAXIMIZEBOX, WS_SYSMENU = 0x00020000, 0x00010000, 0x00080000
        style = _U32.GetWindowLongPtrW(hwnd, GWL_STYLE)
        _U32.SetWindowLongPtrW(hwnd, GWL_STYLE, style | WS_THICKFRAME | WS_CAPTION
                               | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU)
        # A 1px DWM frame keeps the shadow on Windows 10 (Qt paints over it).
        dwm = ctypes.WinDLL("dwmapi")
        dwm.DwmExtendFrameIntoClientArea.argtypes = [
            wintypes.HWND, ctypes.POINTER(_MARGINS)]
        dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(_MARGINS(0, 0, 1, 0)))
        SWP = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED
        _U32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP)
    except Exception as exc:  # never block startup over cosmetics
        _log(f"make_frameless failed: {exc!r}")


def _border_thickness(hwnd: int) -> int:
    """Resize-frame thickness in physical px (how far a maximized window
    hangs off-screen on each side)."""
    try:
        dpi = _U32.GetDpiForWindow(hwnd)
        t = (_U32.GetSystemMetricsForDpi(32, dpi)     # SM_CXSIZEFRAME
             + _U32.GetSystemMetricsForDpi(92, dpi))  # SM_CXPADDEDBORDER
        if t > 0:
            return t
    except (AttributeError, OSError):
        pass
    return 8


class TitleBar(QWidget):
    """The gradient strip: app icon, page title, minimize/maximize/close.
    Its background gradient comes from theme.py (QWidget#titleBar)."""

    def __init__(self, window: QMainWindow, icons: Callable[[], dict],
                 app_icon: QIcon, close_hover_icon: Callable[[], QIcon]):
        super().__init__(window)
        self._window = window
        self._icons = icons
        self._close_hover_icon = close_hover_icon
        flt = getattr(window, "_titlebar_filter", None)
        if flt is not None:
            flt.bar = self   # hit-testing now has a bar to test against
        self.setObjectName("titleBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(BAR_HEIGHT)

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 0, 0)
        row.setSpacing(8)

        self.icon_label = QLabel()
        self.icon_label.setPixmap(app_icon.pixmap(QSize(16, 16)))
        self.title_label = QLabel(window.windowTitle())
        self.title_label.setObjectName("titleBarText")
        # Ignored width so a long page title never forces the window wider.
        self.title_label.setSizePolicy(QSizePolicy.Policy.Ignored,
                                       QSizePolicy.Policy.Preferred)
        window.windowTitleChanged.connect(self.title_label.setText)
        row.addWidget(self.icon_label)
        row.addWidget(self.title_label, 1)

        def button(name: str, tip: str, slot) -> QToolButton:
            b = QToolButton()
            b.setObjectName(name)
            b.setProperty("winButton", True)
            b.setToolTip(tip)
            b.setAutoRaise(True)
            b.setFixedSize(BUTTON_WIDTH, BAR_HEIGHT)
            b.setIconSize(QSize(16, 16))
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(slot)
            row.addWidget(b)
            return b

        self.min_button = button("winMin", "Minimize", window.showMinimized)
        self.max_button = button("winMax", "Maximize", self.toggle_maximized)
        self.close_button = button("winClose", "Close", window.close)
        self.refresh_icons()

    # -- state ------------------------------------------------------------

    def toggle_maximized(self) -> None:
        if self._window.isMaximized():
            self._window.showNormal()
        else:
            self._window.showMaximized()

    def refresh_icons(self) -> None:
        """Repaint glyphs in the current theme (also after max/restore)."""
        icons = self._icons()
        self.min_button.setIcon(icons["win-min"])
        maxed = self._window.isMaximized()
        self.max_button.setIcon(icons["win-restore" if maxed else "win-max"])
        self.max_button.setToolTip("Restore" if maxed else "Maximize")
        close = QIcon(icons["win-close"])
        # White X on the red hover fill (autoRaise buttons draw the Active
        # mode pixmap while hovered).
        close.addPixmap(self._close_hover_icon().pixmap(QSize(64, 64)),
                        QIcon.Mode.Active)
        self.close_button.setIcon(close)

    def window_state_changed(self) -> None:
        self.setVisible(not self._window.isFullScreen())
        self.refresh_icons()

    def _set_max_state(self, hover: bool, pressed: bool = False) -> None:
        b = self.max_button
        if b.property("ncHover") == hover and b.property("ncPressed") == pressed:
            return
        b.setProperty("ncHover", hover)
        b.setProperty("ncPressed", pressed)
        b.style().unpolish(b)
        b.style().polish(b)
        b.update()

    # -- native message handling -------------------------------------------

    def _hit_test(self) -> int | None:
        w = self._window
        pos = w.mapFromGlobal(QCursor.pos())
        x, y, width, height = pos.x(), pos.y(), w.width(), w.height()
        if not (w.isMaximized() or w.isFullScreen()):
            b = RESIZE_BORDER
            left, right = x < b, x >= width - b
            top, bottom = y < b, y >= height - b
            if top and left:
                return HTTOPLEFT
            if top and right:
                return HTTOPRIGHT
            if bottom and left:
                return HTBOTTOMLEFT
            if bottom and right:
                return HTBOTTOMRIGHT
            if left:
                return HTLEFT
            if right:
                return HTRIGHT
            if top:
                return HTTOP
            if bottom:
                return HTBOTTOM
        local = self.mapFrom(w, pos)   # w is an ancestor of the bar
        if not self.isVisible() or not self.rect().contains(local):
            return None
        child = self.childAt(local)
        if child is self.max_button:
            return HTMAXBUTTON
        if child in (self.min_button, self.close_button):
            return HTCLIENT
        return HTCAPTION

    def handle_mouse(self, msg) -> tuple[bool, int] | None:
        """Hit-testing and the maximize button's non-client mouse messages."""
        m = msg.message
        if m == WM_NCHITTEST:
            hit = self._hit_test()
            if hit is None:
                return None
            if hit != HTMAXBUTTON:
                self._set_max_state(False)
            return True, hit

        if msg.wParam == HTMAXBUTTON:
            if m == WM_NCMOUSEMOVE:
                self._set_max_state(True, bool(self.max_button.property("ncPressed")))
                return True, 0
            if m in (WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK):
                self._set_max_state(True, True)
                return True, 0
            if m == WM_NCLBUTTONUP:
                was_pressed = bool(self.max_button.property("ncPressed"))
                self._set_max_state(False)
                if was_pressed:
                    self.toggle_maximized()
                return True, 0
        if m in (WM_NCMOUSEMOVE, WM_NCMOUSELEAVE):
            self._set_max_state(False)
        return None


_logged: set[str] = set()


def _log(text: str) -> None:
    """Append an error once to ~/.vodou/titlebar.log (pythonw has no
    console, so this is the only place a problem here would show)."""
    if text in _logged:
        return
    _logged.add(text)
    try:
        from pathlib import Path
        path = Path.home() / ".vodou" / "titlebar.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(text + "\n")
    except OSError:
        pass


def _handle_msg(window: QMainWindow, bar: TitleBar | None,
                msg) -> tuple[bool, int] | None:
    """Called from _WindowFilter. Returns (handled, result), or
    None to let Qt process the message normally. The frame calculation works
    even before the bar exists (the native window is created early)."""
    m = msg.message
    if m not in _HANDLED:
        return None
    if m == WM_NCCALCSIZE:
        if msg.wParam:
            rect = ctypes.cast(msg.lParam, ctypes.POINTER(
                _NCCALCSIZE_PARAMS)).contents.rgrc[0]
        else:
            rect = ctypes.cast(msg.lParam, ctypes.POINTER(
                wintypes.RECT)).contents
        # Ask Windows, not Qt: mid-maximize, Qt's state can still be stale.
        if _U32.IsZoomed(msg.hWnd) and not window.isFullScreen():
            t = _border_thickness(int(msg.hWnd))
            rect.left += t
            rect.top += t
            rect.right -= t
            rect.bottom -= t
        return True, 0
    if bar is None:
        return None
    return bar.handle_mouse(msg)
