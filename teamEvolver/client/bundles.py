"""Verify and install released bundles without touching unmanaged or edited Skills."""

import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import tempfile
import time
from pathlib import Path, PurePosixPath

from .local import ClientError, atomic_json, fingerprint, home, profile_key, read_json
from .transcripts import obj, text_blocks

NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")
_HEADER = re.compile(rb"\A---[ \t]*\r?\n(?P<header>.*?)^---[ \t]*(?:\r?\n|\Z)", re.DOTALL | re.MULTILINE)
_NAME_FIELD = re.compile(rb"""^(?:name|'name'|"name")[ \t]*:[^\r\n]*(\r?\n)(?:[ \t]+[^\r\n]*\r?\n)*""",
                         re.MULTILINE)


def default_skill_dir(runtime):
    if runtime == "codex":
        return Path.home() / ".agents" / "skills"
    if runtime == "claude-code":
        return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "skills"
    if runtime == "workbuddy":
        return Path.home() / ".codebuddy" / "skills"
    if runtime == "doubao-work":
        from . import doubao_work

        root = doubao_work.default_skill_dir()
        if root is not None:
            return root
    if runtime in {"opencode", "cursor", "qoder", "hermes-agent", "pi-agent", "zcode", "kimi-code"}:
        from . import native_hooks

        return {"opencode": native_hooks.opencode_home, "cursor": lambda: Path.home() / ".cursor",
                "qoder": native_hooks.qoder_home, "hermes-agent": native_hooks.hermes_home,
                "pi-agent": native_hooks.pi_home, "zcode": native_hooks.zcode_home,
                "kimi-code": native_hooks.kimi_home}[runtime]() / "skills"
    if runtime == "trae":
        override = os.environ.get("TRAE_SKILLS_DIR")
        if override:
            return Path(override).expanduser()
        for candidate in (Path.home() / ".trae-cn" / "skills", Path.home() / ".trae" / "skills"):
            if candidate.exists():
                return candidate
        return Path.home() / ".trae-cn" / "skills"
    raise ClientError("For this runtime, pass its configured Skills directory with --dest")


def hash_tree(files):
    digest = hashlib.sha256()
    for path, value in sorted(files.items()):
        digest.update(f"{path}\0{hashlib.sha256(value).hexdigest()}\0{len(value)}\n".encode())
    return digest.hexdigest()


def safe_path(path):
    if (not isinstance(path, str) or not path or "\\" in path or ":" in path or any(ord(c) < 32 for c in path)
            or any(s in {"", ".", "..", ".git"} for s in path.split("/"))
            or PurePosixPath(path).is_absolute()):
        raise ClientError("Invalid file path in a Skill bundle")
    return path


def unpack(bundle):
    files, seen = {}, set()
    try:
        for record in bundle["files"]:
            path = safe_path(record["path"])
            folded = path.casefold()
            if folded in seen:
                raise ClientError("Duplicate file path in Skill bundle")
            seen.add(folded)
            files[path] = base64.b64decode(record["content_b64"], validate=True)
        if not files.get("SKILL.md") or not isinstance(bundle["skill_id"], str) or not bundle["skill_id"]:
            raise ClientError("Skill bundle lacks SKILL.md or identity")
        if type(bundle["version"]) is not int or bundle["version"] <= 0:
            raise ClientError("Skill bundle has no released version")
        if hash_tree(files) != bundle.get("tree_sha256"):
            raise ClientError("Skill bundle tree hash mismatch")
    except (KeyError, TypeError, ValueError) as exc:
        if isinstance(exc, ClientError):
            raise
        raise ClientError("Invalid Skill bundle") from exc
    return files


def index_path(profile):
    return profile_key(profile) / "skills.json"


def _local_digest(receipt):
    return receipt.get("local_tree_sha256") or receipt.get("tree_sha256")


