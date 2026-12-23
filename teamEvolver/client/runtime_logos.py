"""Reuse the TE console's runtime marks in the offline setup window."""

import base64
import json
from functools import lru_cache
from importlib.resources import files
from pathlib import Path

_LOGOS = {
    "codex": ("chatgpt.svg", "#121317"),
    "claude-code": ("claude-code.svg", "#fbf1ec"),
    "deepseek-harness": ("deepseek.svg", "#eef2ff"),
    "trae": ("trae.svg", "#0f1412"),
    "workbuddy": ("workbuddy.svg", "#fff"),
    "doubao-work": ("doubao-work.png", "#fff"),
    "opencode": ("opencode.svg", "#fff"),
    "cursor": ("cursor.svg", "#fff"),
    "qwenwork": ("qwenwork.svg", "#fff"),
    "qoder": ("qoder.svg", "#fff"),
    "hermes-agent": ("hermes-agent.png", "#fff"),
    "pi-agent": ("pi-agent.svg", "#fff"),
    "zcode": ("zcode.png", "#fff"),
    "kimi-code": ("kimi-code.png", "#fff"),
}


@lru_cache(maxsize=1)
def browser_logos():
    assets = files(__package__).joinpath("runtime-logos")
    if not assets.is_dir():
        # A source checkout uses the same originals as the console build.
        assets = Path(__file__).resolve().parents[2] / "web-ui/src/assets/runtime-logos"
    brands = {}
    for runtime, (name, tile) in _LOGOS.items():
        path = assets.joinpath(name)
        if path.is_file():
            kind = "svg+xml" if name.endswith(".svg") else "png"
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            brands[runtime] = {"url": f"data:image/{kind};base64,{data}", "tile": tile}
    return json.dumps(brands, separators=(",", ":"))
