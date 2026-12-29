"""Keeps the app answering when a lot happens at once.

Three separate sets of threads: pages (FastAPI's own), live calls (asyncio's default) and, here, slow work.
A pile of documents or backups fills only its own set and never holds up a person who is talking.
"""

import asyncio
import contextvars
import functools
import threading
import time
from concurrent.futures import ThreadPoolExecutor

_SLOW = ThreadPoolExecutor(max_workers=4, thread_name_prefix="slow")
_guard = threading.Lock()
_reports: dict = {}  # key -> [lock, when the last work began, its answer]


async def slow(work, *args):
    """Like asyncio.to_thread, for documents, voice samples, recordings and backups."""
    call = functools.partial(contextvars.copy_context().run, work, *args)
    return await asyncio.get_running_loop().run_in_executor(_SLOW, call)


def once(key, work):
    """A hundred people asking for the same report at the same moment cost two reports, not a hundred.

    Nobody gets an answer older than their question, so nothing on the page is ever out of date.
    """
    asked = time.monotonic()
    with _guard:
        if len(_reports) > 500:
            _reports.clear()
        report = _reports.setdefault(key, [threading.Lock(), float("-inf"), None])
    with report[0]:
        if report[1] < asked:
            began = time.monotonic()
            report[2] = work()
            report[1] = began
        return report[2]
