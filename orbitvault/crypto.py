from __future__ import annotations

import base64
import ctypes
import hashlib
import os
import re
import sys
import unicodedata
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .constants import (
    ENC_OVERHEAD,
    ENCRYPTION_METHOD,
    MAX_KEY_NAME_LENGTH,
    MIN_PASSPHRASE_LENGTH,
)

SALT_PREFIX = b"OrbitVault:v1:"
FP_PREFIX = b"orbitvault-fp-v1:"
SCRYPT_N = 32768
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 64 * 1024 * 1024


class CryptoError(Exception):
    pass


class DecryptionError(CryptoError):
    pass


class SecretError(Exception):
    pass


def normalize_key_name(raw: str) -> str:
    text = unicodedata.normalize("NFKC", (raw or "").strip())
    text = text.replace("_", "-").replace(" ", "-")
    text = re.sub(r"[^A-Za-z0-9-]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    if not text:
        raise ValueError("Key nickname must contain at least one letter or digit.")
    if len(text) > MAX_KEY_NAME_LENGTH:
        raise ValueError(f"Key nickname must be {MAX_KEY_NAME_LENGTH} characters or fewer.")
    return text


def validate_passphrase(passphrase: str) -> str:
    value = unicodedata.normalize("NFC", passphrase or "")
    if len(value) < MIN_PASSPHRASE_LENGTH:
        raise ValueError(f"Encryption key must be at least {MIN_PASSPHRASE_LENGTH} characters.")
    return value


def derive_key(passphrase: str, key_name: str) -> bytes:
    value = validate_passphrase(passphrase)
    salt = hashlib.sha256(SALT_PREFIX + key_name.encode("utf-8")).digest()
    return hashlib.scrypt(
        value.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        maxmem=SCRYPT_MAXMEM,
        dklen=32,
    )


def key_fingerprint(key_name: str, key: bytes) -> str:
    return hashlib.sha256(FP_PREFIX + key_name.encode("utf-8") + b"\x00" + key).hexdigest()[:12]


@dataclass
class VaultCrypto:
    key_name: str
    _key: bytes
    _aes: AESGCM
    fingerprint: str

    @classmethod
    def create(cls, key_name: str, passphrase: str) -> "VaultCrypto":
        normalized = normalize_key_name(key_name)
        value = validate_passphrase(passphrase)
        key = derive_key(value, normalized)
        return cls(
            key_name=normalized,
            _key=key,
            _aes=AESGCM(key),
            fingerprint=key_fingerprint(normalized, key),
        )

    @classmethod
    def from_stored(cls, key_name: str, passphrase: str, expected_fingerprint: str | None = None) -> "VaultCrypto":
        obj = cls.create(key_name, passphrase)
        if expected_fingerprint and obj.fingerprint != expected_fingerprint:
            raise CryptoError("Stored key fingerprint does not match the stored passphrase.")
        return obj

    def encrypt_bytes(self, plaintext: bytes) -> bytes:
        nonce = os.urandom(12)
        return nonce + self._aes.encrypt(nonce, plaintext, None)

    def decrypt_bytes(self, blob: bytes) -> bytes:
        if len(blob) < ENC_OVERHEAD:
            raise DecryptionError("Encrypted packet is truncated.")
        nonce, ciphertext = blob[:12], blob[12:]
        try:
            return self._aes.decrypt(nonce, ciphertext, None)
        except InvalidTag as exc:
            raise DecryptionError("Decryption failed: wrong key or corrupted packet.") from exc
        except Exception as exc:  # noqa: BLE001
            raise DecryptionError(f"Decryption failed: {exc}") from exc


def manual_decryption_text(keyname: str | None = None) -> str:
    key_line = f'Key nickname used with this vault: "{keyname}".' if keyname else "The key nickname is the 5th field in each packet name."
    return (
        "Manual recovery (your passphrase is never stored in the channel):\n"
        "1. Packet name format: <original>_<part>_of_<total>_<keyname>_<ext>_<method>_<size>.ovp\n"
        f"2. {key_line}\n"
        '3. Derive a 32-byte key with scrypt: passphrase = your secret (UTF-8, NFC); '
        f'salt = SHA-256("OrbitVault:v1:" + keyname). N={SCRYPT_N}, r={SCRYPT_R}, p={SCRYPT_P}, dklen=32.\n'
        "4. Each .ovp file = 12-byte nonce, then AES-256-GCM ciphertext + 16-byte tag. No AAD.\n"
        "5. Decrypt every part, order by <part>, concatenate the plaintext, then unzip if <ext> is zip."
    )


# ---------------------------------------------------------------------------
# Windows DPAPI at-rest protection for local secrets (bot tokens, vault key).
# ---------------------------------------------------------------------------

class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


_DPAPI = None


def _dpapi():
    global _DPAPI
    if _DPAPI is not None:
        return _DPAPI
    if os.name != "nt":
        _DPAPI = False
        return _DPAPI
    try:
        from ctypes import wintypes

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        crypt32.CryptProtectData.argtypes = [
            ctypes.POINTER(_DataBlob),
            wintypes.LPCWSTR,
            ctypes.POINTER(_DataBlob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptProtectData.restype = wintypes.BOOL
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob),
            ctypes.POINTER(wintypes.LPWSTR),
            ctypes.POINTER(_DataBlob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptUnprotectData.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        _DPAPI = (crypt32, kernel32)
    except Exception:  # noqa: BLE001
        _DPAPI = False
    return _DPAPI


def _dpapi_call(data: bytes, protect: bool) -> bytes:
    api = _dpapi()
    if not api:
        raise OSError("DPAPI unavailable")
    crypt32, kernel32 = api
    size = len(data)
    buf = ctypes.create_string_buffer(data, max(size, 1))
    in_blob = _DataBlob(size, ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DataBlob()
    if protect:
        ok = crypt32.CryptProtectData(
            ctypes.byref(in_blob), "OrbitVault", None, None, None, 0x01, ctypes.byref(out_blob)
        )
    else:
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, None, None, None, 0x01, ctypes.byref(out_blob)
        )
    if not ok:
        raise OSError(ctypes.get_last_error(), "DPAPI call failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def protect_secret(text: str) -> str:
    if text is None:
        return ""
    raw = text.encode("utf-8")
    try:
        encrypted = _dpapi_call(raw, True)
        return "dpapi:" + base64.b64encode(encrypted).decode("ascii")
    except Exception:  # noqa: BLE001
        return "b64:" + base64.b64encode(raw).decode("ascii")


def unprotect_secret(value: str) -> str:
    if not value:
        return ""
    if value.startswith("dpapi:"):
        try:
            raw = base64.b64decode(value[6:].encode("ascii"))
            return _dpapi_call(raw, False).decode("utf-8")
        except Exception as exc:  # noqa: BLE001
            raise SecretError(f"Could not unlock a locally protected secret: {exc}") from exc
    if value.startswith("b64:"):
        try:
            return base64.b64decode(value[4:].encode("ascii")).decode("utf-8")
        except Exception as exc:  # noqa: BLE001
            raise SecretError("Could not decode a locally stored secret.") from exc
    return value


def method_label() -> str:
    return ENCRYPTION_METHOD
