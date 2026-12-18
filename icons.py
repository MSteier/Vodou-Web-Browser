"""Crisp, theme-colored vector icons for the toolbar and address bar.

Every icon is drawn from stroke/path primitives on a 24x24 logical grid, so it
stays sharp at any size and can be recolored to match the active theme (the
chrome text color, or a security state color). Painted into an oversized pixmap
and handed to Qt as a QIcon; Qt scales it down smoothly for the ~18px toolbar.

There are no image files on disk — the whole icon set is generated at runtime,
which keeps the browser self-contained and lets it follow the live theme
switch (see icon_set / MainWindow._refresh_icons).
"""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

# Logical grid every glyph is drawn on. The source pixmap is rendered at
# GRID * SCALE px so downscaling to the toolbar size stays crisp.
GRID = 24
SCALE = 4
_STROKE = 2.0  # default stroke width in grid units


def _pen(color: QColor, width: float = _STROKE) -> QPen:
    pen = QPen(color, width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


# -- individual glyphs (draw on a painter already scaled to the 24-grid) -----

def _back(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c))
    p.drawLine(QPointF(19, 12), QPointF(6, 12))
    path = QPainterPath(QPointF(11, 7))
    path.lineTo(6, 12)
    path.lineTo(11, 17)
    p.drawPath(path)


def _forward(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c))
    p.drawLine(QPointF(5, 12), QPointF(18, 12))
    path = QPainterPath(QPointF(13, 7))
    path.lineTo(18, 12)
    path.lineTo(13, 17)
    p.drawPath(path)


def _reload(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c))
    # Most of a circle, opening at the top-right, with an arrowhead.
    rect = QRectF(5, 5, 14, 14)
    p.drawArc(rect, 60 * 16, 280 * 16)
    # Arrowhead at the open end (top-right of the ring).
    tip = QPointF(12 + 7 * 0.5, 12 - 7 * 0.866)  # 60 deg on the ring
    path = QPainterPath(QPointF(tip.x() - 4.4, tip.y() + 0.3))
    path.lineTo(tip.x(), tip.y())
    path.lineTo(tip.x() + 1.2, tip.y() - 4.2)
    p.drawPath(path)


def _home(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c))
    roof = QPainterPath(QPointF(4, 12))
    roof.lineTo(12, 5)
    roof.lineTo(20, 12)
    p.drawPath(roof)
    # Body walls.
    body = QPainterPath(QPointF(6.5, 11))
    body.lineTo(6.5, 19)
    body.lineTo(17.5, 19)
    body.lineTo(17.5, 11)
    p.drawPath(body)
    # Door.
    p.drawRect(QRectF(10.3, 14, 3.4, 5))


def _plus(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, 2.2))
    p.drawLine(QPointF(12, 6), QPointF(12, 18))
    p.drawLine(QPointF(6, 12), QPointF(18, 12))


def _menu(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, 2.2))
    for y in (8, 12, 16):
        p.drawLine(QPointF(5, y), QPointF(19, y))


def _star_outline(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(_star_path())


def _star_filled(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, 1.8))
    p.setBrush(c)
    p.drawPath(_star_path())


def _star_path() -> QPainterPath:
    import math
    cx, cy, outer, inner = 12.0, 12.5, 8.0, 3.3
    path = QPainterPath()
    for i in range(10):
        r = outer if i % 2 == 0 else inner
        ang = -math.pi / 2 + i * math.pi / 5
        x = cx + r * math.cos(ang)
        y = cy + r * math.sin(ang)
        if i == 0:
            path.moveTo(x, y)
        else:
            path.lineTo(x, y)
    path.closeSubpath()
    return path


def _bookmarks(p: QPainter, c: QColor) -> None:
    # A bookmark ribbon (pennant) with a notched foot.
    p.setPen(_pen(c, 1.8))
    ribbon = QPainterPath(QPointF(7, 5))
    ribbon.lineTo(17, 5)
    ribbon.lineTo(17, 19)
    ribbon.lineTo(12, 15)
    ribbon.lineTo(7, 19)
    ribbon.closeSubpath()
    p.drawPath(ribbon)


def _key(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(5, 5, 8, 8))         # bow
    p.drawLine(QPointF(11.5, 11.5), QPointF(19, 19))  # stem
    p.drawLine(QPointF(16.5, 16.5), QPointF(19, 14))  # tooth
    p.drawLine(QPointF(14.5, 14.5), QPointF(16.5, 12.5))  # tooth


