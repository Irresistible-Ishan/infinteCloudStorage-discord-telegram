from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..packets import format_size
from .theme import (
    AMBER,
    DC_COLOR,
    DIM,
    GREEN,
    MUTED,
    TG_COLOR,
    TEXT,
    make_icon,
    make_pixmap,
    ui_font,
)
from .widgets import Banner, DualProgress, PageHeader, StatCard, clear_layout

IMAGE_EXTS = {"png", "jpg", "jpeg", "gif", "bmp", "webp", "ico"}


class EmptyState(QFrame):
    actionClicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("EmptyState")
        self.setMinimumHeight(340)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 36, 24, 36)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._box = QVBoxLayout()
        self._box.setSpacing(10)
        self._box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addLayout(self._box)
        self._mode = ""

    def set_content(self, mode: str, icon_name: str, title: str, text: str, button_text: str = "") -> None:
        self._mode = mode
        clear_layout(self._box)
        tile = QLabel()
        tile.setFixedSize(64, 64)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.setPixmap(make_pixmap(icon_name, "#A8B3C5", 28))
        tile.setStyleSheet("background-color: #10141B; border: 1px solid #202632; border-radius: 20px;")
        self._box.addWidget(tile, 0, Qt.AlignmentFlag.AlignHCenter)
        self._box.addSpacing(4)
        title_lbl = QLabel(title)
        title_lbl.setFont(ui_font(17, 600))
        title_lbl.setStyleSheet(f"color: {TEXT};")
        title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_lbl.setWordWrap(True)
        self._box.addWidget(title_lbl)
        body = QLabel(text)
        body.setFont(ui_font(12.5, 400))
        body.setStyleSheet(f"color: {MUTED};")
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body.setWordWrap(True)
        body.setMaximumWidth(460)
        self._box.addWidget(body, 0, Qt.AlignmentFlag.AlignHCenter)
        if button_text:
            self._box.addSpacing(6)
            btn = QPushButton(button_text)
            btn.setObjectName("Primary")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(self.actionClicked.emit)
            self._box.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)


