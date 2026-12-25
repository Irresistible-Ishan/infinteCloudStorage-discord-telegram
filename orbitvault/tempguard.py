from __future__ import annotations

import os
import shutil
from pathlib import Path

from .config import temp_dir

ACTIVE_LOCK_NAME = ".orbitvault-active.lock"


def _lock_handle(handle) -> bool:
    try:
        handle.seek(0)
        if not handle.read(1):
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock_handle(handle) -> None:
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


class TempLease:
    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.lock_path = self.directory / ACTIVE_LOCK_NAME
        self._handle = None

    def acquire(self) -> "TempLease":
        if self._handle is not None:
            return self
        self.directory.mkdir(parents=True, exist_ok=True)
        handle = open(self.lock_path, "a+b")
        if not _lock_handle(handle):
            handle.close()
            raise OSError(f"Temporary directory is already in use: {self.directory}")
        self._handle = handle
        return self

    def release(self) -> None:
        handle = self._handle
        self._handle = None
        if handle is None:
            return
        _unlock_handle(handle)
        try:
            handle.close()
        except OSError:
            pass

    def __enter__(self) -> "TempLease":
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


def is_temp_dir_active(directory: Path) -> bool:
    lock_path = Path(directory) / ACTIVE_LOCK_NAME
    if not lock_path.exists():
        return False
    try:
        handle = open(lock_path, "r+b")
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        if not _lock_handle(handle):
            return True
        _unlock_handle(handle)
        return False
    finally:
        try:
            handle.close()
        except OSError:
            pass


def cleanup_stale_temp(data_dir: Path) -> None:
    try:
        root = temp_dir(Path(data_dir))
        for child in list(root.iterdir()):
            try:
                if child.is_dir():
                    if is_temp_dir_active(child):
                        continue
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass
