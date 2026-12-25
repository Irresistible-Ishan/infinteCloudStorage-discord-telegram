from __future__ import annotations

APP_NAME = "OrbitVault"
APP_VERSION = "1.0.0"

# Final encrypted packet ceiling. 20,000,000 bytes stays under Telegram's
# 20 MiB Bot API download limit and Discord's 20 MiB default bot upload limit.
TARGET_PACKET_SIZE = 20_000_000
# Fallback ceiling when Discord reports an upload limit below TARGET_PACKET_SIZE
# (for example a 10 MiB server); packets must stay identical on both mirrors.
DISCORD_FREE_PACKET_SIZE = 9_500_000

ENCRYPTION_METHOD = "aes-256-gcm"
PACKET_EXT = ".ovp"
PACKET_SUFFIX = PACKET_EXT
ENC_OVERHEAD = 12 + 16  # AES-GCM nonce + tag
MANIFEST_PREFIX = "ORBITVAULT_MANIFEST_"
MANIFEST_EXT = ".ovmanifest"
MANIFEST_VERSION = 1
PACKET_CAPTION_HEADER = "ORBITVAULT PACKET v1"
RESET_MARKER = "ORBITVAULT_KEY_RESET"
RESET_HEADER = "ORBITVAULT_KEY_RESET"

TELEGRAM_MAX_MESSAGES = 20
TELEGRAM_WINDOW_SECONDS = 60.0
TELEGRAM_MIN_INTERVAL = 1.05

DISCORD_MAX_MESSAGES = 5
DISCORD_WINDOW_SECONDS = 5.0
DISCORD_MIN_INTERVAL = 1.10

MIN_PASSPHRASE_LENGTH = 8
MAX_KEY_NAME_LENGTH = 32
MAX_PACKET_BASE_LENGTH = 80

IMAGE_EXTS = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "ico", "tif", "tiff"}