def installed_skills(profile):
    """List verified installed team Skills (excluding the te-connect entrypoint)."""
    index = read_json(index_path(profile), {})
    rows = []
    for path, item in index.items() if isinstance(index, dict) else ():
        if not isinstance(item, dict) or item.get("name") == "te-connect":
            continue
        target = Path(path)
        if not target.is_dir() or target.is_symlink() or not (target / "SKILL.md").is_file():
            continue
        try:
            if _local_digest(item) and local_hash(target) != _local_digest(item):
                continue
        except (ClientError, OSError):
            continue
        rows.append({
            "name": str(item.get("name") or target.name),
            "version": item.get("version"),
            "skill_id": str(item.get("skill_id") or ""),
            "path": str(target),
            **({"local_name": target.name} if target.name != item.get("name", target.name) else {}),
        })
    return sorted(rows, key=lambda row: (row["name"], row["path"]))


def install(profile, skill_root, bundles, *, names=None, preview=False, entrypoint=False, retired=()):
    from .capture import exclusive

    with exclusive(home() / "skill-destinations.lock", wait=True), exclusive(profile_key(profile) / "skills.lock"):
        root = skill_root.expanduser().resolve()
        owners = {} if entrypoint else _other_owners(profile, root)
        results = _install(profile, root, bundles, names=names, preview=preview, entrypoint=entrypoint, owners=owners)
        if retired and not names and not entrypoint:
            results.extend(_retire(profile, root, bundles, retired, preview, owners))
        return results


def _other_owners(profile, root):
    """Read installation receipts while holding the shared Skill write lock."""
    owners = {}
    for path in sorted((home() / "profiles").glob("*/skills.json")):
        name = path.parent.name
        if name == profile:
            continue
        for target, _ in _receipts_in_root(read_json(path, {}), root):
            if target.name != "te-connect":
                owners.setdefault(target.name, name)
    return owners


def _receipts_in_root(index, root):
    for path, receipt in index.items() if isinstance(index, dict) else ():
        target = Path(path)
        if not isinstance(receipt, dict) or not NAME.fullmatch(target.name):
            continue
        try:
            parent = target.parent.resolve()
            if parent == root or parent.samefile(root):
                yield target, receipt
        except OSError:
            continue


def alias_messages(results):
    return [f"同名 Skill「{row['name']}」已独立同步，在 Agent 中使用「{row['local_name']}」。"
            for row in results if row.get("local_name") and row.get("state") in ("installed", "unchanged")]


def _alias_target(root, name, profile, reserved):
    safe_profile = re.sub(r"[^a-z0-9]+", "-", profile.lower()).strip("-")[:24].rstrip("-") or "connection"
    stem = re.sub(r"[^a-z0-9]+", "-", name).strip("-")
    digest = fingerprint(profile, name)[:8]
    for index in range(256):
        suffix = f"-{safe_profile}" + (f"-{digest}-{index}" if index else "")
        base = stem[:64 - len(suffix)].rstrip("-") + suffix
        candidate = root / base
        if base not in reserved and not (candidate.exists() or candidate.is_symlink()):
            return candidate
    raise ClientError(f"No unused local name for Skill: {name}")


def _with_local_name(files, local_name):
    raw = files["SKILL.md"]
    header = _HEADER.match(raw)
    if header is None:
        raise ClientError("Cannot install a same-named Skill without valid SKILL.md frontmatter")
    new_header, count = _NAME_FIELD.subn(lambda m: b"name: " + local_name.encode("ascii") + m[1], header["header"])
    if count != 1:
        raise ClientError("Cannot assign a local name: SKILL.md requires exactly one name field")
    start, end = header.span("header")
    return {**files, "SKILL.md": raw[:start] + new_header + raw[end:]}


