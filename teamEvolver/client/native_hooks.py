"""Install the optional local runtime adapters without changing unrelated hooks."""

import hashlib
import json
import os
import tempfile
from pathlib import Path

from .local import ClientError, atomic_json, home, profile_key, read_json

ZCODE_EVENTS = ("UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop")


def qoder_home():
    international = os.environ.get("QODER_CLI_HOME")
    domestic = os.environ.get("QODERCN_CLI_HOME")
    parent = Path(international or domestic or Path.home()).expanduser()
    name = os.environ.get("QODER_CONFIG_DIR_NAME") or os.environ.get("QODERCN_CONFIG_DIR_NAME")
    use_domestic = not international and (domestic or ((parent / ".qoder-cn").is_dir()
                                                       and not (parent / ".qoder").exists()))
    default = ".qoder-cn" if use_domestic else ".qoder"
    return Path(os.environ.get("QODER_CONFIG_DIR") or os.environ.get("QODERCN_CONFIG_DIR")
                or parent / (name or default)).expanduser()


def pi_home():
    return Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".pi" / "agent").expanduser()


def hermes_home():
    return Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()


def kimi_home():
    return Path(os.environ.get("KIMI_CODE_HOME") or Path.home() / ".kimi-code").expanduser()


def zcode_home():
    return Path.home() / ".zcode"


