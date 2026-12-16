"""Process-local model admission: rolling attempt budgets and scoped cooldowns."""

from __future__ import annotations

import asyncio
import hashlib
import math
import secrets
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit

WINDOW_SECONDS = 60
_PROCESS_KEY = secrets.token_bytes(32)


class ModelAdmissionTimeout(TimeoutError):
    """No upstream request started before the local admission deadline."""


class ModelRequestExceedsTPM(ValueError):
    """The configured TE budget cannot admit this request as sized."""


@dataclass(frozen=True)
class ModelEndpoint:
    origin: str
    prefix: str
    credential_scope: str
    model: str

    @classmethod
    def resolve(cls, *, base_url, api_key, model):
        url = urlsplit(base_url.strip().rstrip("/"))
        origin = urlunsplit((url.scheme.lower(), url.netloc.lower().rsplit("@", 1)[-1], "", "", ""))
        prefix = url.path.rstrip("/").removesuffix("/chat/completions")
        credential = str(api_key or "").strip()
        if credential.lower().startswith("bearer "):
            credential = credential[7:].strip()
        scope = hashlib.blake2b(credential.encode(), key=_PROCESS_KEY, digest_size=16).hexdigest()
        return cls(origin, prefix, scope, model)


def estimated_tokens(body):
    """Budget UTF-8 request text plus declared output; do not count inline media bytes as text."""
    def text_bytes(value):
        if isinstance(value, str):
            if value.startswith(("data:image/", "data:video/", "data:audio/")):
                return 7
            return len(value) if value.isascii() else len(value.encode())
        if isinstance(value, (list, tuple)):
            return 2 + len(value) + sum(text_bytes(v) for v in value)
        if isinstance(value, dict):
            if value.get("type") == "input_audio":
                return 14
            return 2 + sum(text_bytes(k) + text_bytes(v) + 4 for k, v in value.items())
        return len(str(value))

    byte_count = sum(text_bytes(body[k]) for k in ("messages", "tools", "response_format") if k in body)
    output = body.get("max_completion_tokens") or body.get("max_tokens") or 0
    return max(1, math.ceil(byte_count / 3) + (output if type(output) is int and output > 0 else 0))


def throttle_delay(response):
    """Return a cooldown only when the model endpoint returned an HTTP 429."""
    if getattr(response, "status_code", None) != 429:
        return 0.0
    raw = response.headers.get("Retry-After", "")
    try:
        delay = float(raw)
    except ValueError:
        try:
            at = parsedate_to_datetime(raw)
            delay = (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).timestamp() - time.time()
        except (ValueError, TypeError, OverflowError):
            delay = 1.0
    return max(0.05, delay) if math.isfinite(delay) else 1.0


@dataclass(eq=False)
class _Charge:
    at: float
    tokens: int


@dataclass
class _Window:
    charges: deque[_Charge] = field(default_factory=deque)
    tokens: int = 0
    cooldown_until: float = 0.0

    def prune(self, now):
        while self.charges and self.charges[0].at + WINDOW_SECONDS <= now:
            self.tokens -= self.charges.popleft().tokens

    def ready_at(self, now, tokens, rpm, tpm):
        wait_until, missing = self.cooldown_until, max(0, self.tokens + tokens - tpm) if tpm else 0
        if rpm and len(self.charges) >= rpm:
            wait_until = max(wait_until, self.charges[len(self.charges) - rpm].at + WINDOW_SECONDS)
        if missing:
            for charge in self.charges:
                missing -= charge.tokens
                if missing <= 0:
                    wait_until = max(wait_until, charge.at + WINDOW_SECONDS)
                    break
        return max(now, wait_until)


@dataclass(eq=False)
class AdmissionTicket:
    loop: asyncio.AbstractEventLoop
    future: asyncio.Future
    endpoint: ModelEndpoint | None
    tokens: int
    granted: bool = False
    timer: asyncio.TimerHandle | None = None
    armed_at: float | None = None
    charge: _Charge | None = None
    rejected: bool = False

    def wake(self):
        if self.timer is not None:
            self.timer.cancel()
        if not self.future.done():
            if self.rejected:
                self.future.set_exception(ModelRequestExceedsTPM("Model request estimate exceeds configured TE TPM"))
            else:
                self.future.set_result(None)


class ModelQuota:
    """Called under the dispatcher lock; no database or thread is held while waiting."""

    def __init__(self):
        self.rpm = self.tpm = None
        self._windows: dict[ModelEndpoint, _Window] = {}
        self._next_prune = 0.0

    @property
    def enabled(self):
        return self.rpm is not None or self.tpm is not None

    def _prune(self, now):
        if now >= self._next_prune:
            self._next_prune = now + WINDOW_SECONDS
            for endpoint, window in list(self._windows.items()):
                window.prune(now)
                if not window.charges and window.cooldown_until <= now:
                    del self._windows[endpoint]

    def ready_at(self, endpoint, tokens, now):
        if endpoint is None:
            return now
        self._prune(now)
        window = self._windows.get(endpoint)
        if window is None:
            return now
        window.prune(now)
        return window.ready_at(now, tokens, self.rpm, self.tpm)

    def charge(self, endpoint, tokens, now):
        if self.enabled and endpoint is not None:
            window = self._windows.setdefault(endpoint, _Window())
            charge = _Charge(now, tokens)
            window.charges.append(charge)
            window.tokens += tokens
            return charge
        return None

    def refund(self, endpoint, charge):
        window = self._windows.get(endpoint) if charge is not None else None
        if window is not None:
            try:
                window.charges.remove(charge)
            except ValueError:
                return  # The credit already expired.
            window.tokens -= charge.tokens

    def cooldown(self, endpoint, delay):
        if endpoint is not None and delay:
            now = time.monotonic()
            self._prune(now)
            window = self._windows.setdefault(endpoint, _Window())
            window.cooldown_until = max(window.cooldown_until, now + delay)