class GalleryGrid(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(14)
        self._grid.setVerticalSpacing(14)
        self._cards: list[QWidget] = []
        self._cols = 0

    def set_cards(self, cards: list[QWidget]) -> None:
        for old in self._cards:
            self._grid.removeWidget(old)
            old.setParent(None)
            old.deleteLater()
        self._cards = list(cards)
        for card in self._cards:
            card.setParent(self)
        self._cols = 0
        self._relayout(force=True)

    def _column_count(self) -> int:
        width = max(1, self.width())
        cols = max(1, (width + 14) // (300 + 14))
        return max(1, min(cols, 4))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        cols = self._column_count()
        if cols != self._cols:
            self._relayout()

    def _relayout(self, force: bool = False) -> None:
        cols = self._column_count()
        if not force and cols == self._cols:
            return
        self._cols = cols
        while self._grid.count():
            self._grid.takeAt(0)
        for index, card in enumerate(self._cards):
            self._grid.addWidget(card, index // cols, index % cols)
        for col in range(4):
            self._grid.setColumnStretch(col, 1 if col < cols else 0)
        self.updateGeometry()


class VaultCard(QFrame):
    loadRequested = Signal(str)
    openRequested = Signal(str)
    revealRequested = Signal(str)
    previewRequested = Signal(str)

    def __init__(self, item: dict[str, Any], loaded: dict[str, Any] | None, key_line: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("VaultCard")
        self.item = item
        self.entity_id = str(item.get("entity_id") or "")
        self.display_name = str(item.get("display_name") or self.entity_id)
        self.loaded = loaded
        self.loading = False
        self._key_line = key_line
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(280)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 17, 18, 17)
        root.setSpacing(11)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(10)
        ext = str(item.get("ext") or "").upper()
        kind = str(item.get("kind") or "file")
        tile_text = "ZIP" if kind == "folder" else (ext[:4] if ext else "FILE")
        ext_tile = QLabel(tile_text)
        ext_tile.setObjectName("ExtTile")
        ext_tile.setFixedSize(42, 42)
        ext_tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ext_tile.setFont(ui_font(11, 700, 0.5))
        top.addWidget(ext_tile)
        top.addStretch(1)
        total = int(item.get("total_parts") or 0)
        tg_parts = int(item.get("tg_parts") or 0)
        dc_parts = int(item.get("dc_parts") or 0)
        tg_complete = bool(item.get("tg_complete"))
        dc_complete = bool(item.get("dc_complete"))
        can_load = bool(item.get("can_load"))
        if tg_complete and dc_complete:
            status_text, status = "Synced", "ok"
        elif can_load:
            status_text, status = "Partial", "warn"
        else:
            status_text, status = "Unavailable", "err"
        pill = QLabel(status_text)
        pill.setObjectName("StatusPill")
        pill.setProperty("status", status)
        pill.setFont(ui_font(11, 700))
        pill.setToolTip(f"Telegram {tg_parts}/{total} parts · Discord {dc_parts}/{total} parts")
        top.addWidget(pill, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(top)

        title = QLabel(self.display_name)
        title.setObjectName("VaultTitle")
        title.setFont(ui_font(14, 600))
        title.setWordWrap(True)
        title.setToolTip(self.display_name)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setMinimumHeight(38)
        title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        root.addWidget(title)

        meta_text = f"{format_size(item.get('original_size') or 0)} · {total} part{'s' if total != 1 else ''}"
        meta = QLabel(meta_text)
        meta.setObjectName("VaultMeta")
        meta.setFont(ui_font(12, 400))
        meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        root.addWidget(meta)

        self.key_label = QLabel(key_line)
        self.key_label.setObjectName("VaultMeta")
        self.key_label.setFont(ui_font(11, 500))
        self.key_label.setStyleSheet(f"color: {DIM};")
        self.key_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.key_label.setToolTip(key_line)
        self.key_label.setVisible(bool(key_line))
        root.addWidget(self.key_label)

        line = QFrame()
        line.setObjectName("Bar")
        line.setFrameShape(QFrame.Shape.NoFrame)
        root.addWidget(line)

        self.tg_row = self._platform_row("Telegram", TG_COLOR, tg_parts, total, tg_complete)
        self.dc_row = self._platform_row("Discord", DC_COLOR, dc_parts, total, dc_complete)
        root.addWidget(self.tg_row)
        root.addWidget(self.dc_row)

        root.addStretch(1)
        self.actions_host = QWidget()
        self.actions_layout = QVBoxLayout(self.actions_host)
        self.actions_layout.setContentsMargins(0, 2, 0, 0)
        self.actions_layout.setSpacing(6)
        root.addWidget(self.actions_host)
        self.load_btn: QPushButton | None = None
        self._build_actions()

    def _platform_row(self, name: str, color: str, parts: int, total: int, complete: bool) -> QWidget:
        host = QWidget()
        row = QHBoxLayout(host)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setStyleSheet(f"background-color: {color}; border-radius: 4px; border: none;")
        row.addWidget(dot)
        lbl = QLabel(name)
        lbl.setFont(ui_font(12, 500))
        lbl.setStyleSheet(f"color: {MUTED};")
        row.addWidget(lbl)
        row.addStretch(1)
        if complete:
            check = QLabel()
            check.setPixmap(make_pixmap("check", GREEN, 13))
            check.setToolTip("Complete")
            row.addWidget(check)
        count_color = GREEN if complete else (AMBER if parts > 0 else DIM)
        count = QLabel(f"{parts} / {total} parts")
        count.setFont(ui_font(12, 600))
        count.setStyleSheet(f"color: {count_color};")
        row.addWidget(count)
        host.setToolTip(f"{name}: {parts} of {total} packets available")
        return host

    def _clear_actions(self) -> None:
        clear_layout(self.actions_layout)
        self.load_btn = None

    def _build_actions(self) -> None:
        self._clear_actions()
        if self.loaded:
            path = str(self.loaded.get("path") or "")
            kind = str(self.loaded.get("kind") or "file")
            state = QLabel("Loaded · temporary session copy")
            state.setFont(ui_font(11, 600))
            state.setStyleSheet(f"color: {GREEN};")
            self.actions_layout.addWidget(state)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(7)
            open_btn = QPushButton("Open")
            open_btn.setObjectName("CardPrimary")
            open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            open_btn.clicked.connect(lambda: self.openRequested.emit(path))
            row.addWidget(open_btn, 1)
            reveal_btn = QPushButton("Folder")
            reveal_btn.setObjectName("CardButton")
            reveal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            reveal_btn.setToolTip("Show in folder")
            reveal_btn.clicked.connect(lambda: self.revealRequested.emit(path))
            row.addWidget(reveal_btn, 1)
            ext = str(self.item.get("ext") or "").lower()
            if kind == "file" and ext in IMAGE_EXTS:
                preview_btn = QPushButton("Preview")
                preview_btn.setObjectName("CardButton")
                preview_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                preview_btn.clicked.connect(lambda: self.previewRequested.emit(path))
                row.addWidget(preview_btn, 1)
            self.actions_layout.addLayout(row)
            return
        can_load = bool(self.item.get("can_load"))
        btn = QPushButton("Load" if can_load else "Not enough packets to load")
        btn.setObjectName("CardPrimary" if can_load else "CardButton")
        btn.setCursor(Qt.CursorShape.PointingHandCursor if can_load else Qt.CursorShape.ArrowCursor)
        btn.setEnabled(bool(can_load))
        btn.setToolTip("Download, decrypt, and open a temporary copy" if can_load else "This item is missing packets on both platforms")
        if can_load:
            btn.clicked.connect(lambda: self.loadRequested.emit(self.entity_id))
        self.actions_layout.addWidget(btn)
        self.load_btn = btn
        if self.loading and can_load:
            btn.setText("Loading…")
            btn.setEnabled(False)

    def set_loading(self, loading_here: bool, any_loading: bool) -> None:
        self.loading = loading_here
        if self.loaded or self.load_btn is None:
            return
        if not self.item.get("can_load"):
            return
        if loading_here:
            self.load_btn.setText("Loading…")
            self.load_btn.setEnabled(False)
        else:
            self.load_btn.setText("Load")
            self.load_btn.setEnabled(not any_loading)

    def mark_loaded(self, loaded: dict[str, Any]) -> None:
        self.loaded = loaded
        self.loading = False
        self._build_actions()

    def set_key_line(self, key_line: str) -> None:
        self._key_line = key_line
        self.key_label.setText(key_line)
        self.key_label.setToolTip(key_line)
        self.key_label.setVisible(bool(key_line))


class VaultPage(QWidget):
    rescanRequested = Signal()
    cancelRequested = Signal()
    navigateRequested = Signal(str)
    loadRequested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self.items: list[dict[str, Any]] = []
        self.report: dict[str, Any] | None = None
        self.loaded_cache: dict[str, dict[str, Any]] = {}
        self.cards: dict[str, VaultCard] = {}
        self.activity: str | None = None
        self.loading_id: str | None = None
        self._loading_name = ""
        self._scanning = False
        self._has_scanned = False
        self._can_use = False
        self._setup_reason = ""
        self._empty_mode = "idle"
        self._key_name = ""
        self._key_fp = ""
        self._tg_enabled = False
        self._dc_enabled = False
        self._last_scan_failed = False

        root = QVBoxLayout(self)
        root.setContentsMargins(36, 30, 36, 22)
        root.setSpacing(16)
        self.header = PageHeader("Vault", "Everything currently protected across your Telegram and Discord mirrors.")
        self.rescan_btn = QPushButton("Rescan")
        self.rescan_btn.setObjectName("Secondary")
        self.rescan_btn.setIcon(make_icon("sync", TEXT, 16))
        self.rescan_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rescan_btn.clicked.connect(self.rescanRequested.emit)
        self.header.add_action(self.rescan_btn)
        root.addWidget(self.header)

        self.banner = Banner()
        root.addWidget(self.banner)

        stats_row = QHBoxLayout()
        stats_row.setContentsMargins(0, 0, 0, 0)
        stats_row.setSpacing(12)
        self.stat_items = StatCard("Items")
        self.stat_tg = StatCard("Telegram packets")
        self.stat_dc = StatCard("Discord packets")
        self.stat_mirror = StatCard("Mirror status")
        for card in (self.stat_items, self.stat_tg, self.stat_dc, self.stat_mirror):
            stats_row.addWidget(card, 1)
        root.addLayout(stats_row)
        self._update_stats()

        self.progress = DualProgress("Vault activity")
        self.progress.cancelRequested.connect(self._cancel_clicked)
        self.progress.hide()
        root.addWidget(self.progress)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content_col = QVBoxLayout(content)
        content_col.setContentsMargins(0, 2, 6, 18)
        content_col.setSpacing(0)
        self.grid = GalleryGrid()
        content_col.addWidget(self.grid)
        self.empty_state = EmptyState()
        self.empty_state.actionClicked.connect(self._empty_action)
        content_col.addWidget(self.empty_state)
        content_col.addStretch(1)
        self.scroll.setWidget(content)
        root.addWidget(self.scroll, 1)
        self._refresh_gallery()

    # ------------------------------------------------------------------ configuration / connection state
    def set_key_info(self, key_name: str, fingerprint: str) -> None:
        self._key_name = key_name or ""
        self._key_fp = fingerprint or ""
        line = self._key_line()
        for card in self.cards.values():
            card.set_key_line(line)

    def _key_line(self) -> str:
        if not self._key_name:
            return ""
        return f"Key {self._key_name} · {self._key_fp}" if self._key_fp else f"Key {self._key_name}"

    def set_configured(self, tg_enabled: bool, dc_enabled: bool) -> None:
        self._tg_enabled = bool(tg_enabled)
        self._dc_enabled = bool(dc_enabled)
        self.progress.configure(self._tg_enabled, self._dc_enabled)

    def set_platform_roles(self, platforms: dict[str, dict[str, Any]]) -> None:
        self.progress.apply_platform_roles(platforms)

    def set_setup_state(self, can_use: bool, reason: str = "") -> None:
        self._can_use = bool(can_use)
        self._setup_reason = reason
        self._refresh_gallery()

    def reset_for_new_key(self) -> None:
        self.items = []
        self.report = None
        self.loaded_cache.clear()
        self._has_scanned = False
        self._scanning = False
        self._last_scan_failed = False
        self.activity = None
        self.loading_id = None
        self.progress.hide()
        self.banner.hide_banner()
        self.rescan_btn.setEnabled(True)
        self.rescan_btn.setText("Rescan")
        self._refresh_gallery()
        self._update_stats()

    # ------------------------------------------------------------------ stats / gallery
    def _update_stats(self) -> None:
        report = self.report
        if not report:
            self.stat_items.set_value("0", "in vault index")
            self.stat_tg.set_value("0", "packets in index")
            self.stat_dc.set_value("0", "packets in channel")
            if not self._can_use:
                self.stat_mirror.set_value("—", "Not configured")
            else:
                self.stat_mirror.set_value("—", "No scan yet")
            return
        total = int(report.get("total_entities") or 0)
        self.stat_items.set_value(str(total), "in vault index")
        self.stat_tg.set_value(str(int(report.get("tg_packets") or 0)), "packets in index")
        self.stat_dc.set_value(str(int(report.get("dc_packets") or 0)), "packets in channel")
        incomplete = int(report.get("incomplete_entities") or 0)
        differing = int(report.get("differing_entities") or 0)
        if total == 0:
            self.stat_mirror.set_value("Empty", "Nothing mirrored yet")
        elif incomplete > 0:
            self.stat_mirror.set_value("Incomplete", f"{incomplete} item{'s' if incomplete != 1 else ''} missing packets on both", "warn")
        elif report.get("has_differences"):
            self.stat_mirror.set_value("Review", f"{differing} item{'s' if differing != 1 else ''} differ between mirrors", "warn")
        else:
            self.stat_mirror.set_value("Synced", "Both mirrors match", "ok")

    def _refresh_gallery(self) -> None:
        key_line = self._key_line()
        new_cards: list[VaultCard] = []
        self.cards = {}
        for item in self.items:
            eid = str(item.get("entity_id") or "")
            card = VaultCard(item, self.loaded_cache.get(eid), key_line)
            card.loadRequested.connect(self.loadRequested.emit)
            card.openRequested.connect(self._open_path)
            card.revealRequested.connect(self._reveal_path)
            card.previewRequested.connect(self._preview_path)
            new_cards.append(card)
            self.cards[eid] = card
        self.grid.set_cards(new_cards)
        self.grid.setVisible(bool(new_cards))
        self.empty_state.setVisible(not new_cards)
        if not new_cards:
            self._update_empty_state()

    def _update_empty_state(self) -> None:
        if self.items:
            return
        if not self._can_use:
            self._empty_mode = "setup"
            self.empty_state.set_content(
                "setup", "settings", "Finish setting up OrbitVault",
                self._setup_reason or "Add your encryption key and at least one storage channel in Settings. Your mirrored items will appear here.",
                "Open Settings",
            )
        elif self._scanning:
            self._empty_mode = "scan"
            self.empty_state.set_content(
                "scan", "vault", "Scanning your vault…",
                "Reading the Telegram index and Discord channel history.", "",
            )
        elif self._last_scan_failed:
            self._empty_mode = "retry"
            self.empty_state.set_content(
                "retry", "alert", "Could not load your vault",
                "The last scan did not finish. Check the message above or try again.", "Rescan",
            )
        elif not self._has_scanned:
            self._empty_mode = "idle"
            self.empty_state.set_content(
                "idle", "vault", "Your vault is waiting",
                "Run a scan to read the mirrored index from your channels.", "Scan vault",
            )
        else:
            self._empty_mode = "empty"
            self.empty_state.set_content(
                "empty", "backup", "Your vault is empty",
                "Back up a file or folder and it will appear here, mirrored on Telegram and Discord.", "Go to Backup",
            )

    def _empty_action(self) -> None:
        if self._empty_mode == "setup":
            self.navigateRequested.emit("settings")
        elif self._empty_mode == "empty":
            self.navigateRequested.emit("backup")
        else:
            self.rescanRequested.emit()

    # ------------------------------------------------------------------ scan lifecycle
    def begin_scan(self, show_progress: bool, title: str = "Scanning vault") -> None:
        self._scanning = True
        self._last_scan_failed = False
        self.rescan_btn.setEnabled(False)
        self.rescan_btn.setText("Scanning…")
        if show_progress:
            self.banner.hide_banner()
            self.activity = "scan"
            self.progress.set_title(title)
            self.progress.set_status("In progress", "info")
            self.progress.reset("Starting scan…")
            self.progress.set_cancel_visible(False)
            self.progress.show()
        if not self.items:
            self._update_empty_state()

    def finish_scan(self, result: dict[str, Any]) -> None:
        self._scanning = False
        self._last_scan_failed = False
        self._has_scanned = True
        self.rescan_btn.setEnabled(True)
        self.rescan_btn.setText("Rescan")
        if self.activity == "scan":
            self.activity = None
            self.progress.hide()
        self.apply_scan(result)

    def apply_scan(self, result: dict[str, Any]) -> None:
        self.items = list(result.get("gallery") or [])
        self.report = dict(result.get("report") or {})
        self._has_scanned = True
        self._update_stats()
        self._refresh_gallery()
        notes: list[str] = []
        report = self.report
        if self._tg_enabled and not report.get("tg_ok") and report.get("tg_note"):
            notes.append(f"Telegram: {report.get('tg_note')}")
        if self._dc_enabled and not report.get("dc_ok") and report.get("dc_note"):
            notes.append(f"Discord: {report.get('dc_note')}")
        if notes:
            self.banner.show_message("warning", "Some channels need attention", "\n".join(notes))

    def scan_failed(self, message: str, cancelled: bool) -> None:
        self._scanning = False
        self._last_scan_failed = True
        self.rescan_btn.setEnabled(True)
        self.rescan_btn.setText("Rescan")
        if self.activity == "scan":
            self.activity = None
            self.progress.hide()
        if cancelled:
            self.banner.show_message("info", "Scan cancelled", message or "The scan was cancelled.")
        else:
            self.banner.show_message("error", "Scan failed", message or "The vault could not be scanned.")
        if not self.items:
            self._update_empty_state()

    # ------------------------------------------------------------------ load lifecycle
    def begin_load(self, entity_id: str, display_name: str) -> None:
        self.activity = "load"
        self.loading_id = entity_id
        self._loading_name = display_name
        self.banner.hide_banner()
        self.progress.set_title(f"Loading {display_name}")
        self.progress.set_status("In progress", "info")
        self.progress.reset("Waiting to download packets…")
        self.progress.set_cancel_visible(True, "Cancel")
        self.progress.show()
        for eid, card in self.cards.items():
            card.set_loading(eid == entity_id, True)

    def _cancel_clicked(self) -> None:
        if self.activity not in ("load", "scan"):
            return
        self.progress.cancel_btn.setEnabled(False)
        self.progress.cancel_btn.setText("Cancelling…")
        self.cancelRequested.emit()

    def on_progress(self, ev: dict[str, Any]) -> None:
        stage = str(ev.get("stage") or "")
        if self.activity == "scan" and stage == "scan":
            self.progress.update_event(ev)
        elif self.activity == "load" and stage == "load":
            self.progress.update_event(ev)

    def load_finished(self, entity_id: str, loaded: dict[str, Any]) -> None:
        self.activity = None
        self.loading_id = None
        self.progress.set_cancel_visible(False)
        self.progress.hide()
        self.loaded_cache[entity_id] = loaded
        card = self.cards.get(entity_id)
        if card is not None:
            card.mark_loaded(loaded)
        for eid, other in self.cards.items():
            if eid != entity_id:
                other.set_loading(False, False)
        self.banner.show_message(
            "success",
            f"Loaded {loaded.get('display_name') or loaded.get('entity_id') or 'item'}",
            "A decrypted copy was placed in a temporary session. It is removed when OrbitVault closes or when the encryption key is reset.",
        )

    def load_failed(self, entity_id: str, message: str, cancelled: bool) -> None:
        self.activity = None
        self.loading_id = None
        self.progress.set_cancel_visible(False)
        self.progress.hide()
        for card in self.cards.values():
            card.set_loading(False, False)
        if cancelled:
            self.banner.show_message("warning", "Load cancelled", message or "No item was loaded.")
        else:
            self.banner.show_message("error", "Could not load item", message or "The item could not be loaded.")

    # ------------------------------------------------------------------ local file actions
    def _open_path(self, path: str) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _reveal_path(self, path: str) -> None:
        import os
        import subprocess
        import sys

        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                self._open_path(os.path.dirname(path) if os.path.isfile(path) else path)
        except Exception:  # noqa: BLE001
            self._open_path(os.path.dirname(path))

    def _preview_path(self, path: str) -> None:
        from .dialogs import PreviewDialog

        dialog = PreviewDialog(path, self)
        dialog.exec()
