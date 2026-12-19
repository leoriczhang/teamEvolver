"""Read-only ASGI origin for a TUF repository."""

import asyncio
import os
import re
import stat
from pathlib import Path

REPOSITORY = Path("/publication/repository")
METADATA = re.compile(r"/metadata/(?:timestamp\.json|[1-9][0-9]*\.(?:root|targets|snapshot)\.json)")
TARGET = re.compile(r"/targets/[a-f0-9]{64}\.te\.pyz")


async def empty(send, status):
    await send({"type": "http.response.start", "status": status, "headers": [(b"content-length", b"0")]})
    await send({"type": "http.response.body", "body": b""})


async def app(scope, receive, send):
    path = scope["path"]
    metadata = METADATA.fullmatch(path)
    if not metadata and not TARGET.fullmatch(path):
        await empty(send, 404)
        return
    method = scope["method"]
    if method not in {"GET", "HEAD"}:
        await empty(send, 405)
        return
    try:
        fd = os.open(REPOSITORY / path[1:], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        await empty(send, 404)
        return
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            await empty(send, 404)
            return
        headers = [
            (b"content-length", str(info.st_size).encode()),
            (b"content-type", b"application/json" if metadata else b"application/octet-stream"),
            (b"cache-control", b"no-store" if metadata else b"public, max-age=86400, immutable"),
        ]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        if method == "GET":
            while chunk := await asyncio.to_thread(stream.read, 64 * 1024):
                await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": b""})
