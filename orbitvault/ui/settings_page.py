from __future__ import annotations

import re
from typing import Any

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..crypto import normalize_key_name, validate_passphrase
from .theme import (
    DC_COLOR,
    DIM,
    GREEN,
    MUTED,
    RED,
    TEXT,
    TEXT_SOFT,
    TG_COLOR,
    make_icon,
    make_pixmap,
    repolish,
    set_prop,
    ui_font,
)
from .widgets import Banner, PageHeader, clear_layout, icon_button, section_label


class BotEditRow(QFrame):
    changed = Signal()
    removeRequested = Signal()
    submitted = Signal()

    def __init__(
        self,
        index: int,
        username: str = "",
        has_token: bool = False,
        merge_label: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("BotRow")
        self.has_token = bool(has_token)
        self.merge_label = merge_label or username
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 9, 10, 9)
        row.setSpacing(8)
        self.index_label = QLabel()
        self.index_label.setFont(ui_font(11, 700))
        self.index_label.setStyleSheet(f"color: {DIM}; background: transparent;")
        self.index_label.setFixedWidth(24)
        row.addWidget(self.index_label)
        self.user_edit = QLineEdit(username)
        self.user_edit.setPlaceholderText("Bot username (without @)")
        self.user_edit.setMinimumWidth(150)
        self.user_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row.addWidget(self.user_edit, 2)
        self.token_edit = QLineEdit()
        self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.token_edit.setPlaceholderText("Stored token - leave blank to keep" if self.has_token else "Bot token")
        self.token_edit.setMinimumWidth(170)
        self.token_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row.addWidget(self.token_edit, 3)
        self.show_btn = QPushButton("Show")
        self.show_btn.setObjectName("LinkButton")
        self.show_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_btn.setFixedWidth(46)
        self.show_btn.setToolTip("Show or hide the token text")
        self.show_btn.clicked.connect(self._toggle_token)
        row.addWidget(self.show_btn)
        self.remove_btn = icon_button("trash", "Remove this bot", color=DIM, size=15)
        self.remove_btn.setFixedSize(30, 30)
        row.addWidget(self.remove_btn)
        self.set_index(index)
        self.user_edit.textChanged.connect(self._edited)
        self.token_edit.textChanged.connect(self._edited)
        self.user_edit.returnPressed.connect(self.submitted.emit)
        self.token_edit.returnPressed.connect(self.submitted.emit)
        self.remove_btn.clicked.connect(self.removeRequested.emit)

    def set_index(self, index: int) -> None:
        self.index_label.setText(f"#{index}")

    def _edited(self, *_: Any) -> None:
        self.changed.emit()

    def _toggle_token(self) -> None:
        if self.token_edit.echoMode() == QLineEdit.EchoMode.Password:
            self.token_edit.setEchoMode(QLineEdit.EchoMode.Normal)
            self.show_btn.setText("Hide")
        else:
            self.token_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self.show_btn.setText("Show")

    def username(self) -> str:
        return self.user_edit.text().strip().lstrip("@").strip()

    def token(self) -> str:
        return self.token_edit.text().strip()


