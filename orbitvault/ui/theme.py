from __future__ import annotations

import math
from typing import Iterable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontDatabase,
    QIcon,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QApplication, QLabel, QWidget

BG = "#050608"
SIDEBAR = "#08090C"
SURFACE = "#0D0F13"
SURFACE_2 = "#11141A"
SURFACE_3 = "#171B23"
BORDER = "#1B1F27"
BORDER_STRONG = "#2A303B"
TEXT = "#F2F4F7"
TEXT_SOFT = "#C9D0DA"
MUTED = "#8A93A3"
DIM = "#5F6878"
GREEN = "#34D399"
AMBER = "#FBBF24"
RED = "#F87171"
BLUE = "#7FB0FF"
TG_COLOR = "#2AABEE"
DC_COLOR = "#5865F2"

_UI_FAMILY: str | None = None


def ui_family() -> str:
    global _UI_FAMILY
    if _UI_FAMILY is None:
        try:
            families = set(QFontDatabase.families())
        except Exception:
            families = set()
        for name in ("Segoe UI Variable Display", "Segoe UI Variable Text", "Segoe UI", "Inter"):
            if name in families:
                _UI_FAMILY = name
                break
        else:
            _UI_FAMILY = "Segoe UI"
    return _UI_FAMILY


def ui_font(size: int = 13, weight: int = 500, spacing: float = 0.0, italic: bool = False) -> QFont:
    f = QFont(ui_family())
    f.setPixelSize(int(size))
    f.setWeight(QFont.Weight(int(weight)))
    f.setItalic(bool(italic))
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, float(spacing))
    return f


def repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def set_prop(widget: QWidget, name: str, value: object) -> None:
    if widget.property(name) != value:
        widget.setProperty(name, value)
        repolish(widget)


def set_tone(label: QLabel, tone: str, text: str | None = None) -> None:
    if text is not None:
        label.setText(text)
    set_prop(label, "tone", tone)


def platform_color(platform: str) -> str:
    return TG_COLOR if platform == "telegram" else DC_COLOR


def role_display(role: str) -> str:
    return {
        "parallel": "Parallel",
        "primary": "Parallel",
        "fallback": "Parallel",
        "off": "Off",
        "error": "Error",
        "offline": "Offline",
    }.get(role, role.title() if role else "Off")


class OrbitLogo(QWidget):
    def __init__(self, size: int = 36, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._size = int(size)
        self.setFixedSize(self._size, self._size)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(0, 0, render_logo_pixmap(self._size))


def render_logo_pixmap(size: int) -> QPixmap:
    size = max(8, int(size))
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    scale = size / 64.0
    p.scale(scale, scale)

    tile = QRectF(1.0, 1.0, 62.0, 62.0)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#101319"))
    p.drawRoundedRect(tile, 17.0, 17.0)
    p.setPen(QPen(QColor("#2A313D"), 2.0))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(tile, 17.0, 17.0)

    p.save()
    p.translate(31.0, 32.0)
    p.rotate(-28.0)
    p.setPen(QPen(QColor("#8792A3"), 2.3))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(-24.0, -10.5, 48.0, 21.0))
    p.restore()

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#F7F9FC"))
    p.drawEllipse(QPointF(31.0, 32.0), 10.5, 10.5)

    angle = math.radians(-28.0)
    ox, oy = 25.5 * math.cos(angle), 25.5 * math.sin(angle)
    p.setBrush(QColor("#FFFFFF"))
    p.drawEllipse(QPointF(31.0 + ox, 32.0 + oy), 3.2, 3.2)
    p.end()
    return pm


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(render_logo_pixmap(size))
    return icon


