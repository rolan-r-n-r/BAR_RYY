"""Concurrency controls for BAR Web API.

Provides a semaphore that caps the number of concurrent file decrypt / encrypt
operations, preventing OOM kills under modest concurrency.
"""
import asyncio
import os
import weakref
from typing import Iterator

# ---------------------------------------------------------------------------
# Decrypt / download / encrypt concurrency cap
# ---------------------------------------------------------------------------
# Each decrypt holds ~2× file_size in RAM (encrypted + decrypted buffers).
# Each encrypt holds ~2× file_size (plaintext + encrypted bar_data).
# With max_file_size = 50 MB, 10 concurrent operations ≈ 1 GB peak memory;
# starter/free 512 MB containers should configure MAX_CONCURRENT_DECRYPTS=2 or 3.
#
# Configurable via the MAX_CONCURRENT_DECRYPTS environment variable.
def parse_max_concurrent_decrypts(raw: str | None = None, default: int = 10) -> int:
    """Parse MAX_CONCURRENT_DECRYPTS safely with positive integer validation."""
    value = raw if raw is not None else os.getenv("MAX_CONCURRENT_DECRYPTS")
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value.strip())
    except ValueError:
        return default
    return parsed if parsed >= 1 else default


MAX_CONCURRENT_DECRYPTS: int = parse_max_concurrent_decrypts()

class _LoopScopedSemaphore:
    """Loop-safe asyncio.Semaphore proxy so each event loop gets an isolated semaphore."""

    def __init__(self, value: int) -> None:
        self._value = value
        self._by_loop: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]" = (
            weakref.WeakKeyDictionary()
        )

    def _current(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        sem = self._by_loop.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(self._value)
            self._by_loop[loop] = sem
        return sem

    async def acquire(self) -> bool:
        return await self._current().acquire()

    def release(self) -> None:
        self._current().release()

    async def __aenter__(self) -> "_LoopScopedSemaphore":
        await self.acquire()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()


decrypt_semaphore: _LoopScopedSemaphore = _LoopScopedSemaphore(MAX_CONCURRENT_DECRYPTS)


def iter_bytes(data: bytes, chunk_size: int = 256 * 1024) -> Iterator[bytes]:
    """Yield *data* in fixed-size chunks for ``StreamingResponse``.

    This enables backpressure: the ASGI server sends each chunk only when
    the client is ready, instead of buffering the entire response body.
    Combined with the concurrency semaphore, this bounds peak memory under
    load.
    """
    for offset in range(0, len(data), chunk_size):
        yield data[offset : offset + chunk_size]


# ---------------------------------------------------------------------------
# Background task tracking (Python asyncio GC protection)
# ---------------------------------------------------------------------------
_background_tasks: set[asyncio.Task] = set()


def track_background_task(task: asyncio.Task) -> asyncio.Task:
    """
    Retain a strong reference to a background task so it is not prematurely
    garbage collected by Python's event loop.

    Uses task.add_done_callback(_background_tasks.discard) to safely remove
    the reference upon task completion.
    """
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task

