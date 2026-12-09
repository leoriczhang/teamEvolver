"""Inspect the composed HTTP routes locally and in contract tests."""

from __future__ import annotations

from types import SimpleNamespace

MODULES = (
    "teamEvolver/observability",
    "teamEvolver/operations",
    "teamEvolver/admin",
    "teamEvolver/tenants",
    "teamEvolver/platform_docs",
    "teamEvolver/context",
    "session_ingestion",
    "team_skills",
    "team_replay",
    "team_ma",
    "team_memory",
    "team_miner/knowledge_miner",
    "team_miner/skill_miner",
)


def composed_routes():
    """Return sorted ``(method, path, module_key)`` for the API role."""
    import inspect
    from pathlib import Path

    from teamEvolver.app import create_app
    from teamEvolver.config import TeamEvolverConfig

    extras = {
        "config": TeamEvolverConfig(),
        "config_repo": object(),
        "session_payloads": object(),
        "console_sessions": object(),
    }
    services = SimpleNamespace(
        extras=extras,
        tx=SimpleNamespace(pool=SimpleNamespace(schema="te")),
        tasks=object(),
        leases=object(),
        role="api",
    )
    app = create_app(services=services)
    root = Path(__file__).resolve().parents[1]

    def walk(routes):
        for route in routes:
            nested = getattr(route, "original_router", None)
            if nested:
                yield from walk(nested.routes)
                continue
            endpoint = getattr(route, "endpoint", None)
            path = getattr(route, "path", None)
            if path is None or endpoint is None:
                continue
            source = Path(inspect.getsourcefile(endpoint)).resolve()
            rel = source.relative_to(root).as_posix() if root in source.parents else ""
            if not rel or rel.startswith(".venv/") or "site-packages" in rel:
                continue  # FastAPI's own /docs, /openapi.json
            module = next((key for key in MODULES if rel.startswith(key + "/")), None)
            if module is None:
                raise RuntimeError(f"route {path} from {rel} has no registered module")
            for method in getattr(route, "methods", None) or ():
                yield method, path, module

    return sorted(set(walk(app.routes)), key=lambda r: (MODULES.index(r[2]), r[1], r[0]))


if __name__ == "__main__":
    for method, path, module in composed_routes():
        print(f"{method:<6} {path}\t{module}")