def _retire(profile, root, bundles, retired, preview, owners):
    """Remove only an older, unchanged, receipt-owned installation on explicit retirement."""
    live = {b["name"] for b in bundles}
    index = read_json(index_path(profile), {})
    installed = {record.get("name"): target for target, record in _receipts_in_root(index, root)}
    results = []
    for row in retired:
        row = obj(row)
        name, reason = row.get("name"), row.get("reason")
        if (not isinstance(name, str) or not NAME.fullmatch(name) or name == "te-connect" or name in live
                or reason not in ("merged", "deleted") or (reason == "merged" and not row.get("target"))
                or not isinstance(row.get("skill_id"), str) or not row["skill_id"]):
            continue
        target = installed.get(name)
        if target is None or target.name in owners:
            continue
        old = index.get(str(target))
        if (not old or old.get("name") != name or old.get("skill_id") != row["skill_id"]
                or not _local_digest(old) or type(old.get("version")) is not int
                or type(row.get("version")) is not int or not 0 < old["version"] < row["version"]):
            continue
        try:
            changed = target.is_symlink() or (target.exists() and local_hash(target) != _local_digest(old))
        except (OSError, ClientError):
            changed = True
        state = "locally_modified" if changed else "would_retire" if preview else "retired"
        if not changed and not preview:
            if target.exists():
                # Unlink the public name first; only delete the tree we have rechecked.
                work = Path(tempfile.mkdtemp(prefix=".te-retire-", dir=root))
                moved = work / target.name
                try:
                    target.rename(moved)  # same filesystem as the installed directory
                    try:
                        if local_hash(moved) != _local_digest(old):
                            raise ClientError(f"Skill changed during retirement: {name}")
                    except BaseException:
                        if target.exists() or target.is_symlink():
                            raise ClientError(f"Skill recreated during retirement; preserved original at {moved}")
                        moved.rename(target)
                        raise
                    shutil.rmtree(moved)
                finally:
                    if not moved.exists() and not moved.is_symlink():
                        work.rmdir()
            index.pop(str(target))
            atomic_json(index_path(profile), index)
        results.append({"name": name, "state": state, "version": row["version"], "reason": reason,
                        **({"local_name": target.name} if target.name != name else {}),
                        **({"target": row["target"]} if reason == "merged" else {})})
    return results


def _looks_like_entrypoint(target):
    try:
        header = (target / "SKILL.md").read_text(encoding="utf-8")[:2000]
    except (OSError, UnicodeError):
        return False
    return "name: te-connect" in header


def _install(profile, root, bundles, *, names, preview, entrypoint, owners):
    index = read_json(index_path(profile), {})
    selected = set(names or [])
    offered = {}
    for bundle in bundles:
        name = obj(bundle).get("name")
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in offered:
            raise ClientError("Invalid or duplicate name in released Skill library")
        offered[name] = bundle
    if selected - offered.keys():
        raise ClientError("Requested Skill is not in the published library")
    own = {item.get("name"): target for target, item in _receipts_in_root(index, root)}
    own_targets = {target.name for target in own.values()}
    reserved = set(offered) | set(owners) | own_targets
    plan = []
    for name, bundle in sorted(offered.items()):
        if name == "te-connect" and not entrypoint:
            if name in selected:
                raise ClientError("te-connect is reserved for the TE client entrypoint")
            continue
        if selected and name not in selected:
            continue
        target = own.get(name)
        if target is None:
            target = root / name
            if name in owners or name in own_targets:
                target = _alias_target(root, name, profile, reserved)
                reserved.add(target.name)
        if target.name in owners:
            raise ClientError(f"Refusing to update a Skill owned by another connection: {target.name}")
        old = index.get(str(target))
        same = False
        allow_unmanaged = False
        if target.is_symlink():
            raise ClientError(f"Refusing to replace symlink Skill: {name}")
        if target.exists():
            if entrypoint and name == "te-connect":
                if not target.is_dir() or not _looks_like_entrypoint(target):
                    raise ClientError(f"Refusing to overwrite unmanaged Skill: {name}")
                seen = local_hash(target)
                if not old or seen != _local_digest(old):
                    allow_unmanaged = True
                same = seen == bundle.get("tree_sha256")
            else:
                if not old:
                    raise ClientError(f"Refusing to overwrite unmanaged Skill: {name}")
                if local_hash(target) != _local_digest(old):
                    raise ClientError(f"Refusing to overwrite locally changed Skill: {name}")
                same = all(old.get(k) == bundle.get(k) for k in ("skill_id", "version", "tree_sha256"))
        files = unpack(bundle)
        if target.name != name:
            files = _with_local_name(files, target.name)
        plan.append((target, bundle, files, same, allow_unmanaged))
    results = []
    for target, bundle, files, same, allow_unmanaged in plan:
        result = {k: bundle[k] for k in ("name", "skill_id", "version", "tree_sha256")}
        if target.name != result["name"]:
            result["local_name"] = target.name
        if not preview and not same:
            _replace(target, files, expected=index.get(str(target)), allow_unmanaged=allow_unmanaged)
            index[str(target)] = {**result, "installed_at": time.time()}
            if "local_name" in result:
                index[str(target)]["local_tree_sha256"] = hash_tree(files)
            atomic_json(index_path(profile), index)
        results.append({**result, "state": "unchanged" if same else "planned" if preview else "installed"})
    return sorted(results, key=lambda item: item["name"])


