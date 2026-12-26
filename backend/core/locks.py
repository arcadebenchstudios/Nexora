"""Conflict-prevention locks for shared multi-device console operations."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator


class ConsoleConflictError(RuntimeError):
    """Raised when another device/task holds a conflicting lock."""


class ConsoleLockManager:
    """Prevents simultaneous conflicting modifications to console paths or configs."""

    def __init__(self) -> None:
        self._guard = asyncio.Lock()
        self._active: dict[str, str] = {}

    @staticmethod
    def normalize(resource: str) -> str:
        return resource.replace("/", "\\").strip().lower()

    @asynccontextmanager
    async def acquire(
        self,
        resource: str,
        owner: str,
        *,
        wait_sec: float = 0.0,
    ) -> AsyncIterator[None]:
        key = self.normalize(resource)
        deadline = asyncio.get_running_loop().time() + wait_sec
        while True:
            async with self._guard:
                holder = self._active.get(key)
                if holder is None:
                    self._active[key] = owner
                    break
                if wait_sec <= 0 or asyncio.get_running_loop().time() >= deadline:
                    raise ConsoleConflictError(
                        f"Resource '{resource}' is currently locked by '{holder}'. "
                        "Please wait for that operation to finish before retrying."
                    )
            await asyncio.sleep(0.15)
        try:
            yield
        finally:
            async with self._guard:
                if self._active.get(key) == owner:
                    self._active.pop(key, None)

    def active_locks(self) -> dict[str, str]:
        return dict(self._active)


lock_manager = ConsoleLockManager()
