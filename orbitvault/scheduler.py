from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Iterable

INF = float("inf")


class AcquireCancelled(Exception):
    pass


class SchedulerExhausted(Exception):
    pass


@dataclass
class BotState:
    bot_id: str
    name: str
    platform: str
    role: str = "parallel"
    healthy: bool = True
    cooldown_until: float = 0.0
    avg_latency: float = 0.0
    uploads: int = 0
    failures: int = 0
    last_error: str = ""
    _samples: int = 0

    def to_view(self, now: float, busy: bool = False) -> dict[str, Any]:
        return {
            "bot_id": self.bot_id,
            "name": self.name,
            "platform": self.platform,
            "role": self.role,
            "healthy": bool(self.healthy),
            "available": bool(self.healthy and self.cooldown_until <= now and not busy),
            "busy": bool(busy),
            "cooldown": round(max(0.0, self.cooldown_until - now), 1) if self.cooldown_until > now else 0.0,
            "avg_latency": round(self.avg_latency, 2),
            "uploads": self.uploads,
            "failures": self.failures,
            "last_error": self.last_error,
        }


class AdaptiveScheduler:
    """Rate-limit aware dispatcher that lets every healthy bot upload in parallel."""

    def __init__(
        self,
        platform: str,
        bots: Iterable[dict[str, str]],
        *,
        window_seconds: float,
        max_messages: int,
        min_interval: float,
        shared_limits: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.platform = platform
        self.window_seconds = float(window_seconds)
        self.max_messages = int(max_messages)
        self.min_interval = float(min_interval)
        self.shared_limits = bool(shared_limits)
        self._clock = clock
        self._lock = threading.Lock()
        self._bots: dict[str, BotState] = {
            str(b["bot_id"]): BotState(
                bot_id=str(b["bot_id"]),
                name=str(b.get("name") or b["bot_id"]),
                platform=platform,
            )
            for b in bots
        }
        self._order = list(self._bots)
        self._windows: dict[str, deque[float]] = {bot_id: deque() for bot_id in self._order}
        self._next_ok: dict[str, float] = {bot_id: 0.0 for bot_id in self._order}
        self._shared_done: deque[float] = deque()
        self._shared_next_ok = 0.0
        self._busy: set[str] = set()
        self._closed = False

    @property
    def bots(self) -> list[BotState]:
        with self._lock:
            return [self._bots[i] for i in self._order]

    def close(self) -> None:
        with self._lock:
            self._closed = True

    def record_success(self, bot_id: str, latency: float) -> None:
        with self._lock:
            self._busy.discard(bot_id)
            bot = self._bots.get(bot_id)
            if bot is None:
                return
            if bot._samples == 0:
                bot.avg_latency = max(0.0, latency)
            else:
                bot.avg_latency = bot.avg_latency * 0.7 + max(0.0, latency) * 0.3
            bot._samples += 1
            bot.uploads += 1
            bot.failures = 0
            bot.last_error = ""
            bot.healthy = True
            bot.cooldown_until = 0.0

    def record_failure(
        self,
        bot_id: str,
        error: str = "",
        *,
        cooldown: float = 0.0,
        hard: bool = False,
    ) -> None:
        with self._lock:
            self._busy.discard(bot_id)
            bot = self._bots.get(bot_id)
            if bot is None:
                return
            now = self._clock()
            bot.failures += 1
            bot.last_error = error[:240]
            if hard:
                bot.healthy = False
                bot.cooldown_until = INF
                return
            backoff = min(60.0, 2.0 ** min(bot.failures, 5))
            wait = max(cooldown, backoff)
            bot.cooldown_until = max(bot.cooldown_until, now + wait)

    def record_rate_limit(self, bot_id: str, retry_after: float = 0.0) -> None:
        self.record_failure(bot_id, "Rate limited", cooldown=max(0.0, retry_after) + 0.25)

    def release(self, bot_id: str) -> None:
        with self._lock:
            self._busy.discard(bot_id)

    def _prune_bot_locked(self, bot_id: str, now: float) -> None:
        window = self._windows[bot_id]
        while window and now - window[0] >= self.window_seconds:
            window.popleft()

    def _prune_shared_locked(self, now: float) -> None:
        while self._shared_done and now - self._shared_done[0] >= self.window_seconds:
            self._shared_done.popleft()

    def _prune_locked(self, now: float) -> None:
        self._prune_shared_locked(now)
        for bot_id in self._windows:
            self._prune_bot_locked(bot_id, now)

    def _pick_locked(self, now: float) -> BotState | None:
        if self.shared_limits:
            self._prune_shared_locked(now)
            if len(self._shared_done) >= self.max_messages or now < self._shared_next_ok:
                return None
        ready: list[BotState] = []
        for bot_id in self._order:
            bot = self._bots[bot_id]
            if not bot.healthy or bot.cooldown_until > now or bot_id in self._busy:
                continue
            self._prune_bot_locked(bot_id, now)
            if len(self._windows[bot_id]) >= self.max_messages:
                continue
            if now < self._next_ok[bot_id]:
                continue
            ready.append(bot)
        if not ready:
            return None
        ready.sort(key=lambda b: (b.uploads, b.avg_latency, self._order.index(b.bot_id)))
        return ready[0]

    def _wait_hint_locked(self, now: float) -> float:
        candidates: list[float] = []
        if self.shared_limits:
            if self._shared_done and len(self._shared_done) >= self.max_messages:
                candidates.append(self._shared_done[0] + self.window_seconds)
            if self._shared_next_ok > now:
                candidates.append(self._shared_next_ok)
        for bot_id, bot in self._bots.items():
            if not bot.healthy:
                continue
            if bot.cooldown_until > now:
                candidates.append(bot.cooldown_until)
            if bot_id in self._busy:
                continue
            window = self._windows[bot_id]
            if window and len(window) >= self.max_messages:
                candidates.append(window[0] + self.window_seconds)
            if self._next_ok[bot_id] > now:
                candidates.append(self._next_ok[bot_id])
        if not candidates:
            return 0.05
        return min(0.2, max(0.01, min(candidates) - now))

    def acquire(self, cancel: threading.Event | None = None) -> tuple[str, float]:
        started_waiting = time.monotonic()
        while True:
            if cancel is not None and cancel.is_set():
                raise AcquireCancelled()
            sleep_for = 0.05
            with self._lock:
                if self._closed:
                    raise AcquireCancelled()
                now = self._clock()
                self._prune_locked(now)
                any_healthy = any(b.healthy for b in self._bots.values())
                if not any_healthy and all(b.cooldown_until == INF for b in self._bots.values()):
                    raise SchedulerExhausted("All bots for this platform are unavailable.")
                bot = self._pick_locked(now) if any_healthy else None
                if bot is not None:
                    bot_id = bot.bot_id
                    self._busy.add(bot_id)
                    self._windows[bot_id].append(now)
                    self._next_ok[bot_id] = now + self.min_interval
                    if self.shared_limits:
                        self._shared_done.append(now)
                        self._shared_next_ok = now + self.min_interval
                    return bot_id, max(0.0, time.monotonic() - started_waiting)
                sleep_for = self._wait_hint_locked(now)
            if cancel is not None:
                cancel.wait(sleep_for)
            else:
                time.sleep(sleep_for)

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            now = self._clock()
            return [self._bots[i].to_view(now, i in self._busy) for i in self._order]

    def platform_status(self) -> dict[str, Any]:
        with self._lock:
            now = self._clock()
            self._prune_locked(now)
            states = list(self._bots.values())
            healthy = [b for b in states if b.healthy and b.cooldown_until <= now]
            active = [b for b in healthy if b.bot_id in self._busy]
            recent = len(self._shared_done) if self.shared_limits else sum(len(w) for w in self._windows.values())
            capacity = self.max_messages if self.shared_limits else self.max_messages * max(1, len(states))
            return {
                "platform": self.platform,
                "role": "parallel" if healthy else "offline",
                "healthy": len(healthy),
                "total": len(states),
                "active": len(active),
                "recent_messages": recent,
                "capacity": capacity,
            }
