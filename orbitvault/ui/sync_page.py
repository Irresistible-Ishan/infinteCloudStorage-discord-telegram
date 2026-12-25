from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .theme import (
    AMBER,
    DIM,
    GREEN,
    MUTED,
    RED,
    TEXT,
    TG_COLOR,
    DC_COLOR,
    make_icon,
    make_pixmap,
    repolish,
    ui_font,
)
from .widgets import (
    Banner,
    DualProgress,
    PageHeader,
    StatCard,
    clear_layout,
    format_parts,
    section_label,
)

PLATFORM_LABEL = {"telegram": "Telegram", "discord": "Discord"}


class ChannelRow(QFrame):
    def __init__(self, name: str, color: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("NoteBox")
        self._color = color
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(10)
        self.dot = QLabel()
        self.dot.setFixedSize(8, 8)
        self.dot.setStyleSheet(f"background-color: {DIM}; border-radius: 4px; border: none;")
        row.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        name_lbl = QLabel(name)
        name_lbl.setFont(ui_font(13, 600))
        name_lbl.setStyleSheet(f"color: {TEXT};")
        head.addWidget(name_lbl)
        head.addStretch(1)
        self.pill = QLabel("Waiting")
        self.pill.setObjectName("StatusPill")
        head.addWidget(self.pill)
        col.addLayout(head)
        self.text = QLabel("Run a scan to check this channel.")
        self.text.setObjectName("DiffText")
        self.text.setFont(ui_font(12, 400))
        self.text.setWordWrap(True)
        self.text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        col.addWidget(self.text)
        row.addLayout(col, 1)

    def set_state(self, tone: str, state: str, detail: str) -> None:
        colors = {"ok": GREEN, "warn": AMBER, "err": RED}
        self.dot.setStyleSheet(
            f"background-color: {colors.get(tone, '#3A4250')}; border-radius: 4px; border: none;"
        )
        self.pill.setText(state)
        self.pill.setProperty("status", tone if tone in colors else "")
        repolish(self.pill)
        self.text.setText(detail)


class SyncPage(QWidget):
    rescanRequested = Signal()
    resyncRequested = Signal()
    cancelRequested = Signal()
    navigateRequested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.report: dict[str, Any] | None = None
        self._tg_enabled = False
        self._dc_enabled = False
        self._can_use = False
        self._setup_reason = ""
        self._scanning = False
        self._stale = False
        self.activity: str | None = None
        self._copy_buttons: list[QPushButton] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(36, 30, 36, 22)
        root.setSpacing(14)
        self.header = PageHeader("Sync", "Compare both mirrors and copy any missing packets so every item is protected in both places.")
        self.rescan_btn = QPushButton("Rescan")
        self.rescan_btn.setObjectName("Secondary")
        self.rescan_btn.setIcon(make_icon("sync", TEXT, 16))
        self.rescan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rescan_btn.clicked.connect(self.rescanRequested.emit)
        self.header.add_action(self.rescan_btn)
        root.addWidget(self.header)

        self.banner = Banner()
        root.addWidget(self.banner)

        self.progress = DualProgress("Sync activity")
        self.progress.cancelRequested.connect(self._cancel_clicked)
        self.progress.hide()
        root.addWidget(self.progress)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        col = QVBoxLayout(content)
        col.setContentsMargins(0, 2, 6, 18)
        col.setSpacing(14)

        stats_row = QHBoxLayout()
        stats_row.setContentsMargins(0, 0, 0, 0)
        stats_row.setSpacing(12)
        self.stat_items = StatCard("Items")
        self.stat_tg = StatCard("Telegram packets")
        self.stat_dc = StatCard("Discord packets")
        self.stat_missing = StatCard("Missing copies")
        for card in (self.stat_items, self.stat_tg, self.stat_dc, self.stat_missing):
            stats_row.addWidget(card, 1)
        col.addLayout(stats_row)

        channels = QFrame()
        channels.setObjectName("Card")
        ch_col = QVBoxLayout(channels)
        ch_col.setContentsMargins(20, 18, 20, 18)
        ch_col.setSpacing(10)
        ch_col.addWidget(section_label("Channels"))
        self.tg_channel = ChannelRow("Telegram", TG_COLOR)
        self.dc_channel = ChannelRow("Discord", DC_COLOR)
        ch_col.addWidget(self.tg_channel)
        ch_col.addWidget(self.dc_channel)
        col.addWidget(channels)

        diff_card = QFrame()
        diff_card.setObjectName("Card")
        diff_col = QVBoxLayout(diff_card)
        diff_col.setContentsMargins(20, 18, 20, 18)
        diff_col.setSpacing(10)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(10)
        top.addWidget(section_label("Mirror differences"))
        top.addStretch(1)
        self.resync_btn = QPushButton("Resync missing packets")
        self.resync_btn.setObjectName("Primary")
        self.resync_btn.setIcon(make_icon("sync", "#0A0A0B", 16))
        self.resync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.resync_btn.clicked.connect(self.resyncRequested.emit)
        top.addWidget(self.resync_btn)
        diff_col.addLayout(top)
        self.hint = QLabel(
            "Resync copies missing packets from the mirror that has them to the one that doesn't. "
            "Nothing is deleted, and replacing Telegram packets refreshes the pinned index."
        )
        self.hint.setObjectName("TinyNote")
        self.hint.setFont(ui_font(12, 400))
        self.hint.setWordWrap(True)
        diff_col.addWidget(self.hint)
        self.diff_host = QWidget()
        self.diff_layout = QVBoxLayout(self.diff_host)
        self.diff_layout.setContentsMargins(0, 0, 0, 0)
        self.diff_layout.setSpacing(8)
        diff_col.addWidget(self.diff_host)
        self.unavailable_note = QLabel()
        self.unavailable_note.setFont(ui_font(12, 400))
        self.unavailable_note.setStyleSheet(f"color: {AMBER}; background: transparent;")
        self.unavailable_note.setWordWrap(True)
        self.unavailable_note.hide()
        diff_col.addWidget(self.unavailable_note)
        col.addWidget(diff_card)
        col.addStretch(1)
        self.scroll.setWidget(content)
        root.addWidget(self.scroll, 1)
        self._rebuild_all()

    # ------------------------------------------------------------------ state
    def set_configured(self, tg_enabled: bool, dc_enabled: bool) -> None:
        self._tg_enabled = bool(tg_enabled)
        self._dc_enabled = bool(dc_enabled)
        self.progress.configure(self._tg_enabled, self._dc_enabled)
        self._rebuild_all()

    def set_platform_roles(self, platforms: dict[str, dict[str, Any]]) -> None:
        self.progress.apply_platform_roles(platforms)

    def set_setup_state(self, can_use: bool, reason: str = "") -> None:
        self._can_use = bool(can_use)
        self._setup_reason = reason
        self._rebuild_all()

    def reset_for_new_key(self) -> None:
        self.report = None
        self._scanning = False
        self._stale = False
        self.activity = None
        self.rescan_btn.setEnabled(True)
        self.rescan_btn.setText("Rescan")
        self.progress.hide()
        self.banner.hide_banner()
        self._rebuild_all()

    # ------------------------------------------------------------------ scan lifecycle
    def begin_scan(self, show_progress: bool, title: str = "Scanning vault") -> None:
        self._scanning = True
        self._stale = False
        self.rescan_btn.setEnabled(False)
        self.rescan_btn.setText("Scanning…")
        if show_progress:
            self.banner.hide_banner()
            self.activity = "scan"
            self.progress.set_title(title)
            self.progress.set_status("In progress", "info")
            self.progress.reset("Comparing both mirrors…")
            self.progress.set_cancel_visible(False)
            self.progress.show()
        self._update_actions()

    def finish_scan(self, result: dict[str, Any]) -> None:
        self._scanning = False
        self._stale = False
        self.rescan_btn.setEnabled(True)
        self.rescan_btn.setText("Rescan")
        if self.activity == "scan":
            self.activity = None
            self.progress.hide()
        self.apply_scan(result)

    def apply_scan(self, result: dict[str, Any]) -> None:
        self.report = dict(result.get("report") or {})
        self._scanning = False
        self._stale = False
        self._rebuild_all()
        report = self.report
        notes: list[str] = []
        if self._tg_enabled and not report.get("tg_ok") and report.get("tg_note"):
            notes.append(f"Telegram: {report.get('tg_note')}")
        if self._dc_enabled and not report.get("dc_ok") and report.get("dc_note"):
            notes.append(f"Discord: {report.get('dc_note')}")
        if notes:
            self.banner.show_message("warning", "Mirror comparison needs attention", "\n".join(notes))

    def scan_failed(self, message: str, cancelled: bool) -> None:
        self._scanning = False
        self.rescan_btn.setEnabled(True)
        self.rescan_btn.setText("Rescan")
        if self.activity == "scan":
            self.activity = None
            self.progress.hide()
        if cancelled:
            self.banner.show_message("info", "Scan cancelled", message or "The scan was cancelled.")
        else:
            self.banner.show_message("error", "Scan failed", message or "The vault could not be scanned.")
        self._update_actions()

    # ------------------------------------------------------------------ resync lifecycle
    def begin_resync(self) -> None:
        self.activity = "resync"
        self.banner.hide_banner()
        self.progress.set_title("Resyncing mirrors")
        self.progress.set_status("In progress", "info")
        self.progress.reset("Preparing to copy missing packets…")
        self.progress.set_cancel_visible(True, "Cancel")
        self.progress.show()
        self._update_actions()

    def _cancel_clicked(self) -> None:
        if self.activity not in ("scan", "resync"):
            return
        self.progress.cancel_btn.setEnabled(False)
        self.progress.cancel_btn.setText("Cancelling…")
        self.cancelRequested.emit()

    def on_progress(self, ev: dict[str, Any]) -> None:
        stage = str(ev.get("stage") or "")
        if self.activity == "resync" and stage == "resync":
            self.progress.update_event(ev)
        elif self.activity == "scan" and stage == "scan":
            self.progress.update_event(ev)

    def finish_resync(self, summary: dict[str, Any]) -> None:
        self.activity = None
        self.progress.set_cancel_visible(False)
        self.progress.hide()
        self._stale = True
        copied = int(summary.get("copied") or 0)
        to_tg = int(summary.get("to_telegram") or 0)
        to_dc = int(summary.get("to_discord") or 0)
        self.banner.show_message(
            "success",
            "Mirrors synchronized",
            f"Copied {copied} packet{'s' if copied != 1 else ''} — {to_tg} to Telegram, {to_dc} to Discord. "
            "The comparison will refresh as the follow-up scan finishes.",
        )
        self._update_actions()

    def resync_failed(self, message: str, cancelled: bool) -> None:
        self.activity = None
        self.progress.set_cancel_visible(False)
        self.progress.hide()
        self._stale = True
        if cancelled:
            self.banner.show_message("warning", "Resync cancelled", message or "Some copies may already have been made. A fresh scan will confirm the mirror state.")
        else:
            self.banner.show_message("error", "Resync failed", message or "The mirrors could not be synchronized.")
        self._update_actions()

    # ------------------------------------------------------------------ rendering
    def _rebuild_all(self) -> None:
        self._update_stats()
        self._update_channels()
        self._rebuild_differences()
        self._update_actions()

    def _update_stats(self) -> None:
        report = self.report
        if not report:
            self.stat_items.set_value("0", "in vault index")
            self.stat_tg.set_value("0", "in pinned index")
            self.stat_dc.set_value("0", "in channel history")
            self.stat_missing.set_value("—", "No scan yet" if self._can_use else "Not configured")
            return
        total = int(report.get("total_entities") or 0)
        missing_tg = int(report.get("packets_missing_on_telegram") or 0)
        missing_dc = int(report.get("packets_missing_on_discord") or 0)
        missing = missing_tg + missing_dc
        incomplete = int(report.get("incomplete_entities") or 0)
        self.stat_items.set_value(str(total), "in vault index")
        self.stat_tg.set_value(str(int(report.get("tg_packets") or 0)), "in pinned index")
        self.stat_dc.set_value(str(int(report.get("dc_packets") or 0)), "in channel history")
        if missing > 0:
            sub = f"{missing_tg} to Telegram · {missing_dc} to Discord"
            self.stat_missing.set_value(str(missing), sub, "warn")
        elif incomplete > 0:
            self.stat_missing.set_value(
                "0",
                f"{incomplete} item{'s' if incomplete != 1 else ''} incomplete on both",
                "warn",
            )
        elif total > 0:
            self.stat_missing.set_value("0", "Both mirrors are complete", "ok")
        else:
            self.stat_missing.set_value("0", "Nothing to compare")

    def _update_channels(self) -> None:
        configs = (
            ("tg", self.tg_channel, self._tg_enabled, "Telegram"),
            ("dc", self.dc_channel, self._dc_enabled, "Discord"),
        )
        report = self.report
        for key, row, enabled, label in configs:
            if not enabled:
                row.set_state("idle", "Not configured", f"Enable {label} in Settings to mirror backups here.")
                continue
            if report is None:
                row.set_state("", "Waiting", "Run a scan to check this channel.")
                continue
            ok = bool(report.get(f"{key}_ok"))
            note = str(report.get(f"{key}_note") or "").strip()
            detail = str(report.get(f"{key}_detail") or "").strip()
            text = " · ".join(dict.fromkeys(part for part in (note, detail) if part))
            if ok:
                row.set_state("ok", "Connected", text or "Channel is reachable.")
            else:
                row.set_state("err", "Unavailable", text or "This channel could not be reached.")

    def _update_actions(self) -> None:
        report = self.report
        busy = self._scanning or self.activity is not None or self._stale
        allowed = bool(
            report
            and report.get("resync_allowed")
            and report.get("has_differences")
            and self._can_use
            and not busy
        )
        self.resync_btn.setEnabled(allowed)
        if not self._can_use:
            tip = "Finish setup in Settings first"
        elif report is None:
            tip = "Run a scan first"
        elif not report.get("resync_allowed"):
            tip = "Both channels must be reachable to resync"
        elif not report.get("has_differences"):
            tip = "Nothing to resync"
        elif busy:
            tip = "Wait for the current operation to finish"
        else:
            tip = "Copy every missing packet to the channel that lacks it"
        self.resync_btn.setToolTip(tip)
        for btn in self._copy_buttons:
            btn.setEnabled(allowed)
            btn.setToolTip(tip if not allowed else "Resync copies all missing packets to the channel that lacks them")

    def _rebuild_differences(self) -> None:
        clear_layout(self.diff_layout)
        self._copy_buttons = []
        unavailable = int((self.report or {}).get("incomplete_entities") or 0)
        self.unavailable_note.setVisible(bool(self.report and unavailable > 0))
        if self.report and unavailable > 0:
            self.unavailable_note.setText(
                f"{unavailable} item{'s' if unavailable != 1 else ''} missing some packets on both platforms. "
                "Resync cannot restore those parts; back up the source again to repair the item."
            )
        report = self.report
        if not self._can_use:
            self._add_info(
                self._setup_reason or "Finish setup in Settings before comparing your mirrors.",
                action=("Open Settings", lambda: self.navigateRequested.emit("settings")),
            )
            return
        if report is None:
            self._add_info("Run a scan to compare what is stored on each mirror.")
            return
        differences = list(report.get("differences") or [])
        if not differences:
            total = int(report.get("total_entities") or 0)
            if total == 0:
                self._add_info("Nothing has been backed up yet. Once you back something up, its mirror status will appear here.")
            else:
                self._add_success("Both mirrors are in sync. Every item has matching packets on Telegram and Discord.")
            return
        for diff in differences:
            self._add_diff_row(diff)

    def _add_info(self, text: str, action: tuple[str, Any] | None = None) -> None:
        holder = QFrame()
        holder.setObjectName("NoteBox")
        row = QHBoxLayout(holder)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(12)
        lbl = QLabel(text)
        lbl.setObjectName("DiffText")
        lbl.setFont(ui_font(12.5, 400))
        lbl.setWordWrap(True)
        lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row.addWidget(lbl, 1)
        if action is not None:
            btn = QPushButton(action[0])
            btn.setObjectName("Secondary")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(action[1])
            row.addWidget(btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self.diff_layout.addWidget(holder)

    def _add_success(self, text: str) -> None:
        holder = QFrame()
        holder.setObjectName("NoteBox")
        row = QHBoxLayout(holder)
        row.setContentsMargins(14, 12, 14, 12)
        row.setSpacing(10)
        icon = QLabel()
        icon.setPixmap(make_pixmap("check", GREEN, 16))
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        lbl = QLabel(text)
        lbl.setFont(ui_font(12.5, 500))
        lbl.setStyleSheet(f"color: {GREEN}; background: transparent;")
        lbl.setWordWrap(True)
        lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row.addWidget(lbl, 1)
        self.diff_layout.addWidget(holder)

    def _add_diff_row(self, diff: dict[str, Any]) -> None:
        row = QFrame()
        row.setObjectName("DiffRow")
        h = QHBoxLayout(row)
        h.setContentsMargins(14, 12, 14, 12)
        h.setSpacing(12)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(4)
        title = QLabel(str(diff.get("display_name") or diff.get("entity_id") or "Item"))
        title.setObjectName("DiffTitle")
        title.setFont(ui_font(13, 600))
        title.setWordWrap(True)
        left.addWidget(title)
        missing_tg = [int(p) for p in diff.get("missing_on_telegram") or []]
        missing_dc = [int(p) for p in diff.get("missing_on_discord") or []]
        both = [int(p) for p in diff.get("unavailable_on_both") or []]
        lines: list[str] = []
        total = int(diff.get("total_parts") or 0)
        if total:
            lines.append(f"Telegram {int(diff.get('tg_parts') or 0)}/{total} · Discord {int(diff.get('dc_parts') or 0)}/{total}")
        if missing_tg:
            lines.append(f"Missing on Telegram: {format_parts(missing_tg)}")
        if missing_dc:
            lines.append(f"Missing on Discord: {format_parts(missing_dc)}")
        if both:
            lines.append(f"Missing on both: {format_parts(both)}")
        text = QLabel("\n".join(lines))
        text.setObjectName("DiffText")
        text.setFont(ui_font(12, 400))
        text.setWordWrap(True)
        text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        left.addWidget(text)
        h.addLayout(left, 1)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(6)
        right.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight)
        can_repair = bool(missing_tg or missing_dc)
        pill = QLabel("Needs sync" if can_repair else "Unavailable")
        pill.setObjectName("StatusPill")
        pill.setProperty("status", "warn" if can_repair else "err")
        pill.setFont(ui_font(11, 700))
        right.addWidget(pill, 0, Qt.AlignmentFlag.AlignRight)
        if missing_tg:
            btn = QPushButton("Copy to Telegram")
            btn.setObjectName("Secondary")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip("Copy missing packets to Telegram")
            btn.clicked.connect(self.resyncRequested.emit)
            right.addWidget(btn, 0, Qt.AlignmentFlag.AlignRight)
            self._copy_buttons.append(btn)
        if missing_dc:
            btn = QPushButton("Copy to Discord")
            btn.setObjectName("Secondary")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip("Copy missing packets to Discord")
            btn.clicked.connect(self.resyncRequested.emit)
            right.addWidget(btn, 0, Qt.AlignmentFlag.AlignRight)
            self._copy_buttons.append(btn)
        h.addLayout(right, 0)
        self.diff_layout.addWidget(row)