def _draw_icon(p: QPainter, name: str, color: QColor) -> None:
    pen = QPen(color, 1.75)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if name == "backup":
        p.drawLine(QPointF(12, 16), QPointF(12, 4))
        p.drawPolyline(QPolygonF([QPointF(7, 9), QPointF(12, 4), QPointF(17, 9)]))
        path = QPainterPath()
        path.moveTo(4, 15)
        path.lineTo(4, 19)
        path.quadTo(4, 20.5, 5.5, 20.5)
        path.lineTo(18.5, 20.5)
        path.quadTo(20, 20.5, 20, 19)
        path.lineTo(20, 15)
        p.drawPath(path)
    elif name == "upload":
        p.drawLine(QPointF(12, 16), QPointF(12, 4))
        p.drawPolyline(QPolygonF([QPointF(7, 9), QPointF(12, 4), QPointF(17, 9)]))
        p.drawLine(QPointF(5, 20), QPointF(19, 20))
    elif name == "vault":
        for x, y in ((4, 4), (13, 4), (4, 13), (13, 13)):
            p.drawRoundedRect(QRectF(x, y, 7, 7), 2.0, 2.0)
    elif name in ("sync", "refresh"):
        p.drawLine(QPointF(5, 9), QPointF(19, 9))
        p.drawPolyline(QPolygonF([QPointF(15, 5), QPointF(19, 9), QPointF(15, 13)]))
        p.drawLine(QPointF(19, 15), QPointF(5, 15))
        p.drawPolyline(QPolygonF([QPointF(9, 11), QPointF(5, 15), QPointF(9, 19)]))
    elif name == "settings":
        for y, knob_x in ((6, 9), (12, 15), (18, 7)):
            p.drawLine(QPointF(4, y), QPointF(20, y))
            p.setBrush(QColor("#0D0F13"))
            p.drawEllipse(QPointF(knob_x, y), 2.2, 2.2)
            p.setBrush(Qt.BrushStyle.NoBrush)
    elif name == "file":
        path = QPainterPath()
        path.moveTo(7, 3)
        path.lineTo(14, 3)
        path.lineTo(19, 8)
        path.lineTo(19, 19.5)
        path.quadTo(19, 21, 17.5, 21)
        path.lineTo(6.5, 21)
        path.quadTo(5, 21, 5, 19.5)
        path.lineTo(5, 4.5)
        path.quadTo(5, 3, 6.5, 3)
        p.drawPath(path)
        p.drawPolyline(QPolygonF([QPointF(14, 3), QPointF(14, 8), QPointF(19, 8)]))
    elif name == "folder":
        path = QPainterPath()
        path.moveTo(3.5, 7.0)
        path.quadTo(3.5, 5.0, 5.5, 5.0)
        path.lineTo(9.2, 5.0)
        path.lineTo(11.2, 7.4)
        path.lineTo(18.5, 7.4)
        path.quadTo(20.5, 7.4, 20.5, 9.4)
        path.lineTo(20.5, 18.0)
        path.quadTo(20.5, 20.0, 18.5, 20.0)
        path.lineTo(5.5, 20.0)
        path.quadTo(3.5, 20.0, 3.5, 18.0)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "check":
        p.drawPolyline(
            QPolygonF([QPointF(4.5, 12.5), QPointF(9.5, 17.5), QPointF(19.5, 6.5)])
        )
    elif name == "alert":
        path = QPainterPath()
        path.moveTo(12, 4.2)
        path.lineTo(21, 19.4)
        path.lineTo(3, 19.4)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(12, 9.4), QPointF(12, 14.2))
        p.setBrush(color)
        p.drawEllipse(QPointF(12, 16.9), 0.95, 0.95)
    elif name == "info":
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawLine(QPointF(12, 11), QPointF(12, 16.5))
        p.setBrush(color)
        p.drawEllipse(QPointF(12, 7.8), 0.95, 0.95)
    elif name == "lock":
        p.drawRoundedRect(QRectF(5, 11, 14, 9.5), 2.4, 2.4)
        path = QPainterPath()
        path.moveTo(8, 11)
        path.lineTo(8, 8)
        path.arcTo(QRectF(8, 4, 8, 8), 180, -180)
        path.lineTo(16, 11)
        p.drawPath(path)
    elif name == "key":
        p.drawEllipse(QPointF(7.5, 16.5), 3.2, 3.2)
        p.drawLine(QPointF(9.9, 14.2), QPointF(19.5, 4.6))
        p.drawLine(QPointF(16.0, 8.0), QPointF(18.4, 10.4))
        p.drawLine(QPointF(13.4, 10.6), QPointF(15.4, 12.6))
    elif name == "plus":
        p.drawLine(QPointF(12, 5), QPointF(12, 19))
        p.drawLine(QPointF(5, 12), QPointF(19, 12))
    elif name == "trash":
        p.drawLine(QPointF(4.5, 7), QPointF(19.5, 7))
        p.drawPolyline(
            QPolygonF([QPointF(9, 7), QPointF(9, 4.5), QPointF(15, 4.5), QPointF(15, 7)])
        )
        p.drawPolyline(
            QPolygonF(
                [
                    QPointF(6.5, 7),
                    QPointF(7.4, 19.5),
                    QPointF(16.6, 19.5),
                    QPointF(17.5, 7),
                ]
            )
        )
        p.drawLine(QPointF(10.2, 11), QPointF(10.6, 16))
        p.drawLine(QPointF(13.8, 11), QPointF(13.4, 16))
    elif name == "open":
        p.drawPolyline(
            QPolygonF([QPointF(14, 4.5), QPointF(19.5, 4.5), QPointF(19.5, 10)])
        )
        p.drawLine(QPointF(19.5, 4.5), QPointF(11.5, 12.5))
        path = QPainterPath()
        path.moveTo(17.5, 14.0)
        path.lineTo(17.5, 18.5)
        path.quadTo(17.5, 20.0, 16.0, 20.0)
        path.lineTo(5.5, 20.0)
        path.quadTo(4.0, 20.0, 4.0, 18.5)
        path.lineTo(4.0, 8.0)
        path.quadTo(4.0, 6.5, 5.5, 6.5)
        path.lineTo(10.0, 6.5)
        p.drawPath(path)
    elif name == "image":
        p.drawRoundedRect(QRectF(3.5, 4.5, 17, 15), 2.5, 2.5)
        p.drawEllipse(QPointF(8.5, 9.3), 1.5, 1.5)
        p.drawPolyline(
            QPolygonF(
                [
                    QPointF(4.5, 17.0),
                    QPointF(9.0, 12.5),
                    QPointF(12.5, 15.5),
                    QPointF(15.2, 12.8),
                    QPointF(19.6, 16.8),
                ]
            )
        )
    elif name == "x":
        p.drawLine(QPointF(6, 6), QPointF(18, 18))
        p.drawLine(QPointF(18, 6), QPointF(6, 18))
    elif name == "shield":
        path = QPainterPath()
        path.moveTo(12, 3.2)
        path.lineTo(19.5, 6.0)
        path.lineTo(19.5, 11.8)
        path.cubicTo(19.5, 16.0, 16.6, 19.4, 12, 20.8)
        path.cubicTo(7.4, 19.4, 4.5, 16.0, 4.5, 11.8)
        path.lineTo(4.5, 6.0)
        path.closeSubpath()
        p.drawPath(path)
        p.drawPolyline(
            QPolygonF([QPointF(8.8, 12.0), QPointF(11.2, 14.4), QPointF(15.4, 9.8)])
        )
    elif name == "clock":
        p.drawEllipse(QPointF(12, 12), 8.5, 8.5)
        p.drawPolyline(QPolygonF([QPointF(12, 7.0), QPointF(12, 12), QPointF(15.5, 14.0)]))
    else:
        p.drawEllipse(QPointF(12, 12), 7.0, 7.0)


