from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QMouseEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..packets import format_size
from .theme import (
    BORDER,
    DIM,
    GREEN,
    MUTED,
    RED,
    TEXT,
    TEXT_SOFT,
    make_icon,
    make_pixmap,
    repolish,
    set_prop,
    set_tone,
    ui_font,
)
from .widgets import Banner, BotsPanel, DualProgress, PageHeader, clear_layout


class DropZone(QFrame):
    browseRequested = Signal()
    clearRequested = Signal()
    pathDropped = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(228)
        self._mode = "file"
        self._empty = True
        self._box = QVBoxLayout(self)
        self._box.setContentsMargins(24, 24, 24, 24)
        self._box.setSpacing(8)
        self._box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_empty("file")

    def _reset(self) -> None:
        clear_layout(self._box)

    def _icon_tile(self, icon_name: str, color: str = "#C9D3E2", size: int = 44) -> QLabel:
        tile = QLabel()
        tile.setFixedSize(size, size)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.setPixmap(make_pixmap(icon_name, color, 22))
        tile.setStyleSheet(
            "background-color: #141922; border: 1px solid #232B38; border-radius: 12px;"
        )
        return tile

    def set_empty(self, mode: str) -> None:
        self._mode = mode
        self._empty = True
        self._reset()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        set_prop(self, "selected", False)
        noun = "folder" if mode == "folder" else "file"
        self._box.addWidget(self._icon_tile(noun), 0, Qt.AlignmentFlag.AlignHCenter)
        title = QLabel(f"Drop a {noun} here")
        title.setFont(ui_font(15, 600))
        title.setStyleSheet(f"color: {TEXT};")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._box.addWidget(title)
        hint = QLabel("or choose one from this PC. Everything is encrypted before it leaves your machine.")
        hint.setFont(ui_font(12, 400))
        hint.setStyleSheet(f"color: {MUTED};")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setWordWrap(True)
        self._box.addWidget(hint)
        self._box.addSpacing(6)
        btn = QPushButton(f"Choose {noun}")
        btn.setObjectName("Secondary")
        btn.setIcon(make_icon(noun, TEXT, 17))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(self.browseRequested.emit)
        self._box.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)

    def set_selected(self, path: Path, mode: str) -> None:
        self._mode = mode
        self._empty = False
        self._reset()
        self.setCursor(Qt.CursorShape.ArrowCursor)
        set_prop(self, "selected", True)
        icon_name = "folder" if mode == "folder" else "file"
        self._box.addWidget(self._icon_tile(icon_name, "#E6EDF7", 48), 0, Qt.AlignmentFlag.AlignHCenter)
        title = QLabel(path.name or str(path))
        title.setFont(ui_font(15, 600))
        title.setStyleSheet(f"color: {TEXT};")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setWordWrap(True)
        self._box.addWidget(title)
        where = QLabel(str(path.parent) if mode == "file" else str(path))
        where.setFont(ui_font(11, 400))
        where.setStyleSheet(f"color: {MUTED};")
        where.setAlignment(Qt.AlignmentFlag.AlignCenter)
        where.setWordWrap(True)
        where.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._box.addWidget(where)
        if mode == "file":
            try:
                meta_text = f"{format_size(path.stat().st_size)} · File"
            except OSError:
                meta_text = "File"
        else:
            meta_text = "Folder · packed as ZIP before encryption"
        meta = QLabel(meta_text)
        meta.setFont(ui_font(11, 600))
        meta.setStyleSheet(f"color: {DIM};")
        meta.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._box.addWidget(meta)
        self._box.addSpacing(8)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addStretch(1)
        change = QPushButton("Change…")
        change.setObjectName("Secondary")
        change.setCursor(Qt.CursorShape.PointingHandCursor)
        change.clicked.connect(self.browseRequested.emit)
        remove = QPushButton("Remove")
        remove.setObjectName("Ghost")
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        remove.clicked.connect(self.clearRequested.emit)
        row.addWidget(change)
        row.addWidget(remove)
        row.addStretch(1)
        self._box.addLayout(row)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._empty:
            self.browseRequested.emit()
        super().mousePressEvent(event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    event.acceptProposedAction()
                    set_prop(self, "dragging", True)
                    return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        set_prop(self, "dragging", False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802
        set_prop(self, "dragging", False)
        for url in event.mimeData().urls():
            if url.isLocalFile():
                local = url.toLocalFile()
                if local:
                    event.acceptProposedAction()
                    self.pathDropped.emit(local)
                    return
        event.ignore()


class BackupPage(QWidget):
    startRequested = Signal(str, str)
    resumeRequested = Signal()
    cancelRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.mode = "file"
        self.selected_path: Path | None = None
        self._ready = False
        self._set_up_reason = ""
        self._running = False
        self._resume_info: dict[str, Any] | None = None
        self._tg_enabled = False
        self._dc_enabled = False
        self._platforms: dict[str, dict[str, Any]] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(36, 30, 36, 26)
        root.setSpacing(16)
        self.header = PageHeader("Backup", "Encrypt a file or folder on this PC and mirror it to Telegram and Discord.")
        root.addWidget(self.header)

        self.setup_banner = Banner()
        root.addWidget(self.setup_banner)
        self.result_banner = Banner()
        root.addWidget(self.result_banner)

        columns = QHBoxLayout()
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(16)
        root.addLayout(columns, 1)

        # ---------------- left column: picker
        left_card = QFrame()
        left_card.setObjectName("Card")
        left = QVBoxLayout(left_card)
        left.setContentsMargins(22, 22, 22, 22)
        left.setSpacing(14)
        title = QLabel("What to back up")
        title.setObjectName("CardTitle")
        title.setFont(ui_font(16, 600))
        subtitle = QLabel("Choose one file or one folder. Folders are packed into a ZIP before encryption.")
        subtitle.setObjectName("CardSubtitle")
        subtitle.setWordWrap(True)
        left.addWidget(title)
        left.addWidget(subtitle)

        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.setSpacing(10)
        seg_box = QFrame()
        seg_box.setObjectName("SegmentBox")
        seg_layout = QHBoxLayout(seg_box)
        seg_layout.setContentsMargins(4, 4, 4, 4)
        seg_layout.setSpacing(2)
        self.file_btn = QPushButton("File")
        self.file_btn.setObjectName("Segment")
        self.file_btn.setCheckable(True)
        self.file_btn.setChecked(True)
        self.file_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.folder_btn = QPushButton("Folder")
        self.folder_btn.setObjectName("Segment")
        self.folder_btn.setCheckable(True)
        self.folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        self.mode_group.addButton(self.file_btn)
        self.mode_group.addButton(self.folder_btn)
        seg_layout.addWidget(self.file_btn)
        seg_layout.addWidget(self.folder_btn)
        mode_row.addWidget(seg_box)
        mode_row.addStretch(1)
        tip = QLabel("One item per backup")
        tip.setFont(ui_font(11, 500))
        tip.setStyleSheet(f"color: {DIM};")
        mode_row.addWidget(tip)
        left.addLayout(mode_row)
        self.file_btn.clicked.connect(lambda: self._set_mode("file"))
        self.folder_btn.clicked.connect(lambda: self._set_mode("folder"))

        self.drop_zone = DropZone()
        self.drop_zone.browseRequested.connect(self._browse)
        self.drop_zone.clearRequested.connect(self._clear_selection)
        self.drop_zone.pathDropped.connect(self._handle_drop)
        left.addWidget(self.drop_zone)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(10)
        self.start_btn = QPushButton("Start backup")
        self.start_btn.setObjectName("Primary")
        self.start_btn.setIcon(make_icon("upload", "#07080A", 17))
        self.start_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_btn.setMinimumHeight(40)
        self.start_btn.clicked.connect(self._start)
        self.start_btn.setEnabled(False)
        action_row.addWidget(self.start_btn)
        self.resume_btn = QPushButton("Resume backup")
        self.resume_btn.setObjectName("Secondary")
        self.resume_btn.setIcon(make_icon("refresh", TEXT, 17))
        self.resume_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.resume_btn.setMinimumHeight(40)
        self.resume_btn.clicked.connect(self._resume)
        self.resume_btn.setVisible(False)
        action_row.addWidget(self.resume_btn)
        action_row.addStretch(1)
        seal = QLabel("AES-256-GCM before upload")
        seal.setFont(ui_font(11, 500))
        seal.setStyleSheet(f"color: {DIM};")
        action_row.addWidget(seal)
        left.addLayout(action_row)

        note = QLabel(
            "Telegram stores the index message that keeps track of both mirrors. "
            "Discord stores encrypted packets only. No upload dates are written anywhere."
        )
        note.setObjectName("TinyNote")
        note.setFont(ui_font(11, 400))
        note.setWordWrap(True)
        left.addWidget(note)
        left.addStretch(1)

        # ---------------- right column: progress + bots
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(14)
        self.progress = DualProgress("Mirror progress")
        self.progress.reset("Ready when you are", status="")
        self.progress.cancelRequested.connect(self._cancel_clicked)
        self.progress.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        right_col.addWidget(self.progress)
        self.bots_panel = BotsPanel()
        right_col.addWidget(self.bots_panel)
        right_col.addStretch(1)

        columns.addWidget(left_card, 6)
        columns.addLayout(right_col, 5)

    # ------------------------------------------------------------------ picker helpers
    def _set_mode(self, mode: str) -> None:
        if self._running:
            return
        self.mode = mode
        (self.file_btn if mode == "file" else self.folder_btn).setChecked(True)
        self.selected_path = None
        self.drop_zone.set_empty(mode)
        self._update_start_enabled()

    def _browse(self) -> None:
        if self._running:
            return
        if self.mode == "file":
            path, _ = QFileDialog.getOpenFileName(self, "Choose a file to back up", str(Path.home()), "All files (*.*)")
        else:
            path = QFileDialog.getExistingDirectory(self, "Choose a folder to back up", str(Path.home()))
        if path:
            self._set_selection(Path(path), detect_mode=False)

    def _handle_drop(self, raw_path: str) -> None:
        if self._running:
            return
        path = Path(raw_path)
        if not path.exists():
            self.result_banner.show_message("error", "That item could not be found", raw_path)
            return
        self._set_selection(path, detect_mode=True)

    def _set_selection(self, path: Path, *, detect_mode: bool) -> None:
        if not path.exists():
            self.result_banner.show_message("error", "That item could not be found", str(path))
            return
        if detect_mode or (self.mode == "file") != path.is_file():
            self.mode = "folder" if path.is_dir() else "file"
            (self.file_btn if self.mode == "file" else self.folder_btn).setChecked(True)
        self.selected_path = path
        self.drop_zone.set_selected(path, self.mode)
        self.result_banner.hide_banner()
        self._update_start_enabled()

    def _clear_selection(self) -> None:
        if self._running:
            return
        self.selected_path = None
        self.drop_zone.set_empty(self.mode)
        self._update_start_enabled()

    def _update_start_enabled(self) -> None:
        self.start_btn.setEnabled(bool(self.selected_path and self._ready and not self._running))
        has_resume = bool(self._resume_info)
        self.resume_btn.setVisible(has_resume and not self._running)
        self.resume_btn.setEnabled(has_resume and self._ready and not self._running)
        self.file_btn.setEnabled(not self._running)
        self.folder_btn.setEnabled(not self._running)

    def current_resume_info(self) -> dict[str, Any] | None:
        return self._resume_info

    def set_resume_info(self, info: dict[str, Any] | None) -> None:
        self._resume_info = info if isinstance(info, dict) and info.get("resumable") else None
        if self._resume_info is not None:
            done = self._resume_info.get("done") or {}
            total = int(self._resume_info.get("total") or 0)
            platforms = list(self._resume_info.get("platforms") or [])
            parts = [f"{p.title()} {int(done.get(p) or 0)}/{total}" for p in ("telegram", "discord") if p in platforms]
            tip = "Continue the incomplete backup where it stopped."
            if parts:
                tip += " " + " / ".join(parts)
            errors = self._resume_info.get("errors") or {}
            for platform in ("telegram", "discord"):
                if errors.get(platform):
                    tip += f"\n{platform.title()}: {errors[platform]}"
            if not self._ready:
                tip += "\n" + (self._set_up_reason or "Finish setup in Settings first.")
            self.resume_btn.setToolTip(tip)
        else:
            self.resume_btn.setToolTip("")
        self._update_start_enabled()

    # ------------------------------------------------------------------ state from main window
    def set_key_info(self, key_name: str, fingerprint: str) -> None:
        self._key_name = key_name
        self._fingerprint = fingerprint

    def set_configured(self, tg_enabled: bool, dc_enabled: bool) -> None:
        self._tg_enabled = bool(tg_enabled)
        self._dc_enabled = bool(dc_enabled)
        self.progress.configure(self._tg_enabled, self._dc_enabled)

    def set_platform_roles(self, platforms: dict[str, dict[str, Any]]) -> None:
        self._platforms = platforms
        self.progress.apply_platform_roles(platforms)

    def set_setup_state(self, ready: bool, reason: str = "") -> None:
        self._ready = bool(ready)
        self._set_up_reason = reason
        if ready:
            self.setup_banner.hide_banner()
        else:
            self.setup_banner.show_message("warning", "Setup needed", reason)
        self._update_start_enabled()

    def update_bots(self, bots: list[dict[str, Any]]) -> None:
        self.bots_panel.set_bots(bots)

    # ------------------------------------------------------------------ backup lifecycle
    def _start(self) -> None:
        if self._running or self.selected_path is None or not self._ready:
            return
        self.startRequested.emit(str(self.selected_path), self.mode)

    def _resume(self) -> None:
        if self._running or not self._ready or self._resume_info is None:
            return
        self.resumeRequested.emit()

    def _cancel_clicked(self) -> None:
        if not self._running:
            return
        self.progress.cancel_btn.setEnabled(False)
        self.progress.cancel_btn.setText("Cancelling…")
        self.cancelRequested.emit()

    def begin_backup(self) -> None:
        self._running = True
        self._resume_info = None
        self.result_banner.hide_banner()
        self.progress.configure(self._tg_enabled, self._dc_enabled)
        self.progress.set_title("Backing up")
        self.progress.set_status("In progress", "info")
        self.progress.reset("Waiting to start...")
        self.progress.set_cancel_visible(True, "Cancel")
        self.start_btn.setText("Backing up...")
        self._update_start_enabled()
        self.file_btn.setEnabled(False)
        self.folder_btn.setEnabled(False)

    def begin_resume(self) -> None:
        self._running = True
        self.result_banner.hide_banner()
        self.progress.configure(self._tg_enabled, self._dc_enabled)
        self.progress.set_title("Resuming backup")
        self.progress.set_status("In progress", "info")
        self.progress.reset("Resuming from saved packets...")
        self.progress.set_cancel_visible(True, "Cancel")
        self.start_btn.setText("Backing up...")
        self._update_start_enabled()
        self.file_btn.setEnabled(False)
        self.folder_btn.setEnabled(False)

    def on_progress(self, ev: dict[str, Any]) -> None:
        if not self._running:
            return
        phase = str(ev.get("phase") or "")
        if phase == "index":
            self.progress.set_title("Publishing index")
            self.progress.set_status("Finalizing", "info")
        elif phase == "upload":
            if self._resume_info is None:
                self.progress.set_title("Backing up")
        elif phase == "encrypt":
            self.progress.set_title("Encrypting locally")
        elif phase == "packing":
            self.progress.set_title("Packing folder")
        self.progress.update_event(ev)

    def _finish_running(self) -> None:
        self._running = False
        self.progress.set_cancel_visible(False)
        self.start_btn.setText("Start backup")
        self.file_btn.setEnabled(True)
        self.folder_btn.setEnabled(True)
        self._update_start_enabled()

    def finish_success(self, result: dict[str, Any]) -> None:
        self._resume_info = None
        self._finish_running()
        entities = list(result.get("entities") or [])
        names = [str(e.get("display_name") or e.get("entity_id") or "item") for e in entities]
        if len(names) > 2:
            label = f"{names[0]}, {names[1]} +{len(names) - 2} more"
        else:
            label = ", ".join(names) or "Item"
        packets = int(result.get("packet_count") or 0)
        limit = int(result.get("packet_size_limit") or 0)
        lines = [
            f"{label} · {packets} encrypted packet{'s' if packets != 1 else ''} per channel · up to {format_size(limit)} each."
        ]
        if result.get("resumed"):
            lines.insert(0, "Resumed and finished the incomplete backup.")
        for warning in result.get("warnings") or []:
            lines.append(str(warning))
        self.result_banner.show_message("success", "Backup complete", "\n".join(lines))
        self.progress.set_title("Backup complete")
        self.progress.set_status("Complete", "ok")
        self.progress.finish(f"Mirrored {packets} encrypted packet{'s' if packets != 1 else ''} to each connected channel")
        self.selected_path = None
        self.drop_zone.set_empty(self.mode)
        self._update_start_enabled()

    def finish_failed(
        self,
        message: str,
        cancelled: bool,
        resume_info: dict[str, Any] | None = None,
    ) -> None:
        self._resume_info = resume_info if isinstance(resume_info, dict) and resume_info.get("resumable") else None
        self._finish_running()
        if self._resume_info is not None:
            self._show_resumable_outcome(message, cancelled)
            return
        if cancelled:
            self.result_banner.show_message("warning", "Backup cancelled", message or "No backup was completed.")
            self.progress.set_title("Backup cancelled")
            self.progress.reset("Backup cancelled", status="Cancelled", tone="warn")
        else:
            self.result_banner.show_message("error", "Backup failed", message or "The backup could not be completed.")
            self.progress.set_title("Backup failed")
            self.progress.reset("Backup did not complete", status="Failed", tone="error")

    def _show_resumable_outcome(self, message: str, cancelled: bool) -> None:
        info = self._resume_info or {}
        done = info.get("done") or {}
        total = int(info.get("total") or 0)
        errors = info.get("errors") or {}
        platforms = list(info.get("platforms") or [])
        for platform in ("telegram", "discord"):
            if platform not in platforms:
                continue
            d = int(done.get(platform) or 0)
            err = str(errors.get(platform) or "")
            if cancelled:
                text = f"Paused at {d}/{total} packets. Use Resume backup to continue."
            elif err:
                text = f"Stopped at {d}/{total} packets: {err}"
            elif d >= total:
                text = f"All {total} packets uploaded. Waiting to publish the final index."
            else:
                text = f"{d}/{total} packets uploaded. {total - d} remaining."
            self.progress.rows[platform].set_progress(
                "determinate" if total else "idle",
                d,
                total,
                text,
                False,
                "packets",
            )
        if cancelled:
            self.result_banner.show_message(
                "warning",
                "Backup paused",
                (message or "Resume was cancelled.") + "\nUse Resume backup to continue from where it stopped.",
            )
            self.progress.set_title("Backup paused")
            self.progress.set_status("Paused", "warn")
            return
        self.result_banner.show_message(
            "error",
            "Backup incomplete",
            message or "The backup could not be completed.",
        )
        self.progress.set_title("Backup incomplete")
        self.progress.set_status("Needs attention", "error")
