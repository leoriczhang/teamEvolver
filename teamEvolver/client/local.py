"""Local client configuration, private operational files, and project allowlist."""

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


class ClientError(ValueError):
    """An actionable client error, safe to display without a traceback."""


def home():
    return Path(os.environ.get("TEAMEVOLVER_CLIENT_HOME") or Path.home() / ".teamevolver-client").expanduser().resolve()


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".te-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def read_json(path, default=None):
    try:
        with path.open(encoding="utf-8") as stream:
            return json.load(stream)
    except FileNotFoundError:
        return default
    except (ValueError, OSError) as exc:
        raise ClientError(f"Cannot read {path.name}; check its format and permissions") from exc


def fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def normalized_url(value):
    try:
        url = urlsplit(value)
        if (not url.hostname or url.username is not None or url.password is not None or url.fragment or url.query
                or "?" in value or "#" in value or "\\" in value
                or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)
                or url.scheme not in {"http", "https"}):
            raise ValueError
        _ = url.port
    except ValueError as exc:
        raise ClientError("Use an HTTP or HTTPS TE URL without credentials, query or fragment") from exc
    return urlunsplit((url.scheme, url.netloc, url.path.rstrip("/"), "", ""))


def profile_key(name):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", name):
        raise ClientError("Invalid profile name")
    return home() / "profiles" / name


def config(name):
    value = read_json(profile_key(name) / "config.json")
    if not isinstance(value, dict) or not value.get("user_id"):
        raise ClientError(f"Profile {name!r} not connected; run te connect")
    return value


def connection_profiles():
    """Public view of saved local profiles; never read credentials."""
    profiles = []
    for path in sorted((home() / "profiles").glob("*/config.json")):
        name = path.parent.name
        try:
            cfg = config(name)
        except ClientError:
            continue
        profiles.append({"profile": name, **{key: cfg.get(key) for key in ("url", "tenant", "user_id")},
                         "capture": (cfg.get("features") or {}).get("capture") or {}})
    return profiles


def validate_skill_destinations(profile, destinations):
    """A Skill directory has only one TE owner, even when runtimes share it."""
    for entry in connection_profiles():
        name = entry["profile"]
        if name == profile:
            continue
        team = (config(name).get("features") or {}).get("team_skills") or {}
        owned = set((team.get("dests") or {}).values())
        if team.get("dest"):
            owned.add(team["dest"])
        # Turning sync off does not release files installed by this profile.
        for path in (read_json(profile_key(name) / "skills.json", {}) or {}):
            target = Path(path)
            if target.name != "te-connect":
                owned.add(str(target.parent))
        for dest in destinations:
            if any(Path(dest).expanduser().resolve() == Path(path).expanduser().resolve() for path in owned if path):
                raise ClientError(f"团队 Skill 目录已由连接 {name} 使用，请选择不同的目录：{dest}")


def runtime_capture_policy(name):
    return read_json(profile_key(name) / "capture-by-runtime.json", {})


def capture_global_policy(name):
    return read_json(profile_key(name) / "capture-global.json", {})


def capture_policy(name, *, runtime=None):
    # Existing manually authorized scopes remain valid for all installed collectors.
    shared = read_json(profile_key(name) / "capture.json", {})
    if runtime is None:
        return shared
    scoped = runtime_capture_policy(name).get(runtime, {})
    return {**shared, **{root: min(since, shared.get(root, since)) for root, since in scoped.items()}}


def set_runtime_capture_scope(name, runtime, *, scope, project=None, preserve_existing=False):
    """Replace one runtime's automatic capture scope without touching other runtimes."""
    base = profile_key(name)
    scoped = runtime_capture_policy(name)
    global_rules = capture_global_policy(name)
    old_projects = scoped.pop(runtime, {})
    old_global = global_rules.pop(runtime, None)
    now = time.time()
    if scope == "project":
        if project is None:
            raise ClientError("Select a project directory for project-scoped capture")
        root = str(project_path(project))
        scoped[runtime] = {root: old_projects.get(root, now) if preserve_existing else now}
    elif scope == "global":
        global_rules[runtime] = old_global if preserve_existing and old_global is not None else now
    elif scope != "off":
        raise ClientError("Unknown capture scope")
    atomic_json(base / "capture-by-runtime.json", scoped)
    atomic_json(base / "capture-global.json", global_rules)
    return capture_policy(name, runtime=runtime)


def project_path(project):
    project = project.expanduser().resolve(strict=True)
    home_dir = Path.home().resolve()
    if not project.is_dir() or home_dir.is_relative_to(project):
        raise ClientError("Select a project directory, not a home or filesystem root")
    return project


def authorize_project(name, project, enabled, *, runtime=None):
    root = str(project_path(project))
    base = profile_key(name)
    rules = capture_policy(name)
    if enabled and runtime:
        if root not in rules:
            scoped = runtime_capture_policy(name)
            scoped.setdefault(runtime, {}).setdefault(root, time.time())
            atomic_json(base / "capture-by-runtime.json", scoped)
        return capture_policy(name, runtime=runtime)
    if enabled:
        rules.setdefault(root, time.time())
    else:
        scoped = runtime_capture_policy(name)
        remaining = {key: {path: since for path, since in paths.items() if path != root}
                     for key, paths in scoped.items()}
        if remaining != scoped:
            atomic_json(base / "capture-by-runtime.json", {key: paths for key, paths in remaining.items() if paths})
        rules.pop(root, None)
    atomic_json(base / "capture.json", rules)
    return rules


def project_rule(name, cwd, *, runtime):
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return None
    path = Path(cwd).resolve()
    rules = capture_policy(name, runtime=runtime)
    for root, since in sorted(rules.items(), key=lambda pair: len(pair[0]), reverse=True):
        if path.is_relative_to(root):
            return root, since
    global_rules = capture_global_policy(name)
    if runtime in global_rules:
        return str(path), global_rules[runtime]
    return None


def automatic_connection(cwd, *, runtime, include=None):
    """Resolve one outlet: longest project scope, then a unique global fallback."""
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        return {"profile": None, "rule": None, "conflicts": []}
    profiles = {entry["profile"] for entry in connection_profiles()}
    if include:
        profiles.add(include)
    matches = []
    for name in profiles:
        try:
            cfg = config(name)
        except ClientError:
            if name != include:
                continue
            cfg = {}
        if (cfg.get("features") or {}).get("capture", {}).get("mode") in {"off", "manual"}:
            continue
        runtimes = cfg.get("runtimes") or ([cfg["runtime"]] if cfg.get("runtime") else [])
        if runtimes and runtime not in runtimes:
            continue
        rule = project_rule(name, cwd, runtime=runtime)
        if rule:
            rank = len(Path(rule[0]).parts) if rule[0] in capture_policy(name, runtime=runtime) else 0
            matches.append((rank, name, rule))
    if not matches:
        return {"profile": None, "rule": None, "conflicts": []}
    best = max(rank for rank, _, _ in matches)
    winners = [(name, rule) for rank, name, rule in matches if rank == best]
    if len(winners) != 1:
        return {"profile": None, "rule": None, "conflicts": sorted(name for name, _ in winners)}
    name, rule = winners[0]
    return {"profile": name, "rule": rule, "conflicts": []}


def automatic_project_rule(name, cwd, *, runtime):
    route = automatic_connection(cwd, runtime=runtime, include=name)
    return route["rule"] if route["profile"] == name else None