def local_hash(target):
    return hash_tree(local_files(target))


def local_files(target):
    if not target.is_dir() or target.is_symlink():
        raise ClientError("Managed Skill directory is missing or is a symlink")

    def fail_read(exc):
        raise exc

    files, size = {}, 0
    for parent, dirs, children in os.walk(target, onerror=fail_read):
        for name in dirs + children:
            if (Path(parent) / name).is_symlink():
                raise ClientError("Managed Skill contains a symlink")
        for name in children:
            path = Path(parent) / name
            if not path.is_file():
                raise ClientError("Managed Skill contains an unsupported file")
            size += path.stat().st_size
            if size > 64 * 1024 * 1024 or len(files) >= 1024:
                raise ClientError("Managed Skill exceeds local limits")
            files[path.relative_to(target).as_posix()] = path.read_bytes()
    return files


def _replace(target, files, expected, *, allow_unmanaged=False):
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".te-skill-", dir=target.parent))
    try:
        new, backup = stage / "new", stage / "prior"
        new.mkdir()
        for path, data in files.items():
            output = new / path
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(data)
        if target.exists() or target.is_symlink():
            if expected and not allow_unmanaged and local_hash(target) != _local_digest(expected):
                raise ClientError(f"Skill changed during sync: {target.name}")
            if not expected and not (allow_unmanaged and _looks_like_entrypoint(target)):
                raise ClientError(f"Skill changed during sync: {target.name}")
            target.rename(backup)
        try:
            new.rename(target)
        except OSError:
            if backup.exists() and not target.exists():
                backup.rename(target)
            raise
    finally:
        shutil.rmtree(stage)


def _read_path(name, args):
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    if not isinstance(args, dict):
        return None
    tool = name.rsplit(".", 1)[-1].casefold()
    if tool in {"read", "read_file", "file_read", "view_file", "readfile", "open_file"}:
        return args.get("file_path") or args.get("path") or args.get("filePath")
    if tool in {"exec_command", "bash", "shell", "run_command", "terminal"}:
        command = args.get("cmd") or args.get("command") or ""
        try:
            parts = shlex.split(command)
        except ValueError:
            parts = []
        if len(parts) == 2 and parts[0] == "cat" and re.fullmatch(r"[\w .@+~/-]+", parts[1]):
            path = Path(parts[1])
            if not path.is_absolute() and isinstance(args.get("workdir"), str):
                path = Path(args["workdir"]) / path
            return str(path)
        # Trae Shell calls often read SKILL.md via sed/head/rg or chained commands.
        for segment in re.split(r"\s*(?:&&|\|\||[;|])\s*", command):
            try:
                tokens = shlex.split(segment)
            except ValueError:
                continue
            if not tokens or tokens[0] not in _READER_COMMANDS:
                continue
            for token in tokens[1:]:
                if token == "SKILL.md" or token.endswith("/SKILL.md"):
                    path = Path(token)
                    if not path.is_absolute() and isinstance(args.get("workdir"), str):
                        path = Path(args["workdir"]) / path
                    return str(path)
    return None


_READER_COMMANDS = {"cat", "sed", "head", "tail", "less", "more", "awk", "grep", "rg", "nl", "bat"}


