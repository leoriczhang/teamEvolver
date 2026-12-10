"""Request-local evolution prompt selection shared by stages in different domains."""
from contextlib import contextmanager
from contextvars import ContextVar

_settings = ContextVar("evolution_prompt_settings", default=None)


@contextmanager
def prompt_context(config):
    token = _settings.set(config)
    try:
        yield
    finally:
        _settings.reset(token)


def settings():
    return _settings.get()


def selected(stage, default):
    config = settings() or {}
    snapshot = config.get("prompt_snapshot", {}).get(stage)
    if snapshot is not None:
        return snapshot["text"]
    return config.get("prompt_overrides", {}).get(stage, default)
