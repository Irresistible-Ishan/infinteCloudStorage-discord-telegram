from __future__ import annotations

import math
from typing import Any, Iterable

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)

from ..packets import format_size
from .theme import (
    AMBER,
    BORDER,
    DIM,
    GREEN,
    MUTED,
    RED,
    SURFACE,
    SURFACE_2,
    SURFACE_3,
    TEXT,
    TEXT_SOFT,
    make_icon,
    make_pixmap,
    platform_color,
    repolish,
    role_display,
    set_dot,
    set_prop,
    set_tone,
    ui_font,
)


def styled_label(text: str, *, tone: str | None = None, name: str | None = None, font: QFont | None = None, wrap: bool = False) -> QLabel:
    lbl = QLabel(text)
    if name:
        lbl.setObjectName(name)
    if tone:
        lbl.setProperty("tone", tone)
    if font is not None:
        lbl.setFont(font)
    if wrap:
        lbl.setWordWrap(True)
    return lbl


def section_label(text: str) -> QLabel:
    lbl = QLabel(text.upper())
    lbl.setObjectName("SectionLabel")
    lbl.setFont(ui_font(10, 700, 1.2))
    return lbl


def hline() -> QFrame:
    line = QFrame()
    line.setObjectName("Bar")
    line.setFrameShape(QFrame.Shape.NoFrame)
    return line


def icon_button(icon_name: str, tooltip: str, *, color: str = MUTED, size: int = 18, object_name: str = "IconButton", parent: QWidget | None = None) -> QPushButton:
    btn = QPushButton(parent)
    btn.setObjectName(object_name)
    btn.setIcon(make_icon(icon_name, color, size))
    btn.setIconSize(QSize(size + 2, size + 2))
    btn.setToolTip(tooltip)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return btn


def clear_layout(layout: QLayout, delete: bool = True) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            if delete:
                widget.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout(), delete)
            if delete:
                item.layout().deleteLater()


def format_parts(parts: Iterable[int]) -> str:
    values = sorted(set(int(p) for p in parts))
    if not values:
        return ""
    ranges: list[str] = []
    start = prev = values[0]
    for value in values[1:]:
        if value == prev + 1:
            prev = value
            continue
        ranges.append(f"{start}" if start == prev else (f"{start}, {prev}" if prev == start + 1 else f"{start}–{prev}"))
        start = prev = value
    ranges.append(f"{start}" if start == prev else (f"{start}, {prev}" if prev == start + 1 else f"{start}–{prev}"))
    return ", ".join(ranges)


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(6)
        self.title = QLabel(title)
        self.title.setObjectName("PageTitle")
        self.title.setFont(ui_font(28, 700, -0.4))
        self.subtitle = QLabel(subtitle)
        self.subtitle.setObjectName("PageSubtitle")
        self.subtitle.setFont(ui_font(13, 400))
        self.subtitle.setWordWrap(True)
        text_col.addWidget(self.title)
        text_col.addWidget(self.subtitle)
        row.addLayout(text_col, 1)
        self.actions = QHBoxLayout()
        self.actions.setContentsMargins(0, 0, 0, 0)
        self.actions.setSpacing(10)
        row.addLayout(self.actions)
        self._row = row

    def add_action(self, widget: QWidget) -> None:
        self.actions.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)


class Banner(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Banner")
        self.setProperty("kind", "info")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 11, 10, 11)
        row.setSpacing(11)
        self.icon = QLabel()
        self.icon.setFixedSize(20, 20)
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        self.title = QLabel()
        self.title.setObjectName("BannerTitle")
        self.title.setFont(ui_font(13, 700))
        self.text = QLabel()
        self.text.setObjectName("BannerText")
        self.text.setFont(ui_font(12, 400))
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        col.addWidget(self.title)
        col.addWidget(self.text)
        row.addLayout(col, 1)
        self.close_btn = icon_button("x", "Dismiss", color=DIM, size=14, object_name="Ghost")
        self.close_btn.setFixedSize(28, 28)
        self.close_btn.clicked.connect(self.hide_banner)
        row.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignTop)
        self.hide()
        self._text = ""

    def show_message(self, kind: str, title: str, text: str = "") -> None:
        kind = kind if kind in ("info", "success", "warning", "error") else "info"
        set_prop(self, "kind", kind)
        icon_color = {"info": "#7FB0FF", "success": GREEN, "warning": AMBER, "error": RED}[kind]
        icon_name = {"info": "info", "success": "check", "warning": "alert", "error": "alert"}[kind]
        self.icon.setPixmap(make_pixmap(icon_name, icon_color, 18))
        self.title.setText(title)
        self._text = text or ""
        self.text.setText(self._text)
        self.text.setVisible(bool(self._text))
        self.show()

    def hide_banner(self) -> None:
        self.hide()