def make_icon(name: str, color: str = MUTED, size: int = 20) -> QIcon:
    icon = QIcon()
    for scale in (1, 2):
        pm = QPixmap(size * scale, size * scale)
        pm.fill(Qt.GlobalColor.transparent)
        pm.setDevicePixelRatio(float(scale))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.scale(size / 24.0, size / 24.0)
        _draw_icon(p, name, QColor(color))
        p.end()
        icon.addPixmap(pm)
    return icon


def make_pixmap(name: str, color: str = MUTED, size: int = 20) -> QPixmap:
    scale = 2
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.GlobalColor.transparent)
    pm.setDevicePixelRatio(float(scale))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.scale(size / 24.0, size / 24.0)
    _draw_icon(p, name, QColor(color))
    p.end()
    return pm


def dot_label(color: str = DIM, size: int = 8) -> QLabel:
    lbl = QLabel()
    lbl.setFixedSize(size, size)
    set_dot(lbl, color)
    return lbl


def set_dot(lbl: QLabel, color: str) -> None:
    radius = lbl.width() // 2 if lbl.width() else 4
    lbl.setStyleSheet(f"background-color: {color}; border-radius: {radius}px; border: none;")


def dot_style(color: str, size: int = 8) -> str:
    return f"background-color: {color}; border-radius: {size // 2}px; border: none;"