def _save(p: QPainter, c: QColor) -> None:
    # Floppy-disk save glyph: outer body with a clipped corner, a label slot,
    # and the shutter.
    p.setPen(_pen(c, 1.7))
    body = QPainterPath(QPointF(5, 5))
    body.lineTo(16, 5)
    body.lineTo(19, 8)
    body.lineTo(19, 19)
    body.lineTo(5, 19)
    body.closeSubpath()
    p.drawPath(body)
    p.drawRect(QRectF(8, 5, 6, 4))    # shutter
    p.drawRect(QRectF(8, 12, 8, 5))   # label


def _vault(p: QPainter, c: QColor) -> None:
    # A safe: rounded box with a combination dial and a stubby handle.
    p.setPen(_pen(c, 1.7))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(4.5, 5.5, 15, 13), 2, 2)
    p.drawEllipse(QRectF(9, 9, 5, 5))          # dial
    p.drawLine(QPointF(11.5, 14), QPointF(11.5, 16.5))  # dial spoke
    p.drawLine(QPointF(16, 10), QPointF(16, 14))         # handle


def _vault_locked(p: QPainter, c: QColor) -> None:
    _vault_state(p, c, open_=False)


def _vault_unlocked(p: QPainter, c: QColor) -> None:
    _vault_state(p, c, open_=True)


def _vault_state(p: QPainter, c: QColor, open_: bool) -> None:
    # The safe outline with a small padlock on its door: a closed shackle
    # reads as locked, a shackle swung up-left as unlocked. Colour carries the
    # state too (the caller passes a dim vs. accent colour), so the glyph and
    # its tint reinforce each other.
    p.setPen(_pen(c, 1.7))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(4.5, 5.5, 15, 13), 2, 2)   # safe body
    p.drawLine(QPointF(16.5, 10), QPointF(16.5, 14))    # handle
    # Padlock, centred on the door.
    p.setPen(_pen(c, 1.4))
    p.drawRoundedRect(QRectF(8.2, 11.6, 5.6, 4.6), 1, 1)  # padlock body
    if open_:
        p.drawArc(QRectF(6.0, 7.2, 4.4, 4.4), 20 * 16, 200 * 16)
        p.drawLine(QPointF(8.2, 9.4), QPointF(8.2, 11.6))
    else:
        p.drawArc(QRectF(8.8, 7.6, 4.4, 4.4), 0, 180 * 16)
        p.drawLine(QPointF(8.8, 9.8), QPointF(8.8, 11.6))
        p.drawLine(QPointF(13.2, 9.8), QPointF(13.2, 11.6))
    p.setBrush(c)
    p.drawEllipse(QPointF(11.0, 13.9), 0.9, 0.9)          # keyhole


def _lock(p: QPainter, c: QColor) -> None:
    _lock_body(p, c, open_=False)


def _lock_open(p: QPainter, c: QColor) -> None:
    _lock_body(p, c, open_=True)


def _lock_body(p: QPainter, c: QColor, open_: bool) -> None:
    p.setPen(_pen(c, 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(6, 11, 12, 9), 1.8, 1.8)  # body
    # Shackle: a closed lock centers the arc over the body; an open lock
    # swings it up and to the left.
    if open_:
        shackle = QRectF(2.5, 4, 8, 8)
        p.drawArc(shackle, 20 * 16, 200 * 16)
        p.drawLine(QPointF(9.5, 8), QPointF(9.5, 11))
    else:
        shackle = QRectF(8, 4, 8, 8)
        p.drawArc(shackle, 0 * 16, 180 * 16)
        p.drawLine(QPointF(8, 8), QPointF(8, 11))
        p.drawLine(QPointF(16, 8), QPointF(16, 11))
    # Keyhole.
    p.setBrush(c)
    p.drawEllipse(QPointF(12, 15), 1.2, 1.2)


def _globe(p: QPainter, c: QColor) -> None:
    # Fallback "site" mark for a bookmark with no captured favicon.
    p.setPen(_pen(c, 1.5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(4, 4, 16, 16))
    p.drawLine(QPointF(4, 12), QPointF(20, 12))   # equator
    p.drawEllipse(QRectF(9, 4, 6, 16))            # meridian


def _sparkle(p: QPainter, c: QColor) -> None:
    # AI-summary mark: a four-point sparkle with a small companion star.
    p.setPen(_pen(c, 1.5))
    p.setBrush(c)

    def star(cx, cy, r):
        # A four-pointed star: points out to r, waist pulled in to r*0.36.
        pts = [(0, -1), (0.36, -0.36), (1, 0), (0.36, 0.36),
               (0, 1), (-0.36, 0.36), (-1, 0), (-0.36, -0.36)]
        path = QPainterPath()
        for i, (dx, dy) in enumerate(pts):
            x, y = cx + dx * r, cy + dy * r
            path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
        path.closeSubpath()
        p.drawPath(path)

    star(10.5, 10.5, 6.2)   # main sparkle
    star(17.5, 17, 3.0)     # small companion


def _info(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, 1.8))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(5, 5, 14, 14))
    p.setPen(_pen(c, 2.0))
    p.drawPoint(QPointF(12, 8.6))
    p.drawLine(QPointF(12, 11.5), QPointF(12, 16))