def opencode_home():
    return Path(os.environ.get("OPENCODE_CONFIG_DIR")
                or Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode").expanduser()


def default_path(runtime):
    return {
        "codex": lambda: Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "hooks.json",
        "claude-code": lambda: Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json",
        "qoder": lambda: qoder_home() / "settings.json",
        "cursor": lambda: Path.home() / ".cursor" / "hooks.json",
        "zcode": lambda: zcode_home() / "cli" / "config.json",
        "kimi-code": lambda: kimi_home() / "config.toml",
        "opencode": lambda: opencode_home() / "plugins",
        "pi-agent": lambda: pi_home() / "extensions",
        "hermes-agent": lambda: hermes_home() / "plugins",
    }[runtime]()


JS_BRIDGE = """// Managed by TeamEvolver capture. Do not edit.
import { spawn, spawnSync } from "node:child_process";
import { realpathSync } from "node:fs";
const command = __COMMAND__;
const env = { ...process.env, TEAMEVOLVER_CLIENT_HOME: __HOME__ };
function call(args, data) {
  const child = spawnSync(command[0], [...command.slice(1), ...args], {
    env, input: data === undefined ? undefined : JSON.stringify(data), stdio: ["pipe", "ignore", "ignore"],
    timeout: 5000,
  });
  return child.status === 0;
}
function sameDirectory(a, b) {
  try { return realpathSync(a) === realpathSync(b); } catch { return false; }
}
"""

PI = """
export default function (pi) {
  pi.on("agent_settled", (event, ctx) => {
    if (event.aborted) return;
    const header = ctx.sessionManager.getHeader();
    if (!header || !sameDirectory(header.cwd, ctx.cwd) || !call(["--check", ctx.cwd])) return;
    const branch = ctx.sessionManager.getBranch().map(({ id, type, parentId, timestamp, message }) => {
      const row = { id, type, parentId, timestamp };
      if (type === "message" && ["user", "assistant", "toolResult"].includes(message?.role)) {
        const { role, content, timestamp, stopReason, toolCallId, isError } = message;
        row.message = { role, timestamp, stopReason, toolCallId, isError, content: Array.isArray(content)
          ? content.filter(({ type }) => ["text", "toolCall"].includes(type)) : content };
      }
      return row;
    });
    call([], { id: header.id, cwd: ctx.cwd, rows: [{ ...header, te_active_branch: true }, ...branch] });
  });
}
"""

OPENCODE = """
import { Plugin } from "@opencode/plugin";
export default Plugin.define({
  id: __PLUGIN_ID__,
  async setup(ctx) {
    await ctx.session.hook("experimental.idle", async ({ sessionID, background }) => {
      if (background.length !== 0) return;
      try {
        const session = await ctx.session.get({ sessionID });
        const cwd = session.location.directory;
        if (session.parentID || session.fork || !sameDirectory(cwd, ctx.location.directory)
            || !call(["--check", cwd])) return;
        // Use the current OpenCode binary's public export command after the idle row is durable.
        const child = spawn(command[0], [...command.slice(1), "--opencode-export", process.execPath,
          sessionID, cwd, String(Date.now())], { env, detached: true, stdio: "ignore" });
        child.on("error", () => {});
        child.unref();
      } catch {}
    });
  },
});
"""

HERMES = '''# Managed by TeamEvolver capture. Do not edit.
import os
import shutil
import subprocess
import sys
from pathlib import Path

COMMAND = __COMMAND__
CLIENT_HOME = __HOME__

def register(ctx):
    projects = {}

    def start(session_id, platform, **kwargs):
        if platform == "cli":
            cwd = os.getcwd()
            if subprocess.run([*COMMAND, "--check", cwd],
                              env={**os.environ, "TEAMEVOLVER_CLIENT_HOME": CLIENT_HOME},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5).returncode == 0:
                projects[session_id] = cwd

    def end(session_id, completed, interrupted, platform, **kwargs):
        cwd = projects.get(session_id)
        if platform != "cli" or not completed or interrupted or cwd != os.getcwd():
            return
        executable = Path(sys.executable).with_name("hermes")
        if not executable.is_file():
            executable = shutil.which("hermes")
        if executable:
            subprocess.Popen([*COMMAND, "--hermes-export", str(executable), session_id, cwd],
                             env={**os.environ, "TEAMEVOLVER_CLIENT_HOME": CLIENT_HOME},
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)

    ctx.register_hook("on_session_start", start)
    ctx.register_hook("on_session_end", end)
'''


def _write_managed(path, content, *, remove, owned):
    encoded = content.encode("utf-8")
    target = str(path.resolve())
    digest = hashlib.sha256(encoded).hexdigest()
    if path.is_symlink():
        raise ClientError(f"Adapter path {path} is a symlink")
    if path.exists():
        if not path.is_file() or path.stat().st_size > 128 * 1024:
            raise ClientError(f"Adapter path {path} is not a managed file")
        existing = hashlib.sha256(path.read_bytes()).hexdigest()
        if existing not in {owned.get(target), digest}:
            raise ClientError(f"Adapter path {path} has local changes; check it before replacing the file")
        if remove:
            path.unlink()
        elif existing == digest:
            owned[target] = digest
            return
    if remove:
        owned.pop(target, None)
        return
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".te-adapter-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    owned[target] = digest


def _cursor(path, command, remove):
    if path.exists() or not remove:
        doc = read_json(path, {"version": 1, "hooks": {}})
        if (not isinstance(doc, dict) or doc.get("version", 1) != 1
                or not isinstance(doc.get("hooks", {}), dict)):
            raise ClientError("Existing Cursor hooks need the version 1 object format")
        hooks = doc.setdefault("hooks", {})
        owned = {"command": command}
        changed = False
        for kind in ("beforeSubmitPrompt", "preToolUse", "postToolUse", "postToolUseFailure",
                     "afterAgentResponse", "stop"):
            entries = hooks.get(kind, [])
            if not isinstance(entries, list):
                raise ClientError(f"Existing Cursor {kind} hooks are not a list")
            if remove and owned in entries:
                left = [entry for entry in entries if entry != owned]
                if left:
                    hooks[kind] = left
                else:
                    hooks.pop(kind)
                changed = True
            elif not remove and owned not in entries:
                hooks[kind] = [*entries, owned]
                changed = True
        if changed:
            atomic_json(path, doc)


def _zcode(path, command, remove):
    doc = read_json(path, {})
    if not isinstance(doc, dict) or not isinstance(doc.get("hooks", {}), dict):
        raise ClientError("Existing ZCode config hooks must be an object")
    hooks = doc.setdefault("hooks", {})
    if not isinstance(hooks.get("events", {}), dict):
        raise ClientError("Existing ZCode hook events must be an object")
    events = hooks.setdefault("events", {})
    if not remove and hooks.get("enabled") is False and any(events.values()):
        raise ClientError("Enable Hooks in ZCode Settings before adding the TE Hook")
    entry = {"type": "command", "command": command, "timeoutMs": 10000}
    changed = False
    for event in ZCODE_EVENTS:
        groups = events.get(event, [])
        if not isinstance(groups, list):
            raise ClientError(f"Existing ZCode {event} hooks must be a list")
        updated = []
        for group in groups:
            items = group.get("hooks") if isinstance(group, dict) else None
            if remove and isinstance(items, list) and entry in items:
                remaining = [item for item in items if item != entry]
                if remaining:
                    updated.append({**group, "hooks": remaining})
            else:
                updated.append(group)
        if not remove and not any(isinstance(g, dict) and isinstance(g.get("hooks"), list)
                                  and entry in g["hooks"] for g in updated):
            updated.append({"hooks": [entry]})
            hooks["enabled"] = True
        if updated == groups:
            continue
        changed = True
        if updated:
            events[event] = updated
        else:
            events.pop(event, None)
    if changed:
        atomic_json(path, doc)


def _kimi_toml():
    try:
        import tomllib
    except ImportError:
        raise ClientError("Kimi hook configuration requires Python 3.11+ to validate TOML") from None
    return tomllib


def _kimi_block(profile, command, brand="TeamEvolver"):
    tag = f"{brand} Stop ({profile})"
    return (f"# BEGIN {tag}\n[[hooks]]\nevent = \"Stop\"\n"
            f"command = {json.dumps(command, ensure_ascii=False)}\ntimeout = 10\n# END {tag}\n")


def _kimi(path, profile, command, remove):
    if not path.exists() and remove:
        return
    toml = _kimi_toml()
    block = _kimi_block(profile, command)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    try:
        old = toml.loads(text)
        current = block if block in text else _kimi_block(profile, command, "teamEvolver")
        if current in text:
            if not remove and current == block:
                return
            updated = text.replace(current, "" if remove else block, 1)
        elif f"# BEGIN TeamEvolver Stop ({profile})" in text or f"# BEGIN teamEvolver Stop ({profile})" in text:
            raise ClientError("Kimi TE Hook has local changes; remove or update it in config.toml")
        elif remove:
            return
        else:
            updated = f"{text}\n\n{block}" if text else block
        new = toml.loads(updated)
        entry = {"event": "Stop", "command": command, "timeout": 10}
        prior_hooks = old.pop("hooks", [])
        next_hooks = new.pop("hooks", [])
        expected = [item for item in prior_hooks if item != entry] if remove else [*prior_hooks, entry]
        if new != old or next_hooks != expected:
            raise ClientError("Could not preserve existing Kimi Hook configuration")
    except (toml.TOMLDecodeError, TypeError):
        raise ClientError("Kimi config.toml needs valid TOML with [[hooks]] entries") from None
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".te-hook-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(updated)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def hook_present(runtime, path, command):
    if runtime == "kimi-code":
        entries = _kimi_toml().loads(path.read_text(encoding="utf-8")).get("hooks", [])
        return {"event": "Stop", "command": command, "timeout": 10} in entries
    doc = read_json(path, {})
    hooks = doc.get("hooks", {})
    return (hooks.get("enabled") is True and all(
        any(item.get("type") == "command" and item.get("command") == command and item.get("enabled") is not False
            for g in hooks.get("events", {}).get(event, []) if isinstance(g, dict)
            for item in g.get("hooks", []) if isinstance(item, dict))
        for event in ZCODE_EVENTS))


def install(runtime, profile, path, hook_command, client_argv, *, remove):
    state = profile_key(profile) / "native-adapter-files.json"
    result = {"runtime": runtime, "path": str(path), "action": "removed" if remove else "installed"}
    if runtime == "cursor":
        _cursor(path, hook_command, remove)
        return result
    if runtime == "zcode":
        _zcode(path, hook_command, remove)
        return result
    if runtime == "kimi-code":
        _kimi(path, profile, hook_command, remove)
        return result
    command = json.dumps(client_argv(profile, "capture", "adapter", "--runtime", runtime))
    slug = f"teamevolver-{profile}"
    source = {"opencode": JS_BRIDGE + OPENCODE, "pi-agent": JS_BRIDGE + PI, "hermes-agent": HERMES}[runtime]
    source = (source.replace("__PLUGIN_ID__", json.dumps(f"teamevolver.{profile}"))
              .replace("__HOME__", json.dumps(str(home()))).replace("__COMMAND__", command))
    owned = read_json(state, {})
    if runtime == "hermes-agent":
        path = path / slug
        manifest = f"name: {slug}\nversion: 1.0.0\ndescription: Queue authorized Hermes CLI Sessions for TeamEvolver.\n"
        _write_managed(path / "plugin.yaml", manifest, remove=remove, owned=owned)
        _write_managed(path / "__init__.py", source, remove=remove, owned=owned)
        if not remove:
            result["next_step"] = f"In the selected Hermes profile run: hermes plugins enable {slug}"
    else:
        path = path / f"{slug}.ts"
        _write_managed(path, source, remove=remove, owned=owned)
    atomic_json(state, owned)
    result["path"] = str(path)
    return result