STYLESHEET = f"""
* {{
    outline: none;
}}
QWidget {{
    color: {TEXT_SOFT};
    font-size: 13px;
}}
QMainWindow, QDialog {{
    background-color: {BG};
}}
QWidget#Page {{
    background-color: {BG};
}}
QWidget#Sidebar {{
    background-color: {SIDEBAR};
    border-right: 1px solid #14171D;
}}
QLabel#BrandTitle {{
    color: {TEXT};
    font-size: 16px;
    font-weight: 700;
}}
QLabel#BrandSub {{
    color: {DIM};
    font-size: 10px;
    font-weight: 600;
}}
QLabel#NavSection {{
    color: #4E5665;
    font-size: 10px;
    font-weight: 700;
}}
QPushButton#NavButton {{
    text-align: left;
    padding: 0px 12px;
    border-radius: 10px;
    color: {MUTED};
    background-color: transparent;
    border: 1px solid transparent;
    font-size: 13px;
    font-weight: 600;
}}
QPushButton#NavButton:hover {{
    background-color: #0E1116;
    color: #D7DCE3;
}}
QPushButton#NavButton:checked {{
    background-color: #14181F;
    color: #FFFFFF;
    border: 1px solid #262C37;
}}
QFrame#SidebarCard {{
    background-color: #0C0E12;
    border: 1px solid #171B22;
    border-radius: 12px;
}}
QLabel#SidebarMeta {{
    color: {DIM};
    font-size: 11px;
}}
QLabel#PageTitle {{
    color: {TEXT};
    font-size: 28px;
    font-weight: 700;
}}
QLabel#PageSubtitle {{
    color: {MUTED};
    font-size: 13.5px;
    font-weight: 400;
}}
QLabel#SectionLabel {{
    color: {DIM};
    font-size: 10px;
    font-weight: 700;
}}
QLabel#FieldLabel {{
    color: {MUTED};
    font-size: 11.5px;
    font-weight: 600;
}}
QLabel#CardTitle {{
    color: {TEXT};
    font-size: 16px;
    font-weight: 600;
}}
QLabel#CardSubtitle {{
    color: {MUTED};
    font-size: 12.5px;
    font-weight: 400;
}}
QLabel#TinyNote {{
    color: {DIM};
    font-size: 11.5px;
    font-weight: 400;
}}
QFrame#Card {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 16px;
}}
QFrame#StatCard {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 14px;
}}
QLabel#StatLabel {{
    color: {DIM};
    font-size: 10.5px;
    font-weight: 700;
}}
QLabel#StatValue {{
    color: {TEXT};
    font-size: 24px;
    font-weight: 700;
}}
QLabel#StatValue[tone="ok"] {{ color: {GREEN}; }}
QLabel#StatValue[tone="warn"] {{ color: {AMBER}; }}
QLabel#StatValue[tone="err"] {{ color: {RED}; }}
QLabel#StatSub {{
    color: {MUTED};
    font-size: 12px;
    font-weight: 400;
}}
QFrame#Bar {{
    background-color: #1A1E26;
    border: none;
    border-radius: 2px;
    max-height: 2px;
    min-height: 2px;
}}
QLabel[tone="muted"] {{ color: {MUTED}; }}
QLabel[tone="dim"] {{ color: {DIM}; }}
QLabel[tone="ok"] {{ color: {GREEN}; }}
QLabel[tone="warn"] {{ color: {AMBER}; }}
QLabel[tone="err"] {{ color: {RED}; }}
QLabel[tone="accent"] {{ color: {BLUE}; }}
QLabel[tone="default"] {{ color: {TEXT}; }}
QPushButton {{
    background-color: #12151B;
    border: 1px solid #262C37;
    border-radius: 10px;
    padding: 9px 16px;
    color: {TEXT_SOFT};
    font-size: 13px;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: #171B22;
    border-color: #343B49;
    color: #FFFFFF;
}}
QPushButton:pressed {{
    background-color: #0F1217;
}}
QPushButton:disabled {{
    background-color: #0E1116;
    border-color: #191D24;
    color: #4A5260;
}}
QPushButton#Primary {{
    background-color: #F2F4F7;
    color: #07080A;
    border: 1px solid #F2F4F7;
    padding: 10px 20px;
    font-weight: 700;
}}
QPushButton#Primary:hover {{
    background-color: #FFFFFF;
    border-color: #FFFFFF;
    color: #07080A;
}}
QPushButton#Primary:pressed {{
    background-color: #D6DBE2;
    border-color: #D6DBE2;
}}
QPushButton#Primary:disabled {{
    background-color: #1A1E26;
    border-color: #1A1E26;
    color: #596170;
}}
QPushButton#Secondary {{
    background-color: #11141A;
    border: 1px solid #262C37;
    color: #E6EAF0;
}}
QPushButton#Secondary:hover {{
    background-color: #171C24;
    border-color: #3A4250;
    color: #FFFFFF;
}}
QPushButton#Danger {{
    background-color: #2A1215;
    border: 1px solid #5B2228;
    color: #FCA5A5;
}}
QPushButton#Danger:hover {{
    background-color: #3A171B;
    border-color: #7F2D35;
    color: #FECACA;
}}
QPushButton#Danger:disabled {{
    background-color: #170D0F;
    border-color: #2A1417;
    color: #6B3A3E;
}}
QPushButton#Ghost {{
    background-color: transparent;
    border: none;
    color: {MUTED};
    padding: 6px 8px;
}}
QPushButton#Ghost:hover {{
    background-color: #141820;
    color: {TEXT};
}}
QPushButton#LinkButton {{
    background-color: transparent;
    border: none;
    color: #8BB8FF;
    padding: 4px 6px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#LinkButton:hover {{
    color: #BBD5FF;
    background-color: transparent;
}}
QPushButton#Segment {{
    background-color: transparent;
    border: none;
    border-radius: 8px;
    padding: 7px 16px;
    color: {MUTED};
    font-size: 12.5px;
    font-weight: 600;
}}
QPushButton#Segment:hover {{
    color: {TEXT};
    background-color: #12151B;
}}
QPushButton#Segment:checked {{
    background-color: #1D222B;
    color: #FFFFFF;
}}
QFrame#SegmentBox {{
    background-color: #0A0C10;
    border: 1px solid #1C212A;
    border-radius: 11px;
}}
QPushButton#CardButton {{
    background-color: #151922;
    border: 1px solid #262E3B;
    border-radius: 9px;
    padding: 7px 12px;
    color: #E6EAF0;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#CardButton:hover {{
    background-color: #1B202B;
    border-color: #3A4557;
    color: #FFFFFF;
}}
QPushButton#CardButton:disabled {{
    background-color: #0F1217;
    border-color: #1A1F27;
    color: #4A5260;
}}
QPushButton#CardPrimary {{
    background-color: #F2F4F7;
    border: 1px solid #F2F4F7;
    border-radius: 9px;
    padding: 7px 12px;
    color: #07080A;
    font-size: 12px;
    font-weight: 700;
}}
QPushButton#CardPrimary:hover {{
    background-color: #FFFFFF;
    border-color: #FFFFFF;
}}
QPushButton#CardPrimary:disabled {{
    background-color: #1A1E26;
    border-color: #1A1E26;
    color: #596170;
}}
QLineEdit {{
    background-color: #0A0C10;
    border: 1px solid #20252F;
    border-radius: 10px;
    padding: 9px 12px;
    color: {TEXT};
    selection-background-color: #2F4C7D;
    selection-color: #FFFFFF;
    font-size: 13px;
}}
QLineEdit:hover {{
    border-color: #2C3340;
}}
QLineEdit:focus {{
    border: 1px solid #3D4A5E;
    background-color: #0C0F14;
}}
QLineEdit:disabled {{
    color: #5A6372;
    background-color: #080A0D;
}}
QFrame#BotRow {{
    background-color: #0A0C10;
    border: 1px solid #181C24;
    border-radius: 11px;
}}
QToolButton#MiniButton {{
    background-color: #13161D;
    border: 1px solid #242A35;
    border-radius: 8px;
    padding: 7px 10px;
    color: {MUTED};
    font-size: 11.5px;
    font-weight: 600;
}}
QToolButton#MiniButton:hover {{
    color: {TEXT};
    border-color: #343C4B;
    background-color: #181C24;
}}
QToolButton#IconButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 7px;
}}
QToolButton#IconButton:hover {{
    background-color: #1A1215;
    border-color: #3A1D22;
}}
QPushButton#IconButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 7px;
}}
QPushButton#IconButton:hover {{
    background-color: #161A21;
    border-color: #242A35;
}}
QToolButton#AutoButton {{
    background-color: #12151B;
    border: 1px solid #262C37;
    border-radius: 10px;
    padding: 9px 14px;
    color: {TEXT_SOFT};
    font-size: 12.5px;
    font-weight: 600;
}}
QToolButton#AutoButton:hover {{
    background-color: #171B22;
    border-color: #343B49;
    color: #FFFFFF;
}}
QToolButton#AutoButton:disabled {{
    color: #4A5260;
}}
QFrame#Banner {{
    border-radius: 12px;
    border: 1px solid #232833;
    background-color: #0D1015;
}}
QFrame#Banner[kind="success"] {{
    border-color: #1D4B3C;
    background-color: #0B1814;
}}
QFrame#Banner[kind="warning"] {{
    border-color: #4B3A1A;
    background-color: #17130A;
}}
QFrame#Banner[kind="error"] {{
    border-color: #53222A;
    background-color: #190F11;
}}
QFrame#Banner[kind="info"] {{
    border-color: #22324D;
    background-color: #0C121D;
}}
QLabel#BannerTitle {{
    font-size: 13px;
    font-weight: 700;
    color: {TEXT};
}}
QLabel#BannerText {{
    font-size: 12px;
    color: {MUTED};
}}
QFrame#Banner[kind="success"] QLabel#BannerTitle {{ color: {GREEN}; }}
QFrame#Banner[kind="warning"] QLabel#BannerTitle {{ color: {AMBER}; }}
QFrame#Banner[kind="error"] QLabel#BannerTitle {{ color: {RED}; }}
QFrame#Banner[kind="info"] QLabel#BannerTitle {{ color: {BLUE}; }}
QFrame#DropZone {{
    background-color: #0A0C10;
    border: 1px dashed #2B323F;
    border-radius: 14px;
}}
QFrame#DropZone[dragging="true"] {{
    border-color: #5B8CF6;
    background-color: #0C111B;
}}
QFrame#DropZone[selected="true"] {{
    border-style: solid;
    border-color: #262E3B;
    background-color: #0C0F14;
}}
QFrame#ProgressRow {{
    background-color: #0A0C10;
    border: 1px solid #181C24;
    border-radius: 12px;
}}
QLabel#RolePill {{
    background-color: #141821;
    color: {MUTED};
    border-radius: 9px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 700;
}}
QLabel#RolePill[role="parallel"], QLabel#RolePill[role="primary"], QLabel#RolePill[role="fallback"] {{
    background-color: #0F2620;
    color: {GREEN};
}}
QLabel#RolePill[role="offline"], QLabel#RolePill[role="error"] {{
    background-color: #2A1417;
    color: {RED};
}}
QLabel#RolePill[role="off"] {{
    background-color: #12151B;
    color: {DIM};
}}
QLabel#StatusPill {{
    background-color: #141821;
    color: {MUTED};
    border-radius: 9px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 700;
}}
QLabel#StatusPill[status="ok"] {{ background-color: #0F2620; color: {GREEN}; }}
QLabel#StatusPill[status="warn"] {{ background-color: #2A2312; color: {AMBER}; }}
QLabel#StatusPill[status="err"] {{ background-color: #2A1417; color: {RED}; }}
QFrame#BotChip {{
    background-color: #0B0D11;
    border: 1px solid #1A1E26;
    border-radius: 11px;
}}
QFrame#VaultCard {{
    background-color: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 16px;
}}
QFrame#VaultCard:hover {{
    border-color: #2C3442;
    background-color: #0F1218;
}}
QLabel#ExtTile {{
    background-color: #151A23;
    border: 1px solid #232B38;
    border-radius: 10px;
    color: #C9D3E2;
    font-size: 11px;
    font-weight: 700;
}}
QLabel#VaultTitle {{
    color: {TEXT};
    font-size: 14.5px;
    font-weight: 600;
}}
QLabel#VaultMeta {{
    color: {MUTED};
    font-size: 12px;
}}
QFrame#EmptyState {{
    background-color: transparent;
    border: 1px solid #161A21;
    border-radius: 18px;
}}
QFrame#NoteBox {{
    background-color: #0A0C10;
    border: 1px solid #181C24;
    border-radius: 12px;
}}
QFrame#DiffRow {{
    background-color: #0A0C10;
    border: 1px solid #181C24;
    border-radius: 12px;
}}
QLabel#DiffTitle {{
    color: {TEXT};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#DiffText {{
    color: {MUTED};
    font-size: 12px;
}}
QLabel#KeyName {{
    color: {TEXT};
    font-size: 17px;
    font-weight: 700;
}}
QFrame#KeyTile {{
    background-color: #151A23;
    border: 1px solid #232B38;
    border-radius: 11px;
}}
QLabel#DialogTitle {{
    color: {TEXT};
    font-size: 20px;
    font-weight: 700;
}}
QProgressBar {{
    background-color: #171B23;
    border: none;
    border-radius: 4px;
    min-height: 8px;
    max-height: 8px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    border-radius: 4px;
    background-color: #F2F4F7;
}}
QScrollArea {{
    background-color: transparent;
    border: none;
}}
QScrollArea > QWidget {{
    background-color: transparent;
}}
QScrollArea > QWidget > QWidget {{
    background-color: transparent;
}}
QScrollArea > QWidget > QScrollBar {{
    background-color: transparent;
}}
QAbstractScrollArea::corner {{
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px 2px 2px 0px;
}}
QScrollBar::handle:vertical {{
    background-color: #252B35;
    min-height: 32px;
    border-radius: 3px;
}}
QScrollBar::handle:vertical:hover {{
    background-color: #343C49;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
}}
QScrollBar::handle:horizontal {{
    background-color: #252B35;
    min-width: 32px;
    border-radius: 3px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0px;
}}
QMenu {{
    background-color: #12151B;
    border: 1px solid #262C37;
    border-radius: 10px;
    padding: 6px;
}}
QMenu::item {{
    padding: 8px 14px;
    border-radius: 7px;
    color: {TEXT_SOFT};
    font-size: 12.5px;
}}
QMenu::item:selected {{
    background-color: #1C222C;
    color: #FFFFFF;
}}
QToolTip {{
    background-color: #161A21;
    color: {TEXT};
    border: 1px solid #2A313D;
    padding: 5px 8px;
    font-size: 12px;
}}
QCheckBox {{
    color: {TEXT_SOFT};
    spacing: 9px;
    font-size: 12.5px;
}}
QMessageBox {{
    background-color: #0D0F13;
}}
QMessageBox QLabel {{
    color: {TEXT_SOFT};
}}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT_SOFT))
    palette.setColor(QPalette.ColorRole.Base, QColor("#0A0C10"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(SURFACE))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(SURFACE_2))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT_SOFT))
    palette.setColor(QPalette.ColorRole.BrightText, QColor("#FFFFFF"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#2F4C7D"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#161A21"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#576070"))
    palette.setColor(QPalette.ColorRole.Link, QColor(BLUE))
    app.setPalette(palette)
    app.setFont(ui_font(13, 500))
    app.setStyleSheet(STYLESHEET)
