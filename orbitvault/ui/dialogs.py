from __future__ import annotations

import os
import sys
from typing import Any

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..crypto import normalize_key_name, validate_passphrase
from ..packets import format_size
from .theme import (
    AMBER,
    DIM,
    MUTED,
    RED,
    TEXT_SOFT,
    app_icon,
    make_icon,
    make_pixmap,
    ui_font,
)


def enable_dark_title_bar(window: QWidget) -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes

        hwnd = int(window.winId())
        value = ctypes.c_int(1)
        dwmapi = ctypes.windll.dwmapi
        dwmapi.DwmSetWindowAttribute.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_uint,
        ]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
        for attribute in (20, 19):
            result = dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd), attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
            if result == 0:
                break
    except Exception:  # noqa: BLE001
        pass


class ImageView(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pixmap: QPixmap | None = None
        self._message = ""
        self.setMinimumSize(320, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_source(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self._message = ""
        self.update()

    def set_message(self, text: str) -> None:
        self._pixmap = None
        self._message = text
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        panel = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor("#181C24"), 1.0))
        painter.setBrush(QColor("#06070A"))
        painter.drawRoundedRect(panel, 14.0, 14.0)
        if self._pixmap is not None and not self._pixmap.isNull():
            target = self.rect().adjusted(14, 14, -14, -14)
            if target.width() > 4 and target.height() > 4:
                scaled = self._pixmap.scaled(
                    target.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                x = target.left() + (target.width() - scaled.width()) // 2
                y = target.top() + (target.height() - scaled.height()) // 2
                painter.drawPixmap(x, y, scaled)
        elif self._message:
            painter.setPen(QColor(MUTED))
            painter.setFont(ui_font(13, 500))
            painter.drawText(
                self.rect().adjusted(28, 28, -28, -28),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self._message,
            )
        painter.end()


class PreviewDialog(QDialog):
    def __init__(self, path: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._path = path
        name = os.path.basename(path) or "Preview"
        self.setWindowTitle(f"Preview — {name}")
        self.setWindowIcon(app_icon())
        self.setModal(True)
        self.resize(900, 660)
        self.setMinimumSize(560, 420)
        self.setStyleSheet("QDialog { background-color: #0B0D11; }")

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(10)
        title = QLabel(name)
        title.setObjectName("CardTitle")
        title.setFont(ui_font(16, 600))
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setToolTip(path)
        top.addWidget(title, 1)
        self.meta = QLabel("")
        self.meta.setObjectName("TinyNote")
        self.meta.setFont(ui_font(12, 500))
        top.addWidget(self.meta, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(top)

        self.view = ImageView()
        root.addWidget(self.view, 1)

        self.pixmap = QPixmap(path) if os.path.isfile(path) else QPixmap()
        if self.pixmap.isNull():
            self.view.set_message("Preview unavailable\nThis image could not be decoded.")
            self.meta.setText("Unsupported or unreadable image")
        else:
            self.view.set_source(self.pixmap)
            try:
                size_text = format_size(os.path.getsize(path))
            except OSError:
                size_text = ""
            bits = [f"{self.pixmap.width()} × {self.pixmap.height()} px"]
            if size_text:
                bits.append(size_text)
            self.meta.setText("  ·  ".join(bits))

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(10)
        note = QLabel("Rendered from the decrypted temporary session copy.")
        note.setObjectName("TinyNote")
        note.setFont(ui_font(11.5, 400))
        footer.addWidget(note)
        footer.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setObjectName("Secondary")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        enable_dark_title_bar(self)


class ResetKeyDialog(QDialog):
    resetRequested = Signal(str, str, str)

    def __init__(self, current_name: str, current_fingerprint: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._current_name = current_name or ""
        self._busy = False
        self.setWindowTitle("Reset encryption key")
        self.setWindowIcon(app_icon())
        self.setModal(True)
        self.setMinimumWidth(580)
        self.setMaximumWidth(640)
        self.setStyleSheet("QDialog { background-color: #0D0F13; }")

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 22)
        root.setSpacing(13)

        title = QLabel("Reset encryption key")
        title.setObjectName("DialogTitle")
        title.setFont(ui_font(20, 700))
        root.addWidget(title)
        sub = QLabel(
            "Replace the active key with a new one. Existing backups are not deleted from your channels, "
            "but they cannot be loaded with the new key."
        )
        sub.setObjectName("CardSubtitle")
        sub.setFont(ui_font(12.5, 400))
        sub.setWordWrap(True)
        root.addWidget(sub)

        warning = QFrame()
        warning.setObjectName("ResetWarning")
        warning.setStyleSheet(
            "QFrame#ResetWarning { background-color: #1A0F12; border: 1px solid #4A2127; border-radius: 12px; }"
            "QFrame#ResetWarning QLabel { background: transparent; border: none; }"
        )
        wcol = QVBoxLayout(warning)
        wcol.setContentsMargins(16, 13, 16, 14)
        wcol.setSpacing(7)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        warn_icon = QLabel()
        warn_icon.setPixmap(make_pixmap("alert", AMBER, 17))
        head.addWidget(warn_icon, 0, Qt.AlignmentFlag.AlignTop)
        warn_title = QLabel("What happens when you reset")
        warn_title.setFont(ui_font(13, 700))
        warn_title.setStyleSheet(f"color: {AMBER};")
        head.addWidget(warn_title)
        head.addStretch(1)
        wcol.addLayout(head)
        body = QLabel(
            "•  The current key is removed from this computer. Without its passphrase, existing backups cannot be loaded.\n"
            "•  Existing packets stay in Telegram and Discord — nothing is deleted.\n"
            "•  The Telegram pinned index and Discord channel are updated for the new key.\n"
            "•  Future backups use the new key and replace old packets as those items are backed up again."
        )
        body.setFont(ui_font(12.5, 400))
        body.setWordWrap(True)
        body.setStyleSheet(f"color: {TEXT_SOFT}; background: transparent;")
        wcol.addWidget(body)
        root.addWidget(warning)

        current = QLabel(f"Current key: {self._current_name or '—'}  ·  {current_fingerprint or '—'}")
        current.setObjectName("TinyNote")
        current.setFont(ui_font(12, 500))
        root.addWidget(current)

        self.name_edit = self._add_field(root, "New key name", "e.g. My-Vault-2")
        self.pass_edit = self._add_field(root, "New passphrase", "At least 8 characters", password=True)
        self.confirm_edit = self._add_field(root, "Confirm new passphrase", "Repeat the passphrase", password=True)
        hint = QLabel("Key names are case-sensitive. Use a different name from the current key.")
        hint.setObjectName("TinyNote")
        hint.setFont(ui_font(11.5, 400))
        hint.setWordWrap(True)
        root.addWidget(hint)

        self.error_label = QLabel("")
        self.error_label.setFont(ui_font(12.5, 500))
        self.error_label.setStyleSheet(f"color: {RED}; background: transparent;")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        root.addWidget(self.error_label)

        self.confirm_check = QCheckBox(
            "I understand that existing backups cannot be loaded without the current key or its passphrase."
        )
        self.confirm_check.setFont(ui_font(12.5, 500))
        self.confirm_check.toggled.connect(self._update_enabled)
        root.addWidget(self.confirm_check)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 4, 0, 0)
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setObjectName("Secondary")
        self.cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_btn)
        self.reset_btn = QPushButton("Reset key")
        self.reset_btn.setObjectName("Danger")
        self.reset_btn.setIcon(make_icon("alert", "#FCA5A5", 15))
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self._on_reset_clicked)
        buttons.addWidget(self.reset_btn)
        root.addLayout(buttons)

        for edit in (self.name_edit, self.pass_edit, self.confirm_edit):
            edit.returnPressed.connect(self._on_reset_clicked)
        self._update_enabled()

    def _add_field(self, root: QVBoxLayout, label: str, placeholder: str, password: bool = False) -> QLineEdit:
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)
        lbl = QLabel(label)
        lbl.setObjectName("FieldLabel")
        lbl.setFont(ui_font(11.5, 600))
        col.addWidget(lbl)
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        if password:
            edit.setEchoMode(QLineEdit.EchoMode.Password)
        col.addWidget(edit)
        root.addLayout(col)
        return edit

    def _update_enabled(self, *_: Any) -> None:
        self.reset_btn.setEnabled(bool(self.confirm_check.isChecked()) and not self._busy)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(bool(message))
        self.adjustSize()

    def _on_reset_clicked(self) -> None:
        if self._busy:
            return
        if not self.confirm_check.isChecked():
            self._show_error("Tick the confirmation box to enable Reset key.")
            return
        errors: list[str] = []
        raw_name = self.name_edit.text()
        passphrase = self.pass_edit.text()
        confirm = self.confirm_edit.text()
        try:
            normalized_name = normalize_key_name(raw_name)
        except ValueError as exc:
            normalized_name = ""
            errors.append(str(exc))
        if normalized_name and self._current_name and normalized_name == self._current_name:
            errors.append("Choose a new key name that differs from the current key.")
        try:
            validate_passphrase(passphrase)
        except ValueError as exc:
            errors.append(str(exc))
        if passphrase != confirm:
            errors.append("The new passphrase and confirmation do not match.")
        if errors:
            self._show_error("\n".join(dict.fromkeys(errors)))
            return
        self.error_label.hide()
        self.set_busy(True)
        self.resetRequested.emit(normalized_name, passphrase, confirm)

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        for widget in (self.name_edit, self.pass_edit, self.confirm_edit, self.confirm_check, self.cancel_btn):
            widget.setEnabled(not self._busy)
        if self._busy:
            self.error_label.hide()
        self.reset_btn.setText("Resetting…" if self._busy else "Reset key")
        self._update_enabled()

    def show_error(self, message: str) -> None:
        self.set_busy(False)
        self._show_error(message or "The encryption key could not be reset.")

    def finish_success(self) -> None:
        self._busy = False
        self.accept()

    def reject(self) -> None:  # noqa: D401
        if self._busy:
            return
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._busy:
            event.ignore()
            return
        super().closeEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        enable_dark_title_bar(self)
