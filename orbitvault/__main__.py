from __future__ import annotations

import ctypes
import logging
import os
import re
import sys
from logging.handlers import RotatingFileHandler

from . import __version__
from .config import AppConfig, ConfigError, default_data_dir, logs_dir

_TOKEN_RE = re.compile(r"(bot\d+:)[A-Za-z0-9_-]{10,}")


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        return _TOKEN_RE.sub(r"\1<redacted>", text)


def _configure_logging() -> None:
    try:
        directory = logs_dir(default_data_dir())
        path = directory / "orbitvault.log"
        handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        return
    formatter = _RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if os.environ.get("ORBITVAULT_LOG_STDERR"):
        stream = logging.StreamHandler()
        stream.setFormatter(formatter)
        root.addHandler(stream)
    for noisy in (
        "httpx",
        "httpcore",
        "telegram",
        "telegram.ext",
        "discord",
        "discord.client",
        "discord.http",
        "aiohttp",
        "asyncio",
    ):
        logging.getLogger(noisy).setLevel(logging.ERROR)


def _set_windows_app_id() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("OrbitVault.Desktop.1")
    except Exception:  # noqa: BLE001
        pass


def main(argv: list[str] | None = None) -> int:
    _set_windows_app_id()
    _configure_logging()
    log = logging.getLogger("orbitvault")

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication, QMessageBox

    from .ui.main_window import MainWindow
    from .ui.theme import app_icon, apply_theme

    try:
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    except Exception:  # noqa: BLE001
        pass

    app = QApplication(list(sys.argv if argv is None else argv))
    app.setApplicationName("OrbitVault")
    app.setApplicationDisplayName("OrbitVault")
    app.setOrganizationName("OrbitVault")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    apply_theme(app)

    try:
        config = AppConfig.load()
    except ConfigError as exc:
        log.exception("Could not load configuration")
        QMessageBox.critical(
            None,
            "OrbitVault could not start",
            f"{exc}\n\nCheck the configuration in the OrbitVault data folder and try again.",
        )
        return 1

    window = MainWindow(config)
    window.show()
    log.info("OrbitVault %s started", __version__)
    try:
        return int(app.exec())
    finally:
        log.info("OrbitVault closed")


if __name__ == "__main__":
    raise SystemExit(main())