def _eye_outline(p: QPainter, c: QColor) -> None:
    # Almond eye: two arcs bulging apart, symmetric about the horizontal axis.
    p.setPen(_pen(c, 1.7))
    p.setBrush(Qt.BrushStyle.NoBrush)
    eye = QPainterPath(QPointF(3.5, 12))
    eye.quadTo(QPointF(12, 5), QPointF(20.5, 12))
    eye.quadTo(QPointF(12, 19), QPointF(3.5, 12))
    p.drawPath(eye)


def _eye(p: QPainter, c: QColor) -> None:
    # Open eye = password is currently visible.
    _eye_outline(p, c)
    p.setBrush(c)
    p.drawEllipse(QPointF(12, 12), 2.5, 2.5)   # pupil


def _eye_off(p: QPainter, c: QColor) -> None:
    # Slashed eye = password is currently hidden (the default state).
    _eye_outline(p, c)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(12, 12), 2.5, 2.5)   # hollow pupil
    p.setPen(_pen(c, 1.8))
    p.drawLine(QPointF(5, 5), QPointF(19, 19))  # slash


_GLYPHS = {
    "back": _back,
    "forward": _forward,
    "reload": _reload,
    "home": _home,
    "plus": _plus,
    "menu": _menu,
    "star": _star_outline,
    "star-filled": _star_filled,
    "bookmarks": _bookmarks,
    "key": _key,
    "save": _save,
    "vault": _vault,
    "vault-locked": _vault_locked,
    "vault-unlocked": _vault_unlocked,
    "lock": _lock,
    "lock-open": _lock_open,
    "globe": _globe,
    "info": _info,
    "sparkle": _sparkle,
    "eye": _eye,
    "eye-off": _eye_off,
}


# Caption-button glyphs (title bar): thin strokes, ~10px at 16px icon size,
# matching Windows' own minimize / maximize / restore / close marks.
_WIN_STROKE = 1.3


def _win_min(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _WIN_STROKE))
    p.drawLine(QPointF(7, 12), QPointF(17, 12))


def _win_max(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _WIN_STROKE))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(7, 7, 10, 10), 2, 2)


def _win_restore(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _WIN_STROKE))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(6.5, 9.5, 8, 8), 1.8, 1.8)       # front window
    back = QPainterPath(QPointF(9.5, 9.5))                      # back window
    back.lineTo(9.5, 8.3)
    back.quadTo(9.5, 6.5, 11.3, 6.5)
    back.lineTo(15.7, 6.5)
    back.quadTo(17.5, 6.5, 17.5, 8.3)
    back.lineTo(17.5, 12.7)
    back.quadTo(17.5, 14.5, 15.7, 14.5)
    back.lineTo(14.5, 14.5)
    p.drawPath(back)


def _win_close(p: QPainter, c: QColor) -> None:
    p.setPen(_pen(c, _WIN_STROKE))
    p.drawLine(QPointF(7, 7), QPointF(17, 17))
    p.drawLine(QPointF(17, 7), QPointF(7, 17))


_GLYPHS.update({
    "win-min": _win_min,
    "win-max": _win_max,
    "win-restore": _win_restore,
    "win-close": _win_close,
})


def make_icon(name: str, color: str, dy: float = 0.0,
              zoom: float = 1.0) -> QIcon:
    """Render the named glyph in the given color (#rrggbb) as a QIcon.
    `dy` shifts the glyph vertically in grid units (negative = up), for
    optical centering where Qt places the icon slightly off (e.g. inside
    the pill-shaped address bar). `zoom` enlarges the glyph about the grid
    center — for spots like the address bar, where Qt fixes the icon box
    size and the only way to a bigger icon is to fill more of the box."""
    draw = _GLYPHS[name]
    c = QColor(color)
    px = GRID * SCALE
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(SCALE, SCALE)
    p.translate(GRID / 2, GRID / 2 + dy)
    p.scale(zoom, zoom)
    p.translate(-GRID / 2, -GRID / 2)
    draw(p, c)
    p.end()
    return QIcon(pm)


def icon_set(color: str) -> dict[str, QIcon]:
    """All chrome-colored glyphs at once (single color), keyed by name."""
    return {name: make_icon(name, color) for name in _GLYPHS}
