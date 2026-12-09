"""Run synchronous worker operations without a fixed shared executor ceiling."""
from __future__ import annotations

import asyncio
import contextvars
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import partial

_executor = ThreadPoolExecutor(max_workers=sys.maxsize, thread_name_prefix="te-blocking")


async def run_blocking(func, /, *args, **kwargs):
    call = partial(func, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(_executor, contextvars.copy_context().run, call)
