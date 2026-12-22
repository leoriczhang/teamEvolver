"""Explicit import of a connection payload copied from the local TE console."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from select import select

from .discovery import normalize_fingerprint
from .local import ClientError, normalized_url

MARKER = "TE-CONNECT-V1\n"
MAX_BYTES = 8192


def tenant_key(raw):
    key = raw.strip()
    if len(raw) > 512 or not re.fullmatch(r"tevt_[A-Za-z0-9_-]+|tevc_[A-Za-z0-9_-]{43}", key):
        raise ClientError("Use a TE personal Key (tevc_) or tenant Key (tevt_)")
    return key


def clipboard_command():
    if sys.platform == "darwin":
        return ["/usr/bin/pbpaste", "-Prefer", "txt"]
    if sys.platform.startswith("linux"):
        if os.environ.get("WAYLAND_DISPLAY") and (wl_paste := shutil.which("wl-paste")):
            return [wl_paste, "--no-newline", "--type", "text"]
        if os.environ.get("DISPLAY") and (xclip := shutil.which("xclip")):
            return [xclip, "-selection", "clipboard", "-out"]
    raise ClientError("No local clipboard is available. Run setup on the desktop, or use the hidden terminal prompt")


def read_clipboard():
    """Read once, with no output, diagnostics containing clipboard data, or temporary file."""
    command = clipboard_command()
    try:
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as proc:
            try:
                deadline = time.monotonic() + 4
                raw = bytearray()
                while len(raw) <= MAX_BYTES:
                    if not select([proc.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
                        raise TimeoutError
                    chunk = os.read(proc.stdout.fileno(), min(4096, MAX_BYTES + 1 - len(raw)))
                    if not chunk:
                        if proc.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                            raise OSError
                        return raw.decode("utf-8")
                    raw.extend(chunk)
                raise ClientError("Clipboard does not contain a TE connection payload; copy it from the TE console")
            finally:
                if proc.poll() is None:
                    proc.kill()
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        raise ClientError("Could not read the local clipboard; copy TE connection info again or use setup") from None


def parse(text):
    text = text.strip().replace("\r\n", "\n")
    if not text.startswith(MARKER) or len(text) > MAX_BYTES:
        raise ClientError("Clipboard does not contain TE connection info; use the console's copy button")
    try:
        data = json.loads(text[len(MARKER):])
        if not isinstance(data, dict) or not {"url", "tenant", "key"} <= data.keys():
            raise ValueError
        if set(data) - {"url", "tenant", "key", "fingerprint"} or not all(isinstance(v, str) for v in data.values()):
            raise ValueError
        url = normalized_url(data["url"])
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", data["tenant"]):
            raise ValueError
        result = {"url": url, "tenant": data["tenant"], "key": tenant_key(data["key"])}
        if "fingerprint" in data:
            result["fingerprint"] = normalize_fingerprint(data["fingerprint"])
        return result
    except (TypeError, ValueError, RecursionError):
        # Do not leak arbitrary clipboard text even when parsing fails.
        raise ClientError("Invalid TE connection info in clipboard; copy it again from the TE console") from None