def _skill_tool_evidence(turn, args, index):
    """Recognize a Skill-loading tool call (Claude/Trae/OpenCode/Pi/Hermes naming)."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return None
    if not isinstance(args, dict):
        return None
    name = str(args.get("name") or args.get("skill") or args.get("skill_name")
               or args.get("skillName") or "").strip()
    if not name:
        return None
    for path, ref in index.items() if isinstance(index, dict) else ():
        if not isinstance(ref, dict) or ref.get("name") != name:
            continue
        target = Path(path)
        if not target.is_dir() or target.is_symlink() or not (target / "SKILL.md").is_file():
            continue
        if ref.get("installed_at", 0) > turn.start:
            continue
        try:
            if local_hash(target) != _local_digest(ref):
                continue
        except (OSError, ClientError):
            continue
        return {"name": ref["name"], "skill_id": ref.get("skill_id", ""), "version": ref.get("version")}
    return None


def _is_skill_tool(name):
    tool = name.rsplit(".", 1)[-1].casefold()
    return tool == "skill" or "skill" in tool


def skill_observer(profile):
    index = read_json(index_path(profile), {})

    def evidence(turn, name, args, result):
        if _is_skill_tool(name):
            ref = _skill_tool_evidence(turn, args, index)
            if ref is not None:
                return ref
        if not isinstance(path := _read_path(name, args), str) or Path(path).name != "SKILL.md":
            return None
        path = Path(path).expanduser()
        if not path.is_absolute():
            path = Path(turn.cwd) / path
        path = path.resolve()
        ref = index.get(str(path.parent))
        if not ref or ref["installed_at"] > turn.start:
            return None
        entry = {k: ref[k] for k in ("name", "skill_id")}
        try:
            if local_hash(path.parent) != _local_digest(ref):
                return None
            expected = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError, ClientError):
            return None
        observed = text_blocks(result)
        # Claude Read adds line numbers; Codex exec_command may add an output header.
        observed = re.sub(r"(?m)^\s*\d+\t", "", observed)
        if "\nOutput:\n" in observed:
            observed = observed.split("\nOutput:\n", 1)[1]
        if name.casefold() == "read" and re.match(r"^Read file [^\n]+, lines 1-\d+\n", observed):
            _, body = observed.split("\n", 1)
            if all(re.match(r"^\d+: ", line) for line in body.splitlines()):
                observed = re.sub(r"(?m)^\d+: ", "", body)
        if expected and observed.strip() == expected:
            entry["version"] = ref["version"]
        return entry

    return evidence


def skill_dest(profile, runtime):
    """Resolve the Skills directory a runtime reads (profile override, then default)."""
    try:
        cfg = read_json(profile_key(profile) / "config.json", {})
        dests = obj(obj(cfg.get("features")).get("team_skills")).get("dests")
        dest = obj(dests).get(runtime) if isinstance(dests, dict) else None
        if isinstance(dest, str) and dest.strip():
            return Path(dest).expanduser()
    except (OSError, ClientError):
        pass
    try:
        return default_skill_dir(runtime)
    except ClientError:
        return None


def injected_skills(profile, runtime="trae", *, skill_root=None):
    """Resolve team Skills exposed in the runtime's prompt catalog for a turn."""
    index = read_json(index_path(profile), {})
    root = Path(skill_root) if skill_root else skill_dest(profile, runtime)
    if root is None:
        return lambda _turn: []
    try:
        root = root.expanduser().resolve()
    except OSError:
        pass
    entries = []
    for path, ref in index.items() if isinstance(index, dict) else ():
        if not isinstance(ref, dict) or ref.get("name") == "te-connect":
            continue
        try:
            target = Path(path).resolve()
        except OSError:
            continue
        if target.parent != root:
            continue
        entries.append((float(ref.get("installed_at") or 0), str(ref.get("name") or target.name)))

    def lookup(turn):
        return sorted({name for installed_at, name in entries if installed_at <= turn.start})

    return lookup


def fetch(api, profile, skill_root=None, *, names=None, preview=False):
    from .local import config

    cfg = config(profile)
    # A managed install is revalidated every time, including local edits and missing files.
    _, _, payload = api.request("GET", "/sync/skills", query={"user_id": cfg["user_id"]})
    bundles = obj(payload).get("skills")
    if not isinstance(bundles, list):
        raise ClientError("Unexpected Skill catalog response")
    if skill_root is None:
        return [{k: bundle[k] for k in ("name", "skill_id", "version", "tree_sha256", "description")}
                for bundle in bundles]
    retired = payload.get("retired_skills")
    if "retired_skills" not in payload:  # Servers predating ordinary deletion notices.
        legacy = payload.get("retired_by_merge", [])
        if not isinstance(legacy, list):
            raise ClientError("Unexpected legacy Skill retirement list")
        retired = [{**obj(r), "reason": "merged"} for r in legacy]
    if not isinstance(retired, list):
        raise ClientError("Unexpected Skill retirement list")
    return install(profile, skill_root, bundles, names=names, preview=preview, retired=retired)


