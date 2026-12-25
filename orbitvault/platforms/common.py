from __future__ import annotations

import asyncio
import threading
from datetime import timedelta
from typing import Any


class PlatformError(Exception):
    def __init__(
        self,
        message: str,
        *,
        retry_after: float | None = None,
        hard: bool = False,
        fatal: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.retry_after = retry_after
        self.hard = hard
        self.fatal = fatal

    def __str__(self) -> str:
        return self.message


class RateLimited(PlatformError):
    def __init__(self, message: str = "Rate limited", retry_after: float = 1.0) -> None:
        super().__init__(message, retry_after=retry_after)


class AuthError(PlatformError):
    def __init__(self, message: str) -> None:
        super().__init__(message, hard=True)


class UploadRejected(PlatformError):
    def __init__(self, message: str) -> None:
        super().__init__(message, fatal=True)


def retry_after_seconds(value: Any) -> float:
    if value is None:
        return 1.0
    if isinstance(value, timedelta):
        return max(0.0, value.total_seconds())
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return 1.0


class AsyncRunner:
    """Dedicated asyncio loop on a background thread so Qt and workers never block."""

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            ready = threading.Event()

            def _target() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                ready.set()
                loop.run_forever()
                try:
                    pending = asyncio.all_tasks(loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                except Exception:  # noqa: BLE001
                    pass
                loop.close()

            self._thread = threading.Thread(target=_target, name="orbitvault-asyncio", daemon=True)
            self._thread.start()
            ready.wait(timeout=5.0)

    def call(self, coro, timeout: float | None = None):
        if self._loop is None:
            self.start()
        assert self._loop is not None
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return future.result(timeout=timeout)

    def submit(self, coro):
        if self._loop is None:
            self.start()
        assert self._loop is not None
        return asyncio.run_coroutine_threadsafe(coro, self._loop)

    def stop(self) -> None:
        with self._lock:
            loop = self._loop
            thread = self._thread
            self._loop = None
            self._thread = None
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if thread is not None and thread.is_alive():
            thread.join(timeout=10.0)
