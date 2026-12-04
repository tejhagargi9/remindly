"""Background job names and how to enqueue them (shared by the bot and the worker).

Jobs have stable ids, so enqueuing the same work twice while it's still queued
is a no-op (arq skips a job id that already exists). A sweep every few minutes
catches anything skipped while a job was already running.
"""

from __future__ import annotations

import uuid
from typing import Any, Protocol

PROCESS_CHANNEL = "process_channel"
EXTRACT_THREAD = "extract_thread"

# Live messages are grouped after a short pause, so a burst is handled once.
PROCESS_DEBOUNCE_SECONDS = 20


class JobQueue(Protocol):
    async def enqueue_job(self, function: str, *args: Any, **kwargs: Any) -> Any: ...


async def enqueue_process_channel(
    queue: JobQueue, channel_id: uuid.UUID, *, defer_seconds: float = PROCESS_DEBOUNCE_SECONDS
) -> None:
    await queue.enqueue_job(
        PROCESS_CHANNEL,
        str(channel_id),
        _job_id=f"{PROCESS_CHANNEL}:{channel_id}",
        _defer_by=defer_seconds,
    )


async def enqueue_extract_thread(queue: JobQueue, thread_id: uuid.UUID) -> None:
    await queue.enqueue_job(EXTRACT_THREAD, str(thread_id), _job_id=f"{EXTRACT_THREAD}:{thread_id}")