def configured_dests(cfg):
    """Return the runtime -> Skill directory map saved by configure/UI."""
    settings = (cfg.get("features") or {}).get("team_skills") or {}
    if settings.get("mode") == "off":
        return {}
    dests = settings.get("dests")
    if isinstance(dests, dict):
        chosen = {str(runtime): str(path) for runtime, path in dests.items() if path}
        if chosen:
            return chosen
    if settings.get("dest"):
        runtimes = cfg.get("runtimes") if isinstance(cfg.get("runtimes"), list) else None
        runtime = (runtimes or [cfg.get("runtime") or "codex"])[0]
        return {runtime: str(settings["dest"])}
    return {}


def sync_configured(profile, api, *, now=None, interval=300):
    """Periodically refresh published team Skills when the profile enables auto sync."""
    from .local import config

    cfg = config(profile)
    settings = (cfg.get("features") or {}).get("team_skills") or {}
    dests = configured_dests(cfg)
    if settings.get("mode") != "auto" or not dests:
        return None
    base = profile_key(profile)
    state_path = base / "skills-sync.json"
    now = time.time() if now is None else now
    state = read_json(state_path, {}) or {}
    if now - float(state.get("last_attempt") or 0) < interval:
        return None
    results = []
    errors = []
    per_dest = {}
    for runtime, dest in dests.items():
        try:
            installed = fetch(api, profile, Path(dest))
            per_dest[runtime] = [{key: item[key] for key in ("name", "version", "state", "local_name") if key in item}
                                 for item in installed]
            results.extend({**item, "runtime": runtime} for item in per_dest[runtime])
        except (ClientError, OSError) as exc:
            errors.append(f"{runtime}: {exc}")
    if errors and not results:
        state = {"last_attempt": now, "error": "; ".join(errors)[:240],
                 "last_success": state.get("last_success")}
        atomic_json(state_path, state)
        return {"error": state["error"]}
    state = {"last_attempt": now, "last_success": now, "result": results, "dests": per_dest}
    if errors:
        state["warnings"] = errors
    atomic_json(state_path, state)
    return state


def entrypoint_files():
    import sys
    from importlib.resources import files as resources

    skill = resources("teamEvolver.client").joinpath("skill")
    contents = {"SKILL.md": skill.joinpath("SKILL.md").read_bytes()}
    for ref in skill.joinpath("references").iterdir():
        if ref.name.endswith(".md"):
            contents[f"references/{ref.name}"] = ref.read_bytes()
    # A portable client installs an equally portable Skill; a wheel user already has the te command.
    from .update_state import seed

    archive = seed() if seed().is_file() else Path(sys.argv[0]).resolve()
    if archive.suffix == ".pyz" and archive.is_file():
        contents["scripts/te.pyz"] = archive.read_bytes()
    return contents


def entrypoint_record(contents):
    return {"name": "te-connect", "skill_id": fingerprint("te-connect"), "version": 1,
            "tree_sha256": hash_tree(contents)}


def install_entrypoint(profile, runtime, target):
    contents = entrypoint_files()
    bundle = {**entrypoint_record(contents), "files": [
                  {"path": k, "content_b64": base64.b64encode(v).decode()} for k, v in contents.items()]}
    return install(profile, target or default_skill_dir(runtime), [bundle], entrypoint=True)


def refresh_entrypoint(profile, target, is_release_copy, *, known_hashes):
    """Refresh a filesystem copy only when its full tree is recognized."""
    from .capture import exclusive

    with (exclusive(home() / "skill-destinations.lock", wait=True),
          exclusive(profile_key(profile) / "skills.lock")):
        current = local_files(target)
        before = hash_tree(current)
        contents = entrypoint_files()
        if "LICENSE.txt" in current:
            contents["LICENSE.txt"] = current["LICENSE.txt"]
        record = entrypoint_record(contents)
        if before not in known_hashes and not is_release_copy(current):
            raise ClientError("Skill has local changes or has no verified release match")
        if before != record["tree_sha256"]:
            _replace(target, contents, expected={"tree_sha256": before})
        index = read_json(index_path(profile), {})
        if index.get(str(target), {}).get("tree_sha256") != record["tree_sha256"]:
            index[str(target)] = {**record, "installed_at": time.time()}
            atomic_json(index_path(profile), index)
        return before != record["tree_sha256"]
