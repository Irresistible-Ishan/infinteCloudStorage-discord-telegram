from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config import AppConfig
from ..host import EngineHost
from ..packets import format_size
from .backup_page import BackupPage
from .dialogs import ResetKeyDialog, enable_dark_title_bar
from .settings_page import SettingsPage
from .sync_page import SyncPage
from .theme import (
    AMBER,
    DIM,
    GREEN,
    MUTED,
    RED,
    OrbitLogo,
    app_icon,
    dot_label,
    make_icon,
    make_pixmap,
    set_dot,
    ui_font,
)
from .vault_page import VaultPage

log = logging.getLogger("orbitvault.ui")

NAV_ITEMS: list[tuple[str, str, str]] = [
    ("backup", "Backup", "backup"),
    ("vault", "Vault", "vault"),
    ("sync", "Sync", "sync"),
    ("settings", "Settings", "settings"),
]


class MainWindow(QMainWindow):
    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.host = EngineHost(config)
        self._active_kind: str | None = None
        self._platforms: dict[str, dict[str, Any]] = {}
        self._connecting = False
        self._scan_reason = ""
        self._loading_entity_id: str | None = None
        self._settings_pending: str | None = None
        self._reset_dialog: ResetKeyDialog | None = None
        self._closing = False
        self._startup_done = False
        self._current_page = "backup"
        self._tg_enabled = False
        self._dc_enabled = False
        self._can_use = False
        self._setup_reason = ""
        self._dwm_applied = False

        self.setWindowTitle("OrbitVault")
        self.setWindowIcon(app_icon())
        self._size_window()

        central = QWidget()
        central.setObjectName("Root")
        central.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        central.setStyleSheet("QWidget#Root { background-color: #050608; }")
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_sidebar())

        self.stack = QStackedWidget()
        self.pages: dict[str, QWidget] = {
            "backup": BackupPage(),
            "vault": VaultPage(),
            "sync": SyncPage(),
            "settings": SettingsPage(),
        }
        self._page_index: dict[str, int] = {}
        for key, _title, _icon in NAV_ITEMS:
            self._page_index[key] = self.stack.addWidget(self.pages[key])
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.backup: BackupPage = self.pages["backup"]  # type: ignore[assignment]
        self.vault: VaultPage = self.pages["vault"]  # type: ignore[assignment]
        self.sync: SyncPage = self.pages["sync"]  # type: ignore[assignment]
        self.settings: SettingsPage = self.pages["settings"]  # type: ignore[assignment]

        self._add_setup_cta()
        self._wire_signals()

        self._apply_config_state()
        self._navigate("backup")

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        QTimer.singleShot(0, self._startup)

    # ------------------------------------------------------------------ layout
    def _size_window(self) -> None:
        screen = QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else None
        if avail is not None and avail.width() > 0 and avail.height() > 0:
            width = min(1280, max(980, avail.width() - 80))
            height = min(840, max(640, avail.height() - 80))
        else:
            width, height = 1280, 840
        self.resize(width, height)
        self.setMinimumSize(min(1080, width), min(700, height))

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("Sidebar")
        sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        sidebar.setFixedWidth(234)
        col = QVBoxLayout(sidebar)
        col.setContentsMargins(16, 20, 16, 16)
        col.setSpacing(0)

        brand = QHBoxLayout()
        brand.setContentsMargins(2, 0, 0, 0)
        brand.setSpacing(11)
        brand.addWidget(OrbitLogo(38))
        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(1)
        title = QLabel("OrbitVault")
        title.setObjectName("BrandTitle")
        title.setFont(ui_font(16, 700))
        sub = QLabel("ENCRYPTED MIRROR")
        sub.setObjectName("BrandSub")
        sub.setFont(ui_font(9, 700, 1.0))
        brand_text.addWidget(title)
        brand_text.addWidget(sub)
        brand.addLayout(brand_text, 1)
        col.addLayout(brand)
        col.addSpacing(30)

        nav_label = QLabel("WORKSPACE")
        nav_label.setObjectName("NavSection")
        nav_label.setFont(ui_font(10, 700, 1.0))
        nav_label.setContentsMargins(4, 0, 0, 0)
        col.addWidget(nav_label)
        col.addSpacing(8)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[str, tuple[QPushButton, str]] = {}
        for key, text, icon_name in NAV_ITEMS:
            btn = QPushButton(text)
            btn.setObjectName("NavButton")
            btn.setCheckable(True)
            btn.setAutoExclusive(False)
            btn.setFixedHeight(42)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setIcon(make_icon(icon_name, MUTED, 18))
            btn.setIconSize(QSize(18, 18))
            btn.clicked.connect(lambda checked=False, name=key: self._navigate(name))
            self.nav_group.addButton(btn)
            self.nav_buttons[key] = (btn, icon_name)
            col.addWidget(btn)
            col.addSpacing(4)

        col.addStretch(1)

        sec_label = QLabel("ON THIS PC")
        sec_label.setObjectName("NavSection")
        sec_label.setFont(ui_font(10, 700, 1.0))
        sec_label.setContentsMargins(4, 0, 0, 0)
        col.addWidget(sec_label)
        col.addSpacing(8)
        sec_row = QHBoxLayout()
        sec_row.setContentsMargins(4, 0, 4, 0)
        sec_row.setSpacing(7)
        lock_icon = QLabel()
        lock_icon.setFixedSize(14, 14)
        lock_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lock_icon.setPixmap(make_pixmap("lock", DIM, 13))
        sec_text = QLabel("AES-256-GCM · local key")
        sec_text.setObjectName("SidebarMeta")
        sec_text.setFont(ui_font(11, 500))
        sec_row.addWidget(lock_icon)
        sec_row.addWidget(sec_text)
        sec_row.addStretch(1)
        col.addLayout(sec_row)
        col.addSpacing(14)

        card = QFrame()
        card.setObjectName("SidebarCard")
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        card_col = QVBoxLayout(card)
        card_col.setContentsMargins(12, 11, 12, 11)
        card_col.setSpacing(7)

        card_head = QLabel("CHANNELS")
        card_head.setObjectName("NavSection")
        card_head.setFont(ui_font(10, 700, 1.0))
        card_col.addWidget(card_head)

        self._platform_rows: dict[str, tuple[QLabel, QLabel]] = {}
        for platform, label in (("telegram", "Telegram"), ("discord", "Discord")):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(7)
            dot = dot_label(DIM, 7)
            name = QLabel(label)
            name.setObjectName("SidebarMeta")
            name.setFont(ui_font(12, 500))
            name.setStyleSheet("color: #B4BCC9; background: transparent;")
            state = QLabel("Not configured")
            state.setFont(ui_font(11, 600))
            state.setStyleSheet(f"color: {DIM}; background: transparent;")
            row.addWidget(dot)
            row.addWidget(name)
            row.addStretch(1)
            row.addWidget(state)
            card_col.addLayout(row)
            self._platform_rows[platform] = (dot, state)

        divider = QFrame()
        divider.setFixedHeight(1)
        divider.setStyleSheet("background-color: #181C24; border: none;")
        card_col.addSpacing(2)
        card_col.addWidget(divider)
        card_col.addSpacing(2)

        key_row = QHBoxLayout()
        key_row.setContentsMargins(0, 0, 0, 0)
        key_row.setSpacing(7)
        key_icon = QLabel()
        key_icon.setFixedSize(14, 14)
        key_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        key_icon.setPixmap(make_pixmap("key", DIM, 13))
        self.sidebar_key_lbl = QLabel("No encryption key set")
        self.sidebar_key_lbl.setObjectName("SidebarMeta")
        self.sidebar_key_lbl.setFont(ui_font(11, 500))
        self.sidebar_key_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        key_row.addWidget(key_icon)
        key_row.addWidget(self.sidebar_key_lbl, 1)
        card_col.addLayout(key_row)
        col.addWidget(card)
        col.addSpacing(10)

        version = QLabel(f"v{__version__} · Local desktop vault")
        version.setObjectName("SidebarMeta")
        version.setFont(ui_font(10, 500))
        version.setStyleSheet("color: #444C5A; background: transparent;")
        version.setContentsMargins(4, 0, 0, 0)
        col.addWidget(version)
        return sidebar

    def _add_setup_cta(self) -> None:
        self.open_settings_btn = QPushButton("Open Settings")
        self.open_settings_btn.setObjectName("Secondary")
        self.open_settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_settings_btn.clicked.connect(lambda: self._navigate("settings"))
        layout = self.backup.setup_banner.layout()
        if layout is not None:
            layout.insertWidget(2, self.open_settings_btn, 0, Qt.AlignmentFlag.AlignVCenter)

    # ------------------------------------------------------------------ wiring
    def _wire_signals(self) -> None:
        self.host.engineEvent.connect(self._on_engine_event)
        self.host.started.connect(self._on_started)
        self.host.finished.connect(self._on_finished)
        self.host.failed.connect(self._on_failed)

        self.backup.startRequested.connect(self._on_backup_requested)
        self.backup.resumeRequested.connect(self._on_resume_requested)
        self.backup.cancelRequested.connect(lambda: self._cancel_kind("backup"))

        self.vault.rescanRequested.connect(self._on_rescan_requested)
        self.vault.cancelRequested.connect(lambda: self._cancel_kind("load"))
        self.vault.loadRequested.connect(self._on_load_requested)
        self.vault.navigateRequested.connect(self._navigate)

        self.sync.rescanRequested.connect(self._on_rescan_requested)
        self.sync.resyncRequested.connect(self._on_resync_requested)
        self.sync.cancelRequested.connect(lambda: self._cancel_kind("resync"))
        self.sync.navigateRequested.connect(self._navigate)

        self.settings.saveRequested.connect(self._on_save_requested)
        self.settings.testRequested.connect(self._on_test_requested)
        self.settings.discoverChatsRequested.connect(self._on_discover_requested)
        self.settings.resetKeyRequested.connect(self._on_reset_key_requested)

    # ------------------------------------------------------------------ navigation
    def _navigate(self, name: str) -> None:
        if name not in self.pages:
            return
        self._current_page = name
        self.stack.setCurrentIndex(self._page_index[name])
        for key, (btn, icon_name) in self.nav_buttons.items():
            active = key == name
            btn.setChecked(active)
            btn.setIcon(make_icon(icon_name, "#FFFFFF" if active else MUTED, 18))

    # ------------------------------------------------------------------ config / sidebar
    @staticmethod
    def _config_flags(cfg: AppConfig) -> tuple[bool, bool, bool, str]:
        tg_enabled = bool(cfg.telegram_bots and cfg.telegram_chat_id.strip())
        dc_enabled = bool(cfg.discord_bots and cfg.discord_channel_id.strip())
        can_use = bool(cfg.has_key and (tg_enabled or dc_enabled))
        if not cfg.has_key:
            reason = (
                "Set and lock an encryption key in Settings, then add at least one channel and bot "
                "to start backing up."
            )
        elif not (tg_enabled or dc_enabled):
            reason = (
                "Add a Telegram group or Discord channel with at least one bot in Settings to start "
                "backing up."
            )
        else:
            reason = ""
        return tg_enabled, dc_enabled, can_use, reason

    def _apply_config_state(self) -> None:
        cfg = self.host.config
        public = cfg.public()
        tg_enabled, dc_enabled, can_use, reason = self._config_flags(cfg)
        self._tg_enabled = tg_enabled
        self._dc_enabled = dc_enabled
        self._can_use = can_use
        self._setup_reason = reason

        key_name = str(public.get("key_name") or "")
        fingerprint = str(public.get("key_fingerprint") or "")

        self.settings.apply_config(public)

        self.backup.set_key_info(key_name, fingerprint)
        self.backup.set_configured(tg_enabled, dc_enabled)
        self.backup.set_setup_state(can_use, reason)
        try:
            resume_info = self.host.engine.get_resume_info()
        except Exception:  # noqa: BLE001
            resume_info = None
        self.backup.set_resume_info(resume_info)

        self.vault.set_key_info(key_name, fingerprint)
        self.vault.set_configured(tg_enabled, dc_enabled)
        self.vault.set_setup_state(can_use, reason)

        self.sync.set_configured(tg_enabled, dc_enabled)
        self.sync.set_setup_state(can_use, reason)

        self._update_sidebar_key(key_name, fingerprint)
        self._refresh_sidebar_platforms()

    def _update_sidebar_key(self, key_name: str, fingerprint: str) -> None:
        if key_name:
            shown = f"Key · {key_name}"
            full = f"{key_name} · {fingerprint}" if fingerprint else key_name
        else:
            shown = "No encryption key set"
            full = "No encryption key set"
        metrics = self.sidebar_key_lbl.fontMetrics()
        elided = metrics.elidedText(shown, Qt.TextElideMode.ElideRight, 152)
        self.sidebar_key_lbl.setText(elided)
        self.sidebar_key_lbl.setToolTip(full)

    def _refresh_sidebar_platforms(self) -> None:
        for platform, (dot, state) in self._platform_rows.items():
            enabled = self._tg_enabled if platform == "telegram" else self._dc_enabled
            if not enabled:
                color, text, tip = DIM, "Not configured", "Add bots and a destination in Settings"
            elif self._connecting:
                color, text, tip = AMBER, "Connecting…", "Connecting bots"
            else:
                view = self._platforms.get(platform) or {}
                role = str(view.get("role") or "")
                healthy = int(view.get("healthy") or 0)
                total = int(view.get("total") or 0)
                err = str(view.get("error") or "")
                if role == "parallel" and healthy > 0:
                    color, text = GREEN, "Connected"
                    tip = f"{healthy} of {total} bot{'s' if total != 1 else ''} healthy · uploading in parallel"
                    active = int(view.get("active") or 0)
                    if active:
                        tip += f" · {active} uploading now"
                elif role == "error":
                    color, text, tip = RED, "Unavailable", err or "Connection failed"
                elif role == "offline" or (role == "parallel" and total > 0):
                    color, text, tip = AMBER, "No healthy bots", err or "Bots are offline or cooling down"
                else:
                    color, text, tip = DIM, "Not connected", err or "Not connected yet"
            set_dot(dot, color)
            state.setText(text)
            state.setStyleSheet(f"color: {color}; background: transparent;")
            dot.setToolTip(tip)
            state.setToolTip(tip)

    def _apply_platform_status(self, platforms: dict[str, dict[str, Any]]) -> None:
        self._platforms = dict(platforms)
        self.backup.set_platform_roles(platforms)
        self.vault.set_platform_roles(platforms)
        self.sync.set_platform_roles(platforms)
        self._refresh_sidebar_platforms()

    def _apply_connection(self, connection: Any) -> None:
        self._connecting = False
        if isinstance(connection, dict) and isinstance(connection.get("platforms"), dict):
            self._apply_platform_status(connection["platforms"])
            return
        self._refresh_sidebar_platforms()

    @staticmethod
    def _connection_issue_lines(connection: Any) -> list[str]:
        issues: list[str] = []
        if not isinstance(connection, dict):
            return issues
        for platform, label in (("telegram", "Telegram"), ("discord", "Discord")):
            info = connection.get(platform)
            if not isinstance(info, dict) or not info.get("enabled"):
                continue
            if not info.get("connected"):
                issues.append(f"{label}: {info.get('error') or 'not connected'}")
            else:
                for warning in info.get("warnings") or []:
                    issues.append(f"{label}: {warning}")
        return issues

    # ------------------------------------------------------------------ startup / timer
    def _startup(self) -> None:
        if self._startup_done or self._closing:
            return
        self._startup_done = True
        self._connecting = True
        self._refresh_sidebar_platforms()
        if not self.host.connect():
            self._connecting = False
            self._refresh_sidebar_platforms()
            self.backup.result_banner.show_message(
                "error", "Startup connection failed", "Another operation was already in progress."
            )

    def _tick(self) -> None:
        if self._closing:
            return
        try:
            self.host.refresh_runtime()
        except Exception:  # noqa: BLE001
            log.debug("Runtime refresh failed", exc_info=True)

    # ------------------------------------------------------------------ host lifecycle
    def _on_started(self, kind: str) -> None:
        self._active_kind = kind
        if kind in ("connect", "save"):
            self._connecting = True
            self._refresh_sidebar_platforms()
        self.settings.set_busy("backup" if kind == "resume" else kind)

    def _on_finished(self, kind: str, result: Any) -> None:
        self._active_kind = None
        self.settings.set_busy(None)
        data = result if isinstance(result, dict) else {}
        if kind == "connect":
            self._handle_connect_finished(data)
        elif kind == "scan":
            self._handle_scan_finished(data)
        elif kind in ("backup", "resume"):
            self._handle_backup_finished(data)
        elif kind == "load":
            self._handle_load_finished(data)
        elif kind == "resync":
            self._handle_resync_finished(data)
        elif kind == "test":
            self._handle_test_finished(data)
        elif kind == "discover":
            self.settings.discover_finished(list(result or []))
        elif kind in ("save", "lock_key"):
            self._handle_save_finished(data, kind)
        elif kind == "reset_key":
            self._handle_reset_finished(data)

    def _on_failed(self, kind: str, message: str, cancelled: bool, details: Any = None) -> None:
        self._active_kind = None
        self.settings.set_busy(None)
        if kind == "connect":
            self._connecting = False
            self._refresh_sidebar_platforms()
            self.backup.result_banner.show_message(
                "warning" if cancelled else "error",
                "Connection failed",
                message or "OrbitVault could not connect to the channels. Check Settings.",
            )
        elif kind == "scan":
            reason = self._scan_reason
            self._scan_reason = ""
            self.vault.scan_failed(message, cancelled)
            self.sync.scan_failed(message, cancelled)
            if reason == "startup":
                self.backup.result_banner.show_message(
                    "warning",
                    "Vault scan failed",
                    (message or "The vault index could not be read.") + " You can still start a backup.",
                )
        elif kind in ("backup", "resume"):
            info = details if isinstance(details, dict) else None
            if info is None:
                try:
                    info = self.host.engine.get_resume_info()
                except Exception:  # noqa: BLE001
                    info = None
            self.backup.finish_failed(message, cancelled, info)
        elif kind == "load":
            entity_id = self._loading_entity_id or self.vault.loading_id or ""
            self._loading_entity_id = None
            self.vault.load_failed(entity_id, message, cancelled)
        elif kind == "resync":
            self.sync.resync_failed(message, cancelled)
            self._maybe_background_scan("post_resync")
        elif kind == "test":
            self.settings.banner.show_message(
                "warning" if cancelled else "error",
                "Connection test cancelled" if cancelled else "Connection test failed",
                message or "The saved bots could not be tested.",
            )
        elif kind == "discover":
            self.settings.discover_failed(message, cancelled)
        elif kind in ("save", "lock_key"):
            self._settings_pending = None
            if kind == "save":
                self._connecting = False
                self._refresh_sidebar_platforms()
            self.settings.banner.show_message(
                "warning" if cancelled else "error",
                "Settings not saved" if kind == "save" else "Encryption key not locked",
                message or ("The operation was cancelled." if cancelled else "The settings could not be saved."),
            )
        elif kind == "reset_key":
            self._handle_reset_failed(message, cancelled)

    # ------------------------------------------------------------------ connect
    def _handle_connect_finished(self, connection: dict[str, Any]) -> None:
        self._apply_connection(connection)
        cfg = self.host.config
        if cfg.is_configured:
            self._begin_scan("startup", show_progress=True)
            return
        issues = self._connection_issue_lines(connection)
        if issues:
            self.backup.result_banner.show_message("warning", "Channels need attention", "\n".join(issues))
        fresh = not (cfg.has_key or cfg.has_bots or cfg.telegram_chat_id.strip() or cfg.discord_channel_id.strip())
        if fresh:
            self._navigate("settings")

    # ------------------------------------------------------------------ scan
    def _begin_scan(self, reason: str, show_progress: bool | None = None) -> bool:
        cfg = self.host.config
        _tg, _dc, can_use, setup_reason = self._config_flags(cfg)
        if not can_use:
            if reason == "user":
                msg = setup_reason or "Set and lock an encryption key and add a storage channel in Settings first."
                self.vault.scan_failed(msg, False)
                self.sync.scan_failed(msg, False)
            return False
        if self.host.busy:
            if reason == "user":
                msg = "Another operation is in progress. Try again when it finishes."
                self.vault.banner.show_message("info", "Scan not started", msg)
                self.sync.banner.show_message("info", "Scan not started", msg)
            return False
        show = reason in ("startup", "user") if show_progress is None else show_progress
        title = "Scanning vault" if reason in ("startup", "user") else "Refreshing vault"
        self._scan_reason = reason
        self.vault.begin_scan(show, title)
        self.sync.begin_scan(show, title)
        if not self.host.scan():
            self._scan_reason = ""
            msg = "Another operation is in progress. Try again when it finishes."
            self.vault.scan_failed(msg, False)
            self.sync.scan_failed(msg, False)
            return False
        return True

    def _maybe_background_scan(self, reason: str) -> bool:
        if self._closing or self.host.busy:
            return False
        _tg, _dc, can_use, _reason = self._config_flags(self.host.config)
        if not can_use:
            return False
        return self._begin_scan(reason, show_progress=False)

    def _on_rescan_requested(self) -> None:
        self._begin_scan("user", show_progress=True)

    def _handle_scan_finished(self, result: dict[str, Any]) -> None:
        self._scan_reason = ""
        self.vault.finish_scan(result)
        self.sync.finish_scan(result)

    # ------------------------------------------------------------------ backup
    def _on_backup_requested(self, path: str, mode: str) -> None:
        if self.host.busy:
            self.backup.result_banner.show_message(
                "warning",
                "Backup not started",
                "Another operation is in progress. Wait for it to finish, then start the backup again.",
            )
            return
        _tg, _dc, can_use, reason = self._config_flags(self.host.config)
        if not can_use:
            self.backup.result_banner.show_message("warning", "Setup needed", reason)
            return
        self.backup.begin_backup()
        if not self.host.backup([path], mode):
            self.backup.finish_failed("Another operation is in progress. Try again when it finishes.", False)

    def _on_resume_requested(self) -> None:
        if self.host.busy:
            self.backup.result_banner.show_message(
                "warning",
                "Resume not started",
                "Another operation is in progress. Wait for it to finish, then try again.",
            )
            return
        _tg, _dc, can_use, reason = self._config_flags(self.host.config)
        if not can_use:
            self.backup.result_banner.show_message("warning", "Setup needed", reason)
            return
        self.backup.begin_resume()
        if not self.host.resume_backup():
            self.backup.finish_failed(
                "Another operation is in progress. Try again when it finishes.",
                False,
                self.backup.current_resume_info(),
            )

    def _handle_backup_finished(self, result: dict[str, Any]) -> None:
        self.backup.finish_success(result)
        self._maybe_background_scan("post_backup")

    # ------------------------------------------------------------------ load
    def _on_load_requested(self, entity_id: str) -> None:
        if self.host.busy:
            self.vault.banner.show_message(
                "warning",
                "Load not started",
                "Another operation is in progress. Wait for it to finish, then try again.",
            )
            return
        _tg, _dc, can_use, reason = self._config_flags(self.host.config)
        if not can_use:
            self.vault.banner.show_message("warning", "Setup needed", reason)
            return
        display_name = entity_id
        for item in self.vault.items:
            if str(item.get("entity_id") or "") == entity_id:
                display_name = str(item.get("display_name") or entity_id)
                break
        self._loading_entity_id = entity_id
        self.vault.begin_load(entity_id, display_name)
        if not self.host.load(entity_id):
            self._loading_entity_id = None
            self.vault.load_failed(entity_id, "Another operation is in progress. Try again when it finishes.", False)

    def _handle_load_finished(self, result: dict[str, Any]) -> None:
        entity_id = str(result.get("entity_id") or self._loading_entity_id or "")
        self._loading_entity_id = None
        self.vault.load_finished(entity_id, result)

    # ------------------------------------------------------------------ resync
    def _on_resync_requested(self) -> None:
        if self.host.busy:
            self.sync.banner.show_message(
                "warning",
                "Resync not started",
                "Another operation is in progress. Wait for it to finish, then try again.",
            )
            return
        _tg, _dc, can_use, reason = self._config_flags(self.host.config)
        if not can_use:
            self.sync.banner.show_message("warning", "Setup needed", reason)
            return
        report = self.sync.report or {}
        if not report.get("resync_allowed") or not report.get("has_differences"):
            self.sync.banner.show_message(
                "info",
                "Nothing to resync",
                "Both mirrors already match, or a channel is unavailable. Rescan to refresh the comparison.",
            )
            return
        self.sync.begin_resync()
        if not self.host.resync():
            self.sync.resync_failed("Another operation is in progress. Try again when it finishes.", False)

    def _handle_resync_finished(self, result: dict[str, Any]) -> None:
        self.sync.finish_resync(result)
        self._maybe_background_scan("post_resync")

    # ------------------------------------------------------------------ settings actions
    def _on_test_requested(self) -> None:
        if self.host.busy:
            self.settings.banner.show_message(
                "warning", "Test not started", "Another operation is in progress. Try again when it finishes."
            )
            return
        self.settings.banner.hide_banner()
        if not self.host.test_connections():
            self.settings.banner.show_message(
                "warning", "Test not started", "Another operation is in progress. Try again when it finishes."
            )

    def _handle_test_finished(self, result: dict[str, Any]) -> None:
        lines: list[str] = []
        issues: list[str] = []
        any_enabled = False
        for platform, label in (("telegram", "Telegram"), ("discord", "Discord")):
            enabled = self._tg_enabled if platform == "telegram" else self._dc_enabled
            info = result.get(platform) or {}
            if not isinstance(info, dict):
                info = {}
            if not enabled:
                lines.append(f"{label}: not configured")
                continue
            any_enabled = True
            warnings = [str(w) for w in (info.get("warnings") or []) if str(w)]
            if not info.get("connected"):
                error = str(info.get("error") or "not connected")
                lines.append(f"{label}: {error}")
                issues.append(f"{label}: {error}")
            else:
                if platform == "telegram":
                    chat = info.get("chat")
                    chat_error = info.get("chat_error")
                    if isinstance(chat, dict):
                        chat_name = chat.get("title") or chat.get("id") or "group"
                        lines.append(f"{label}: connected to {chat_name} ({chat.get('id', '—')})")
                    elif chat_error:
                        text = f"connected, but the chat check failed — {chat_error}"
                        lines.append(f"{label}: {text}")
                        issues.append(f"{label}: {text}")
                    else:
                        lines.append(f"{label}: connected")
                else:
                    channel = info.get("channel")
                    channel_error = info.get("channel_error")
                    if isinstance(channel, dict):
                        channel_name = f"#{channel.get('name') or channel.get('id') or 'channel'}"
                        extra = ""
                        guild_name = str(channel.get("guild_name") or "").strip()
                        if guild_name:
                            extra += f" in {guild_name}"
                        limit = channel.get("filesize_limit")
                        if limit:
                            extra += f" · upload limit {format_size(int(limit))}"
                        lines.append(f"{label}: connected to {channel_name}{extra}")
                    elif channel_error:
                        text = f"connected, but the channel check failed — {channel_error}"
                        lines.append(f"{label}: {text}")
                        issues.append(f"{label}: {text}")
                    else:
                        lines.append(f"{label}: connected")
            for warning in warnings:
                lines.append(f"  · {warning}")
                issues.append(f"{label}: {warning}")
        if not any_enabled:
            self.settings.banner.show_message(
                "warning",
                "No channels configured yet",
                "Add at least one bot and destination in Settings, save, then test again.",
            )
            return
        if issues:
            self.settings.banner.show_message("warning", "Connections need attention", "\n".join(lines))
        else:
            self.settings.banner.show_message("success", "Connections healthy", "\n".join(lines))

    def _on_discover_requested(self) -> None:
        if self.host.busy:
            self.settings.set_busy(None)
            self.settings.banner.show_message(
                "warning", "Auto-detect not started", "Another operation is in progress. Try again when it finishes."
            )
            return
        self.settings.banner.hide_banner()
        if not self.host.discover_chats():
            self.settings.set_busy(None)
            self.settings.banner.show_message(
                "warning", "Auto-detect not started", "Another operation is in progress. Try again when it finishes."
            )

    def _on_save_requested(self, payload: dict[str, Any], lock_key: object) -> None:
        if self.host.busy:
            self.settings.set_busy(None)
            self.settings.banner.show_message(
                "warning", "Settings not saved", "Another operation is in progress. Try again when it finishes."
            )
            return
        self._settings_pending = "lock" if lock_key is not None else "save"
        self.settings.banner.hide_banner()
        if not self.host.save_settings(payload, lock_key):  # type: ignore[arg-type]
            self._settings_pending = None
            self.settings.set_busy(None)
            self.settings.banner.show_message(
                "warning", "Settings not saved", "Another operation is in progress. Try again when it finishes."
            )

    def _handle_save_finished(self, result: dict[str, Any], kind: str) -> None:
        action = "lock" if kind == "lock_key" else (self._settings_pending or "save")
        self._settings_pending = None
        self._connecting = False
        cfg = self.host.config
        self._apply_config_state()
        connection = result.get("connection")
        if isinstance(connection, dict) and connection:
            self._apply_connection(connection)
        issues = self._connection_issue_lines(connection) if isinstance(connection, dict) else []
        if action == "lock":
            title = "Encryption key locked"
            text = f"Key {cfg.key_name} · {cfg.key_fingerprint} is now active. "
            if issues:
                kind_name = "warning"
                title = "Key locked — some channels need attention"
                text += "Settings were saved.\n" + "\n".join(issues)
            else:
                kind_name = "success"
                if self._can_use:
                    text += "Your channels are ready. You can start backing up."
                else:
                    text += "Add at least one channel and bot above to start backing up."
        else:
            if issues:
                kind_name = "warning"
                title = "Saved, but some channels need attention"
                text = "Settings were saved.\n" + "\n".join(issues)
            else:
                kind_name = "success"
                title = "Settings saved"
                text = "Bots and channels updated. OrbitVault reconnected with the saved configuration."
        self.settings.banner.show_message(kind_name, title, text)
        self._maybe_background_scan("post_save")

    # ------------------------------------------------------------------ key reset
    def _on_reset_key_requested(self) -> None:
        if self.host.busy:
            self.settings.banner.show_message(
                "warning", "Cannot reset key now", "Wait for the current operation to finish, then try again."
            )
            return
        cfg = self.host.config
        if not cfg.has_key:
            self.settings.banner.show_message("info", "No active key", "There is no encryption key to reset.")
            return
        dialog = ResetKeyDialog(cfg.key_name, cfg.key_fingerprint, self)
        dialog.resetRequested.connect(self._on_reset_requested)
        self._reset_dialog = dialog
        dialog.exec()
        self._reset_dialog = None

    def _on_reset_requested(self, key_name: str, passphrase: str, confirm: str) -> None:
        if self.host.busy:
            if self._reset_dialog is not None:
                self._reset_dialog.show_error("Another operation is in progress. Try again when it finishes.")
            return
        if not self.host.reset_key(key_name, passphrase, confirm):
            if self._reset_dialog is not None:
                self._reset_dialog.show_error("Another operation is in progress. Try again when it finishes.")

    def _handle_reset_finished(self, result: dict[str, Any]) -> None:
        dialog = self._reset_dialog
        self._connecting = False
        cfg = self.host.config
        reset = result.get("reset") if isinstance(result.get("reset"), dict) else {}
        connection = result.get("connection")

        self.vault.reset_for_new_key()
        self.sync.reset_for_new_key()
        self.backup.result_banner.hide_banner()
        self.backup.progress.set_cancel_visible(False)
        self.backup.progress.set_title("Mirror progress")
        self.backup.progress.reset("Ready when you are", status="")

        self._apply_config_state()
        if isinstance(connection, dict) and connection:
            self._apply_connection(connection)

        posted = [str(p) for p in (reset.get("platforms") or [])]
        if posted:
            names = " and ".join("Telegram" if p == "telegram" else "Discord" for p in posted)
            notice_line = f"Reset notice posted to {names}."
        else:
            notice_line = "Reset notice posted to your channels."
        pieces = [notice_line]
        if cfg.has_key:
            pieces.append(f"New key: {cfg.key_name} · {cfg.key_fingerprint}.")
        pieces.append(
            "Existing backups were forgotten and cannot be listed or loaded with the new key. Future backups start fresh."
        )
        self.settings.banner.show_message("warning", "Encryption key reset", " ".join(pieces))
        if dialog is not None:
            dialog.finish_success()
        self._maybe_background_scan("post_reset")

    def _handle_reset_failed(self, message: str, cancelled: bool) -> None:
        self._connecting = False
        self._refresh_sidebar_platforms()
        dialog = self._reset_dialog
        if dialog is not None:
            dialog.show_error(message or ("Reset cancelled." if cancelled else "The encryption key could not be reset."))

    # ------------------------------------------------------------------ cancel / events
    def _cancel_kind(self, kind: str) -> None:
        busy = self.host.busy_kind
        if busy == kind or (kind == "backup" and busy == "resume"):
            self.host.cancel()

    def _on_engine_event(self, event: Any) -> None:
        if not isinstance(event, dict) or self._closing:
            return
        etype = event.get("type")
        if etype == "progress":
            stage = str(event.get("stage") or "")
            if stage == "backup":
                self.backup.on_progress(event)
            elif stage == "scan":
                self.vault.on_progress(event)
                self.sync.on_progress(event)
            elif stage == "load":
                self.vault.on_progress(event)
            elif stage == "resync":
                self.sync.on_progress(event)
        elif etype == "platform_status":
            platforms = event.get("platforms")
            if isinstance(platforms, dict):
                self._apply_platform_status(platforms)
        elif etype == "bots":
            bots = event.get("bots")
            if isinstance(bots, list):
                self.backup.update_bots(bots)

    # ------------------------------------------------------------------ window events
    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._dwm_applied:
            self._dwm_applied = True
            enable_dark_title_bar(self)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._closing:
            event.accept()
            return
        self._closing = True
        try:
            self._timer.stop()
        except Exception:  # noqa: BLE001
            pass
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.host.cancel()
            self.host.shutdown()
        finally:
            QApplication.restoreOverrideCursor()
        event.accept()