class StatCard(QFrame):
    def __init__(self, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StatCard")
        col = QVBoxLayout(self)
        col.setContentsMargins(18, 14, 18, 14)
        col.setSpacing(4)
        self.label = QLabel(label.upper())
        self.label.setObjectName("StatLabel")
        self.label.setFont(ui_font(10, 700, 0.9))
        self.value = QLabel("—")
        self.value.setObjectName("StatValue")
        self.value.setFont(ui_font(24, 700, -0.3))
        self.sub = QLabel("")
        self.sub.setObjectName("StatSub")
        self.sub.setFont(ui_font(12, 400))
        self.sub.setWordWrap(True)
        col.addWidget(self.label)
        col.addWidget(self.value)
        col.addWidget(self.sub)
        col.addStretch(1)

    def set_value(self, value: str, sub: str = "", tone: str = "default") -> None:
        self.value.setText(str(value))
        set_prop(self.value, "tone", tone)
        self.sub.setText(sub)
        self.sub.setVisible(bool(sub))


class PlatformProgressRow(QFrame):
    def __init__(self, platform: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.platform = platform
        self.setObjectName("ProgressRow")
        color = platform_color(platform)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(8)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        dot = QLabel()
        dot.setFixedSize(8, 8)
        set_dot(dot, color)
        name = QLabel("Telegram" if platform == "telegram" else "Discord")
        name.setFont(ui_font(13, 600))
        name.setStyleSheet(f"color: {TEXT};")
        self.role_pill = QLabel("Off")
        self.role_pill.setObjectName("RolePill")
        self.role_pill.setProperty("role", "off")
        self.role_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.addWidget(dot)
        head.addWidget(name)
        head.addWidget(self.role_pill)
        head.addStretch(1)
        self.metric_lbl = QLabel("")
        self.metric_lbl.setFont(ui_font(12, 600))
        self.metric_lbl.setStyleSheet(f"color: {MUTED};")
        head.addWidget(self.metric_lbl)
        outer.addLayout(head)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setFixedHeight(8)
        self.bar.setStyleSheet(
            f"QProgressBar {{ background-color: #171B23; border: none; border-radius: 4px; }}"
            f"QProgressBar::chunk {{ background-color: {color}; border-radius: 4px; }}"
        )
        outer.addWidget(self.bar)
        self.message = QLabel("")
        self.message.setFont(ui_font(12, 400))
        self.message.setStyleSheet(f"color: {MUTED};")
        self.message.setWordWrap(True)
        self.message.hide()
        outer.addWidget(self.message)
        self._role = "off"

    def set_role(self, role: str, tooltip: str = "") -> None:
        self._role = role or "off"
        self.role_pill.setText(role_display(self._role))
        set_prop(self.role_pill, "role", self._role)
        self.setToolTip(tooltip)

    def set_progress(
        self,
        mode: str,
        done: int,
        total: int,
        message: str,
        active: bool,
        unit: str = "",
        percent: int | None = None,
    ) -> None:
        if mode == "determinate" and total > 0:
            total_i = int(total)
            done_i = max(0, min(int(done), total_i))
            pct = int(percent) if percent is not None else done_i * 100 // total_i
            pct = max(0, min(100, pct))
            self.bar.setRange(0, 1000)
            self.bar.setValue(pct * 10)
            if unit == "bytes":
                detail = f"{format_size(done_i)} / {format_size(total_i)}"
            elif unit == "packets":
                detail = f"{done_i} / {total_i} packets"
            elif unit == "steps":
                detail = f"{done_i} / {total_i} steps"
            else:
                detail = f"{done_i} / {total_i}"
            self.metric_lbl.setText(f"{pct}% · {detail}")
        elif mode == "indeterminate" and active:
            self.bar.setRange(0, 0)
            self.metric_lbl.setText("Working")
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(0)
            self.metric_lbl.setText("")
        self.message.setText(message or "")
        self.message.setVisible(bool(message))
        # When idle without a message, show a calm placeholder.
        if not message and mode == "idle":
            self.message.setText("Idle")
            self.message.setVisible(True)

    def finish(self, message: str = "Complete") -> None:
        self.bar.setRange(0, 1000)
        self.bar.setValue(1000)
        self.metric_lbl.setText("100%")
        self.message.setText(message)
        self.message.setVisible(bool(message))

    def reset_idle(self, message: str = "Idle") -> None:
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.metric_lbl.setText("")
        self.message.setText(message)
        self.message.setVisible(bool(message))


class DualProgress(QFrame):
    cancelRequested = Signal()

    def __init__(self, title: str = "Mirror progress", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 20)
        outer.setSpacing(12)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(10)
        self.title = QLabel(title)
        self.title.setObjectName("CardTitle")
        self.title.setFont(ui_font(16, 600))
        head.addWidget(self.title)
        self.status = QLabel("")
        self.status.setObjectName("StatusPill")
        self.status.setProperty("status", "info")
        self.status.hide()
        head.addWidget(self.status)
        head.addStretch(1)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("CardButton")
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.clicked.connect(self.cancelRequested.emit)
        self.cancel_btn.hide()
        head.addWidget(self.cancel_btn)
        outer.addLayout(head)
        self.rows: dict[str, PlatformProgressRow] = {
            "telegram": PlatformProgressRow("telegram"),
            "discord": PlatformProgressRow("discord"),
        }
        self.rows_box = QVBoxLayout()
        self.rows_box.setContentsMargins(0, 0, 0, 0)
        self.rows_box.setSpacing(9)
        for platform in ("telegram", "discord"):
            self.rows_box.addWidget(self.rows[platform])
        outer.addLayout(self.rows_box)
        self.placeholder = QLabel("No storage channel is configured yet. Add one in Settings.")
        self.placeholder.setObjectName("TinyNote")
        self.placeholder.setFont(ui_font(12, 400))
        self.placeholder.setWordWrap(True)
        self.placeholder.hide()
        outer.addWidget(self.placeholder)
        self._configured = {"telegram": True, "discord": True}
        self._roles = {"telegram": "off", "discord": "off"}

    def set_title(self, text: str) -> None:
        self.title.setText(text)

    def set_status(self, text: str, tone: str = "info") -> None:
        self.status.setText(text)
        set_prop(self.status, "status", {"ok": "ok", "success": "ok", "warn": "warn", "warning": "warn", "err": "err", "error": "err"}.get(tone, "info"))
        self.status.setVisible(bool(text))

    def configure(self, telegram_enabled: bool, discord_enabled: bool) -> None:
        self._configured = {"telegram": bool(telegram_enabled), "discord": bool(discord_enabled)}
        for platform, row in self.rows.items():
            row.setVisible(self._configured[platform])
        self.placeholder.setVisible(not any(self._configured.values()))

    def reset(self, message: str = "Idle", *, status: str = "", tone: str = "info") -> None:
        for row in self.rows.values():
            row.reset_idle(message)
        self.set_status(status, tone)

    def apply_platform_roles(self, platforms: dict[str, dict[str, Any]]) -> None:
        for platform, row in self.rows.items():
            info = platforms.get(platform, {})
            role = str(info.get("role") or "off")
            self._roles[platform] = role
            tip = str(info.get("error") or "")
            if not tip and role == "parallel":
                healthy = int(info.get("healthy") or 0)
                total = int(info.get("total") or 0)
                active = int(info.get("active") or 0)
                tip = f"{healthy} of {total} bots healthy · all healthy bots upload in parallel"
                if active:
                    tip += f" · {active} uploading now"
            elif not tip and role == "offline":
                tip = "All bots are offline or cooling down"
            row.set_role(role, tip)

    def update_event(self, ev: dict[str, Any]) -> None:
        platform = str(ev.get("platform") or "")
        row = self.rows.get(platform)
        if row is None or not row.isVisible():
            return
        percent = ev.get("percent")
        row.set_progress(
            str(ev.get("mode") or "idle"),
            int(ev.get("done") or 0),
            int(ev.get("total") or 0),
            str(ev.get("message") or ""),
            bool(ev.get("active")),
            str(ev.get("unit") or ""),
            int(percent) if percent is not None else None,
        )

    def finish(self, message: str = "Complete") -> None:
        for platform, row in self.rows.items():
            if self._configured.get(platform):
                row.finish(message)

    def set_cancel_visible(self, visible: bool, text: str = "Cancel") -> None:
        self.cancel_btn.setText(text)
        self.cancel_btn.setVisible(bool(visible))
        self.cancel_btn.setEnabled(True)


class BotChip(QFrame):
    def __init__(self, item: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("BotChip")
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 7, 11, 7)
        row.setSpacing(8)
        platform = str(item.get("platform") or "telegram")
        dot = QLabel()
        dot.setFixedSize(8, 8)
        set_dot(dot, platform_color(platform))
        row.addWidget(dot)
        name = str(item.get("name") or item.get("bot_id") or "bot")
        name_lbl = QLabel(name)
        name_lbl.setFont(ui_font(12, 600))
        name_lbl.setStyleSheet(f"color: {TEXT_SOFT};")
        row.addWidget(name_lbl)
        role = str(item.get("role") or "parallel")
        meta_bits = [role_display(role)]
        latency = float(item.get("avg_latency") or 0.0)
        if latency > 0:
            meta_bits.append(f"{latency:.2f}s")
        uploads = int(item.get("uploads") or 0)
        if uploads:
            meta_bits.append(f"{uploads} up")
        failures = int(item.get("failures") or 0)
        if failures:
            meta_bits.append(f"{failures} fail")
        meta = QLabel(" · ".join(meta_bits))
        meta.setFont(ui_font(11, 400))
        meta.setStyleSheet(f"color: {DIM};")
        row.addWidget(meta)
        healthy = bool(item.get("healthy"))
        cooldown = float(item.get("cooldown") or 0.0)
        available = bool(item.get("available"))
        if not healthy:
            status, color = "Offline", RED
        elif cooldown > 0:
            secs = int(math.ceil(cooldown))
            status, color = f"Cooling {secs}s", AMBER
        elif available:
            status, color = "Ready", GREEN
        else:
            status, color = "Busy", MUTED
        status_lbl = QLabel(status)
        status_lbl.setFont(ui_font(11, 600))
        status_lbl.setStyleSheet(f"color: {color};")
        row.addWidget(status_lbl)
        error = str(item.get("last_error") or "")
        if error:
            self.setToolTip(error)


class FlowLayout(QLayout):
    def __init__(self, parent: QWidget | None = None, margin: int = 0, spacing: int = 8) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._spacing = int(spacing)
        self._height = 0
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> QLayoutItem | None:  # noqa: N802
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.minimumSize()

    def minimumSize(self) -> QSize:  # noqa: N802
        size = QSize()
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        size += QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return size

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        margins = self.contentsMargins()
        effective = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x, y = effective.x(), effective.y()
        line_height = 0
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            item_size = item.sizeHint()
            next_x = x + item_size.width() + self._spacing
            if next_x - self._spacing > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y = y + line_height + self._spacing
                next_x = x + item_size.width() + self._spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item_size))
            x = next_x
            line_height = max(line_height, item_size.height())
        self._height = y + line_height - rect.y() + margins.bottom()
        return self._height


class BotsPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)
        self.header = section_label("Active bots")
        col.addWidget(self.header)
        self.flow = FlowLayout(None, margin=0, spacing=8)
        col.addLayout(self.flow)
        self.hide()

    def set_bots(self, bots: list[dict[str, Any]]) -> None:
        clear_layout(self.flow)
        for item in bots:
            self.flow.addWidget(BotChip(item))
        self.setVisible(bool(bots))
        self.updateGeometry()
