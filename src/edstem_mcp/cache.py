"""Minimal async-safe TTL cache for hot lookups (user/courses)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Generic, TypeVar

T = TypeVar("T")


class TTLCache(Generic[T]):
    """Single-value TTL cache with a coalescing async loader.

    The loader is called at most once per TTL window; concurrent callers wait on
    the same task and receive the same result.
    """

    def __init__(self, ttl_seconds: int) -> None:
        self._ttl = max(0, ttl_seconds)
        self._value: T | None = None
        self._expires_at: float = 0.0
        self._lock = asyncio.Lock()
        self._inflight: asyncio.Task[T] | None = None

    def invalidate(self) -> None:
        self._value = None
        self._expires_at = 0.0

    async def get(self, loader: Callable[[], Awaitable[T]]) -> T:
        if self._ttl == 0:
            return await loader()

        now = time.monotonic()
        if self._value is not None and now < self._expires_at:
            return self._value

        async with self._lock:
            now = time.monotonic()
            if self._value is not None and now < self._expires_at:
                return self._value
            if self._inflight is None or self._inflight.done():
                self._inflight = asyncio.create_task(loader())
            task = self._inflight

        result = await task
        self._value = result
        self._expires_at = time.monotonic() + self._ttl
        return result