class SettingsPage(QWidget):
    saveRequested = Signal(dict, object)
    testRequested = Signal()
    discoverChatsRequested = Signal()
    resetKeyRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Page")
        self._loading = False
        self._dirty = False
        self._busy = False
        self._busy_kind: str | None = None
        self._pending_action: str | None = None
        self._has_key = False
        self._key_name = ""
        self._key_fingerprint = ""
        self._rows: dict[str, list[BotEditRow]] = {"discord": [], "telegram": []}
        self._discover_menu: QMenu | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(36, 30, 36, 22)
        root.setSpacing(14)
        root.addWidget(PageHeader("Settings", "Connect your mirrors, choose bots, and protect the vault with an encryption key."))

        self.banner = Banner()
        root.addWidget(self.banner)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        wrap = QWidget()
        wrap_row = QHBoxLayout(wrap)
        wrap_row.setContentsMargins(0, 2, 6, 16)
        wrap_row.setSpacing(0)
        wrap_row.addStretch(1)
        inner = QWidget()
        inner.setMaximumWidth(940)
        inner.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        inner_col = QVBoxLayout(inner)
        inner_col.setContentsMargins(0, 0, 0, 0)
        inner_col.setSpacing(14)
        wrap_row.addWidget(inner, 100)
        wrap_row.addStretch(1)

        inner_col.addWidget(self._build_discord_card())
        inner_col.addWidget(self._build_telegram_card())
        inner_col.addWidget(self._build_key_card())
        inner_col.addStretch(1)
        self.scroll.setWidget(wrap)
        root.addWidget(self.scroll, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 2, 6, 0)
        footer.setSpacing(10)
        self.footer_note = QLabel("All changes saved.")
        self.footer_note.setObjectName("TinyNote")
        self.footer_note.setFont(ui_font(12, 500))
        set_prop(self.footer_note, "tone", "muted")
        footer.addWidget(self.footer_note)
        footer.addStretch(1)
        self.test_btn = QPushButton("Test connections")
        self.test_btn.setObjectName("Secondary")
        self.test_btn.setIcon(make_icon("shield", TEXT_SOFT, 15))
        self.test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_btn.clicked.connect(self._test_clicked)
        footer.addWidget(self.test_btn)
        self.save_btn = QPushButton("Save changes")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setIcon(make_icon("check", "#07080A", 15))
        self.save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_btn.clicked.connect(self._save_clicked)
        footer.addWidget(self.save_btn)
        root.addLayout(footer)
        self._update_footer()

    # ------------------------------------------------------------------ card builders
    def _card_header(self, color: str, title: str, subtitle: str, with_pill: bool = False) -> tuple[QWidget, QLabel | None]:
        header = QWidget()
        col = QVBoxLayout(header)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(9)
        dot = QLabel()
        dot.setFixedSize(10, 10)
        dot.setStyleSheet(f"background-color: {color}; border-radius: 5px; border: none;")
        row.addWidget(dot)
        title_lbl = QLabel(title)
        title_lbl.setObjectName("CardTitle")
        title_lbl.setFont(ui_font(16, 600))
        row.addWidget(title_lbl)
        row.addStretch(1)
        pill: QLabel | None = None
        if with_pill:
            pill = QLabel("Not set")
            pill.setObjectName("StatusPill")
            pill.setFont(ui_font(11, 700))
            row.addWidget(pill)
        col.addLayout(row)
        sub = QLabel(subtitle)
        sub.setObjectName("CardSubtitle")
        sub.setFont(ui_font(12.5, 400))
        sub.setWordWrap(True)
        sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        col.addWidget(sub)
        return header, pill

    def _field_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("FieldLabel")
        lbl.setFont(ui_font(11.5, 600))
        return lbl

    def _helper(self, text: str, color: str | None = None) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("TinyNote")
        lbl.setFont(ui_font(11.5, 400))
        lbl.setWordWrap(True)
        lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        if color:
            lbl.setStyleSheet(f"color: {color}; background: transparent;")
        return lbl

    def _new_card(self) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("Card")
        col = QVBoxLayout(card)
        col.setContentsMargins(22, 20, 22, 20)
        col.setSpacing(11)
        return card, col

    def _build_discord_card(self) -> QFrame:
        card, col = self._new_card()
        header, _ = self._card_header(
            DC_COLOR,
            "Discord",
            "Packets are posted by your bot pool into one text channel on your server.",
        )
        col.addWidget(header)
        col.addSpacing(2)
        col.addWidget(self._field_label("Discord Channel ID"))
        self.dc_channel_edit = QLineEdit()
        self.dc_channel_edit.setPlaceholderText("e.g. 123456789012345678")
        col.addWidget(self.dc_channel_edit)
        col.addWidget(
            self._helper(
                "In Discord, enable Developer Mode, right-click the storage channel, and choose Copy Channel ID. "
                "The channel must be in a server your bots can access."
            )
        )
        col.addSpacing(4)
        bot_head = QHBoxLayout()
        bot_head.setContentsMargins(0, 0, 0, 0)
        bot_head.addWidget(self._field_label("Bots"))
        bot_head.addStretch(1)
        col.addLayout(bot_head)
        col.addWidget(
            self._helper(
                "Every healthy bot uploads packets in parallel. Discord needs no index message; the app reads the channel history directly."
            )
        )
        self.dc_rows_host = QWidget()
        self.dc_rows_layout = QVBoxLayout(self.dc_rows_host)
        self.dc_rows_layout.setContentsMargins(0, 0, 0, 0)
        self.dc_rows_layout.setSpacing(8)
        self.dc_empty = self._helper("No Discord bots yet. Add at least one bot to enable this mirror.", MUTED)
        self.dc_empty.setStyleSheet(f"color: {MUTED}; background: transparent;")
        self.dc_rows_layout.addWidget(self.dc_empty)
        col.addWidget(self.dc_rows_host)
        self.dc_add_btn = QPushButton("Add bot")
        self.dc_add_btn.setObjectName("Secondary")
        self.dc_add_btn.setIcon(make_icon("plus", TEXT_SOFT, 15))
        self.dc_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dc_add_btn.clicked.connect(lambda: self._add_bot("discord"))
        add_row = QHBoxLayout()
        add_row.setContentsMargins(0, 0, 0, 0)
        add_row.addWidget(self.dc_add_btn)
        add_row.addStretch(1)
        col.addLayout(add_row)
        self.dc_channel_edit.textChanged.connect(self._mark_dirty)
        return card

    def _build_telegram_card(self) -> QFrame:
        card, col = self._new_card()
        header, _ = self._card_header(
            TG_COLOR,
            "Telegram",
            "All healthy bots upload packets in parallel. One pinned index in this group records what is in the vault.",
        )
        col.addWidget(header)
        col.addSpacing(2)
        col.addWidget(self._field_label("Telegram Chat ID"))
        id_row = QHBoxLayout()
        id_row.setContentsMargins(0, 0, 0, 0)
        id_row.setSpacing(8)
        self.tg_chat_edit = QLineEdit()
        self.tg_chat_edit.setPlaceholderText("e.g. -1001234567890")
        id_row.addWidget(self.tg_chat_edit, 1)
        self.detect_btn = QPushButton("Auto-detect")
        self.detect_btn.setObjectName("Secondary")
        self.detect_btn.setIcon(make_icon("refresh", TEXT_SOFT, 15))
        self.detect_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.detect_btn.setToolTip("List group chats from the bots' latest Telegram update")
        self.detect_btn.clicked.connect(self._detect_clicked)
        id_row.addWidget(self.detect_btn)
        col.addLayout(id_row)
        col.addWidget(
            self._helper(
                "Numeric group or supergroup ID (usually starts with -100). Save your Telegram bots first, send a message in "
                "the group from a member account, then Auto-detect can list chats your bots have seen. You can also paste the "
                "ID from another bot such as @userinfobot."
            )
        )
        col.addSpacing(4)
        col.addWidget(self._field_label("Bots"))
        col.addWidget(
            self._helper(
                "Every healthy bot uploads packets in parallel. The first available bot also publishes the pinned vault index after uploads finish."
            )
        )
        self.tg_rows_host = QWidget()
        self.tg_rows_layout = QVBoxLayout(self.tg_rows_host)
        self.tg_rows_layout.setContentsMargins(0, 0, 0, 0)
        self.tg_rows_layout.setSpacing(8)
        self.tg_empty = self._helper("No Telegram bots yet. Add at least one bot to enable this mirror.", MUTED)
        self.tg_empty.setStyleSheet(f"color: {MUTED}; background: transparent;")
        self.tg_rows_layout.addWidget(self.tg_empty)
        col.addWidget(self.tg_rows_host)
        self.tg_add_btn = QPushButton("Add bot")
        self.tg_add_btn.setObjectName("Secondary")
        self.tg_add_btn.setIcon(make_icon("plus", TEXT_SOFT, 15))
        self.tg_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.tg_add_btn.clicked.connect(lambda: self._add_bot("telegram"))
        add_row = QHBoxLayout()
        add_row.setContentsMargins(0, 0, 0, 0)
        add_row.addWidget(self.tg_add_btn)
        add_row.addStretch(1)
        col.addLayout(add_row)
        self.tg_chat_edit.textChanged.connect(self._mark_dirty)
        return card

    def _build_key_card(self) -> QFrame:
        card, col = self._new_card()
        header, self.key_pill = self._card_header(
            "#C9D3E2",
            "Encryption key",
            "AES-256-GCM encryption is applied locally before packets leave this computer. Your passphrase is never uploaded.",
            with_pill=True,
        )
        col.addWidget(header)
        self.key_host = QWidget()
        self.key_layout = QVBoxLayout(self.key_host)
        self.key_layout.setContentsMargins(0, 0, 0, 0)
        self.key_layout.setSpacing(11)
        col.addWidget(self.key_host)
        return card

    # ------------------------------------------------------------------ config rendering
    def apply_config(self, public: dict[str, Any]) -> None:
        self._loading = True
        try:
            self.dc_channel_edit.setText(str(public.get("discord_channel_id") or ""))
            self.tg_chat_edit.setText(str(public.get("telegram_chat_id") or ""))
            for platform, key in (("discord", "discord_bots"), ("telegram", "telegram_bots")):
                self._clear_rows(platform)
                for bot in public.get(key) or []:
                    if not isinstance(bot, dict):
                        continue
                    username = str(bot.get("username") or "")
                    merge_label = str(bot.get("label") or username)
                    row = BotEditRow(len(self._rows[platform]) + 1, username, True, merge_label)
                    self._wire_row(platform, row)
                    self._rows[platform].append(row)
                    self._rows_layout(platform).addWidget(row)
            self._update_rows_ui()
            self._has_key = bool(public.get("has_key")) or bool(
                public.get("key_name") and public.get("key_fingerprint")
            )
            self._key_name = str(public.get("key_name") or "")
            self._key_fingerprint = str(public.get("key_fingerprint") or "")
            self._rebuild_key_card()
        finally:
            self._loading = False
        self._dirty = False
        self._update_footer()

    def _clear_rows(self, platform: str) -> None:
        layout = self._rows_layout(platform)
        for row in self._rows[platform]:
            layout.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        self._rows[platform].clear()

    def _rows_layout(self, platform: str) -> QVBoxLayout:
        return self.dc_rows_layout if platform == "discord" else self.tg_rows_layout

    def _wire_row(self, platform: str, row: BotEditRow) -> None:
        row.changed.connect(self._mark_dirty)
        row.submitted.connect(self._save_clicked)
        row.removeRequested.connect(lambda r=row, p=platform: self._remove_row(p, r))

    def _update_rows_ui(self) -> None:
        self.dc_empty.setVisible(not self._rows["discord"])
        self.tg_empty.setVisible(not self._rows["telegram"])

    def _add_bot(self, platform: str) -> None:
        if self._busy:
            return
        row = BotEditRow(len(self._rows[platform]) + 1)
        self._wire_row(platform, row)
        self._rows[platform].append(row)
        self._rows_layout(platform).addWidget(row)
        self._update_rows_ui()
        self._mark_dirty()
        row.user_edit.setFocus(Qt.FocusReason.OtherFocusReason)

    def _remove_row(self, platform: str, row: BotEditRow) -> None:
        if self._busy:
            return
        if row not in self._rows[platform]:
            return
        self._rows[platform].remove(row)
        self._rows_layout(platform).removeWidget(row)
        row.setParent(None)
        row.deleteLater()
        for index, other in enumerate(self._rows[platform], start=1):
            other.set_index(index)
        self._update_rows_ui()
        self._mark_dirty()

    def _rebuild_key_card(self) -> None:
        clear_layout(self.key_layout)
        if self._has_key:
            if self.key_pill is not None:
                self.key_pill.setText("Active")
                set_prop(self.key_pill, "status", "ok")
                repolish(self.key_pill)
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(12)
            tile = QFrame()
            tile.setObjectName("KeyTile")
            tile.setFixedSize(52, 52)
            tile_row = QHBoxLayout(tile)
            tile_row.setContentsMargins(0, 0, 0, 0)
            icon_lbl = QLabel()
            icon_lbl.setPixmap(make_pixmap("key", "#DDE3EC", 24))
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tile_row.addWidget(icon_lbl)
            row.addWidget(tile)
            info = QVBoxLayout()
            info.setContentsMargins(0, 0, 0, 0)
            info.setSpacing(3)
            name_lbl = QLabel(self._key_name or "Vault key")
            name_lbl.setObjectName("KeyName")
            name_lbl.setFont(ui_font(17, 700))
            name_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            info.addWidget(name_lbl)
            fp_lbl = QLabel(f"Fingerprint · {self._key_fingerprint or '—'}")
            fp_lbl.setObjectName("TinyNote")
            fp_lbl.setFont(ui_font(12, 500))
            fp_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            info.addWidget(fp_lbl)
            row.addLayout(info, 1)
            reset_btn = QPushButton("Reset key…")
            reset_btn.setObjectName("Danger")
            reset_btn.setIcon(make_icon("alert", "#FCA5A5", 15))
            reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            reset_btn.setToolTip("Replace the active encryption key with a new one")
            reset_btn.clicked.connect(self.resetKeyRequested.emit)
            row.addWidget(reset_btn, 0, Qt.AlignmentFlag.AlignVCenter)
            self.key_layout.addLayout(row)
            self.key_layout.addWidget(
                self._helper(
                    "The passphrase is stored protected for this Windows user so backup and load work without re-entering it. "
                    "Resetting creates a new key for future backups: old packets cannot be read with the new key, and new packets "
                    "replace them as you back up again. Existing copies are never deleted by OrbitVault."
                )
            )
            return
        if self.key_pill is not None:
            self.key_pill.setText("Not set")
            set_prop(self.key_pill, "status", "warn")
            repolish(self.key_pill)
        self.key_layout.addWidget(self._field_label("Key name"))
        self.key_name_edit = QLineEdit()
        self.key_name_edit.setPlaceholderText("e.g. My-Vault")
        self.key_name_edit.setText("")
        self.key_layout.addWidget(self.key_name_edit)
        self.key_layout.addWidget(
            self._helper("Letters, numbers, and hyphens. Case-sensitive: My-Vault and my-vault are different keys.")
        )
        cols = QHBoxLayout()
        cols.setContentsMargins(0, 0, 0, 0)
        cols.setSpacing(12)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(6)
        left.addWidget(self._field_label("Passphrase"))
        self.key_pass_edit = QLineEdit()
        self.key_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_pass_edit.setPlaceholderText("At least 8 characters")
        left.addWidget(self.key_pass_edit)
        cols.addLayout(left, 1)
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(6)
        right.addWidget(self._field_label("Confirm passphrase"))
        self.key_confirm_edit = QLineEdit()
        self.key_confirm_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_confirm_edit.setPlaceholderText("Repeat the passphrase")
        right.addWidget(self.key_confirm_edit)
        cols.addLayout(right, 1)
        self.key_layout.addLayout(cols)
        self.key_layout.addWidget(
            self._helper(
                "You need this key name and passphrase to load backups in another vault. OrbitVault stores a protected copy for this "
                "Windows user. There is no recovery if both the passphrase and this computer are lost."
            )
        )
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 2, 0, 0)
        action_row.setSpacing(12)
        self.lock_btn = QPushButton("Lock key")
        self.lock_btn.setObjectName("Primary")
        self.lock_btn.setIcon(make_icon("lock", "#07080A", 15))
        self.lock_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lock_btn.setToolTip("Activate encryption and save bot and channel settings")
        self.lock_btn.clicked.connect(self._lock_clicked)
        action_row.addWidget(self.lock_btn)
        note = self._helper("Locking the key also saves the channel and bot settings above.")
        note.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        action_row.addWidget(note, 1)
        self.key_layout.addLayout(action_row)
        for edit in (self.key_name_edit, self.key_pass_edit, self.key_confirm_edit):
            edit.returnPressed.connect(self._lock_clicked)

    # ------------------------------------------------------------------ dirty / busy
    def _mark_dirty(self, *_: Any) -> None:
        if self._loading:
            return
        self._dirty = True
        self._update_footer()

    def _update_footer(self) -> None:
        if self._busy:
            if self._busy_kind == "save":
                self.save_btn.setText("Locking…" if self._pending_action == "lock" else "Saving…")
            else:
                self.save_btn.setText("Save changes")
            self.test_btn.setText("Testing…" if self._busy_kind == "test" else "Test connections")
            self.save_btn.setEnabled(False)
            self.test_btn.setEnabled(False)
            if self._busy_kind in ("save", "test", "discover", "reset_key", "lock_key"):
                note, tone = "Working…", "muted"
            else:
                note, tone = "Another operation is in progress.", "muted"
            self.footer_note.setText(note)
            set_prop(self.footer_note, "tone", tone)
            repolish(self.footer_note)
            return
        self.save_btn.setText("Save changes")
        self.test_btn.setText("Test connections")
        self.save_btn.setEnabled(self._dirty)
        self.test_btn.setEnabled(True)
        self.save_btn.setToolTip(
            "Save bot and channel changes and reconnect" if self._dirty else "No unsaved changes"
        )
        self.test_btn.setToolTip("Verify the saved bots can reach Telegram and Discord")
        if self._dirty:
            self.footer_note.setText("Unsaved changes")
            set_prop(self.footer_note, "tone", "warn")
        else:
            self.footer_note.setText("All changes saved.")
            set_prop(self.footer_note, "tone", "muted")
        repolish(self.footer_note)

    def set_busy(self, kind: str | None) -> None:
        self._busy = kind is not None
        self._busy_kind = kind
        if kind is None:
            self._pending_action = None
        self.scroll.setEnabled(not self._busy)
        self._update_detect_button()
        self._update_footer()

    def _update_detect_button(self) -> None:
        if self._busy_kind == "discover":
            self.detect_btn.setText("Detecting…")
            self.detect_btn.setEnabled(False)
        else:
            self.detect_btn.setText("Auto-detect")
            self.detect_btn.setEnabled(not self._busy)

    # ------------------------------------------------------------------ validation / submissions
    def _collect_bots(self, platform: str, label: str, errors: list[str]) -> list[dict[str, str]]:
        result: list[dict[str, str]] = []
        seen: set[str] = set()
        for index, row in enumerate(self._rows[platform], start=1):
            username = row.username()
            token = row.token()
            if not username:
                errors.append(f"{label} bot #{index}: enter a username or remove the row.")
                continue
            key = username.lower()
            if key in seen:
                errors.append(f"{label} bot #{index}: duplicate username “{username}”.")
                continue
            seen.add(key)
            if not token and not row.has_token:
                errors.append(f"{label} bot #{index}: enter a bot token.")
            result.append({"username": username, "label": row.merge_label, "token": token})
        return result

    def _collect_payload(self) -> tuple[dict[str, Any] | None, str]:
        errors: list[str] = []
        dc_id = self.dc_channel_edit.text().strip()
        tg_id = self.tg_chat_edit.text().strip()
        if dc_id and not re.fullmatch(r"\d+", dc_id):
            errors.append("Discord Channel ID must be numeric, for example 123456789012345678.")
        if tg_id and not re.fullmatch(r"-?\d+", tg_id):
            errors.append("Telegram Chat ID must be numeric, for example -1001234567890.")
        dc_bots = self._collect_bots("discord", "Discord", errors)
        tg_bots = self._collect_bots("telegram", "Telegram", errors)
        if errors:
            return None, "\n".join(errors[:6])
        payload = {
            "discord_channel_id": dc_id,
            "telegram_chat_id": tg_id,
            "discord_bots": dc_bots,
            "telegram_bots": tg_bots,
        }
        return payload, ""

    def _save_clicked(self) -> None:
        if self._busy:
            return
        payload, error = self._collect_payload()
        if error or payload is None:
            self.banner.show_message("error", "Check your settings", error)
            return
        self._pending_action = "save"
        self.saveRequested.emit(payload, None)

    def _lock_clicked(self) -> None:
        if self._busy or self._has_key:
            return
        errors: list[str] = []
        raw_name = self.key_name_edit.text().strip() if hasattr(self, "key_name_edit") else ""
        passphrase = self.key_pass_edit.text() if hasattr(self, "key_pass_edit") else ""
        confirm = self.key_confirm_edit.text() if hasattr(self, "key_confirm_edit") else ""
        try:
            normalized_name = normalize_key_name(raw_name)
        except ValueError as exc:
            normalized_name = ""
            errors.append(str(exc))
        try:
            validate_passphrase(passphrase)
        except ValueError as exc:
            errors.append(str(exc))
        if not errors and passphrase != confirm:
            errors.append("The passphrase and confirmation do not match.")
        payload, payload_error = self._collect_payload()
        if payload_error:
            errors.append(payload_error)
        if errors or payload is None:
            self.banner.show_message("error", "Check your encryption key", "\n".join(errors[:6]))
            return
        self._pending_action = "lock"
        self.saveRequested.emit(payload, (normalized_name, passphrase, confirm))

    def _test_clicked(self) -> None:
        if self._busy:
            return
        self._pending_action = "test"
        self.testRequested.emit()

    def _detect_clicked(self) -> None:
        if self._busy:
            return
        self.detect_btn.setEnabled(False)
        self.detect_btn.setText("Detecting…")
        self.discoverChatsRequested.emit()

    # ------------------------------------------------------------------ discovery
    def discover_finished(self, chats: list[dict[str, Any]]) -> None:
        self._update_detect_button()
        if not chats:
            self.banner.show_message(
                "info",
                "No chats found",
                "Send any message in your Telegram group from a member account, then click Auto-detect again. "
                "Telegram only shares the most recent update with bots.",
            )
            return
        menu = QMenu(self)
        for chat in chats:
            if not isinstance(chat, dict):
                continue
            chat_id = str(chat.get("chat_id") or "")
            if not chat_id:
                continue
            title = str(chat.get("title") or chat_id)
            ctype = str(chat.get("type") or "")
            action = menu.addAction(f"{title}   ·   {chat_id}" + (f"   ·   {ctype}" if ctype else ""))
            action.triggered.connect(lambda checked=False, item=dict(chat): self._select_chat(item))
        if menu.isEmpty():
            self.banner.show_message("info", "No chats found", "Telegram returned chats without usable IDs. Try again after sending a group message.")
            return
        self._discover_menu = menu
        pos = self.detect_btn.mapToGlobal(QPoint(0, self.detect_btn.height() + 4))
        menu.exec(pos)

    def discover_failed(self, message: str, cancelled: bool) -> None:
        self._update_detect_button()
        if cancelled:
            self.banner.show_message("info", "Chat detection cancelled", message or "")
        else:
            self.banner.show_message(
                "warning",
                "Could not detect chats",
                message or "Add Telegram bots, save your settings, and make sure Telegram is connected.",
            )

    def _select_chat(self, chat: dict[str, Any]) -> None:
        chat_id = str(chat.get("chat_id") or "").strip()
        if not chat_id:
            return
        self.tg_chat_edit.setText(chat_id)
        title = str(chat.get("title") or chat_id)
        self.banner.show_message("info", "Telegram chat selected", f"{title} ({chat_id}) — click Save changes to apply it.")
