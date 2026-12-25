"""Interactive guided setup for a coding Agent connection."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from . import bundles, capture, clipboard, discovery, onboarding, package_config
from .http import API, ApiError, ProbeError, require_ready
from .local import (
    ClientError,
    atomic_json,
    profile_key,
    project_path,
    read_json,
    set_runtime_capture_scope,
)

DOUBAO_WORK = "doubao-work"
QWENWORK = "qwenwork"
RUNTIMES = (
    ("codex", "Codex"),
    ("claude-code", "Claude Code"),
    ("deepseek-harness", "DeepSeek Harness"),
    ("trae", "Trae"),
    ("workbuddy", "WorkBuddy"),
    (DOUBAO_WORK, "豆包工作"),
    ("opencode", "OpenCode"),
    ("cursor", "Cursor"),
    (QWENWORK, "千问办公"),
    ("qoder", "Qoder"),
    ("hermes-agent", "Hermes Agent"),
    ("pi-agent", "Pi Agent"),
    ("zcode", "ZCode"),
    ("kimi-code", "Kimi Code"),
)
RUNTIME_KEYS = tuple(key for key, _ in RUNTIMES)
RUNTIME_LABELS = dict(RUNTIMES)
NO_HOOK_RUNTIMES = {"deepseek-harness", "trae", QWENWORK}
WATCH_RUNTIMES = {"workbuddy", DOUBAO_WORK}
DESKTOP_IMPORT_RUNTIMES = {DOUBAO_WORK, QWENWORK}
LOCAL_RULE_RUNTIMES = ("trae", "workbuddy")
TASK_COMPLETION_RULE = (
    "完成实质任务、准备最终回复时，或用户随后确认验收时，即使本轮未使用 te-connect，"
    "也要读取 te-connect 的 SKILL.md，执行其中的「Task completion reporting」检查。"
)
TASK_COMPLETION_LOCATIONS = {
    "trae": "Trae 的「设置 → 规则与记忆」",
    "workbuddy": "WorkBuddy 的项目指令",
    "deepseek-harness": "DeepSeek Harness 的常驻指令或项目指令（如支持）",
    DOUBAO_WORK: "豆包工作的任务偏好指令（使用本地电脑任务）",
    QWENWORK: "千问办公的常驻指令或项目指令（如支持）",
}


def _strip_label(value):
    text = value.strip()
    for prefix in ("TE_URL=", "TE_ADDRESS=", "TE_TENANT=", "TE_TENANT_ID=",
                   "TE_KEY=", "TE_TENANT_KEY="):
        if text.upper().startswith(prefix):
            return text[len(prefix):].strip()
    return text


class Prompts:
    """Small line-based terminal UI; works in any interactive terminal and tests."""

    def __init__(self, stream_in, stream_out):
        self.input = stream_in
        self.output = stream_out

    def write(self, text):
        self.output.write(text)
        self.output.flush()

    def _readline(self):
        line = self.input.readline()
        if line == "":
            raise ClientError("Configuration cancelled")
        return line.rstrip("\r\n")

    def text(self, label, default="", *, secret=False):
        if secret:
            return self._secret(label)
        suffix = f" [{default}]" if default else ""
        self.write(f"{label}{suffix}: ")
        return _strip_label(self._readline()) or default

    def secret(self, label):
        return self._secret(label)

    def _secret(self, label):
        stream = self.input
        try:
            interactive = bool(stream.isatty())
        except (AttributeError, OSError):
            interactive = False
        if interactive:
            try:
                import termios

                fd = stream.fileno()
                old = termios.tcgetattr(fd)
                new = list(old)
                new[3] &= ~termios.ECHO
                termios.tcsetattr(fd, termios.TCSADRAIN, new)
                try:
                    self.write(f"{label}: ")
                    value = self._readline().strip()
                finally:
                    termios.tcsetattr(fd, termios.TCSADRAIN, old)
                    self.write("\n")
                return _strip_label(value)
            except Exception:
                pass
        self.write(f"{label}: ")
        return _strip_label(self._readline())

    def choice(self, label, options, default=0):
        self.write(f"\n{label}\n")
        for index, (_, text) in enumerate(options, 1):
            self.write(f"  {index}. {text}\n")
        while True:
            raw = self.text(f"选择 [1-{len(options)}]", str(default + 1))
            try:
                index = int(raw) - 1
            except ValueError:
                index = -1
            if 0 <= index < len(options):
                return options[index][0]
            self.write("请输入有效序号。\n")

    def multi_choice(self, label, options, defaults=()):
        defaults = [key for key, _ in options if key in set(defaults)]
        self.write(f"\n{label}（可多选，输入序号如 1,2，all 全选）\n")
        for index, (_, text) in enumerate(options, 1):
            self.write(f"  {index}. {text}\n")
        hint = ",".join(str(index) for index, (key, _) in enumerate(options, 1) if key in defaults)
        while True:
            raw = self.text("选择", hint).strip()
            if raw.lower() in {"all", "全部", "*"}:
                return [key for key, _ in options]
            tokens = [part for part in raw.replace("，", ",").replace(" ", ",").split(",") if part]
            chosen = []
            for token in tokens:
                try:
                    index = int(token) - 1
                except ValueError:
                    if token in {key for key, _ in options} and token not in chosen:
                        chosen.append(token)
                    continue
                if 0 <= index < len(options) and options[index][0] not in chosen:
                    chosen.append(options[index][0])
            if chosen:
                return chosen
            self.write("请至少选择一个有效选项。\n")

    def confirm(self, label, default=True):
        hint = "Y/n" if default else "y/N"
        while True:
            raw = self.text(f"{label} [{hint}]", "").strip().lower()
            if not raw:
                return default
            if raw in {"y", "yes", "是"}:
                return True
            if raw in {"n", "no", "否"}:
                return False
            self.write("请输入 y 或 n。\n")


def _command_hint(profile, args):
    argv = ["configure"]
    if getattr(args, "project", None) is not None:
        argv += ["--project", str(args.project)]
    return shlex.join(capture.client_argv(profile, *argv))


def open_prompts(profile, args):
    if sys.stdin.isatty() and sys.stdout.isatty():
        return Prompts(sys.stdin, sys.stdout), lambda: None
    try:
        stream = open("/dev/tty", "r+", encoding="utf-8", buffering=1)
    except OSError:
        if sys.stdin.isatty():
            return Prompts(sys.stdin, sys.stdout), lambda: None
        raise ClientError(
            "No interactive terminal is available. Run this command in a terminal on this machine: "
            + _command_hint(profile, args)
        ) from None
    return Prompts(stream, stream), stream.close


def current_project(explicit):
    candidate = Path(explicit).expanduser() if explicit is not None else Path.cwd()
    if explicit is None:
        try:
            result = subprocess.run(
                ["git", "rev-parse", "--show-toplevel"], cwd=candidate, capture_output=True,
                text=True, timeout=3,
            )
            if result.returncode == 0 and result.stdout.strip():
                candidate = Path(result.stdout.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        return project_path(candidate)
    except ClientError:
        if explicit is not None:
            raise
        return None


def _detect_runtimes(previous):
    saved = previous.get("runtimes") if isinstance(previous, dict) else None
    if isinstance(saved, list):
        valid = [runtime for runtime in saved if runtime in RUNTIME_KEYS]
        if valid:
            return valid
    saved_runtime = previous.get("runtime") if isinstance(previous, dict) else None
    if saved_runtime in RUNTIME_KEYS:
        return [saved_runtime]
    detected = []
    if os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_ENTRYPOINT"):
        detected.append("claude-code")
    for runtime, binary in (("codex", "codex"), ("claude-code", "claude"), ("deepseek-harness", "dsh"),
                            ("opencode", "opencode"), ("cursor", "cursor"), ("qoder", "qodercli"),
                            ("hermes-agent", "hermes"), ("pi-agent", "pi"),
                            ("zcode", "zcode"), ("kimi-code", "kimi")):
        if shutil.which(binary) and runtime not in detected:
            detected.append(runtime)
    return detected or ["codex"]


def _detect_runtime(saved):
    return _detect_runtimes({"runtime": saved})[0]


def runtime_label(runtime):
    return RUNTIME_LABELS.get(runtime, runtime)


def _desktop_rule_path(runtime, profile, skill_root):
    profile_key(profile)  # Validate before using the name as part of a filename.
    edition = ".trae" if Path(skill_root).parent == Path.home() / ".trae" else ".trae-cn"
    directory = {"trae": Path.home() / edition / "user_rules",
                 "workbuddy": Path.home() / ".codebuddy" / "rules"}[runtime]
    return directory / f"te-connect-{profile}.md"


def _desktop_rule_bodies(runtime, profile):
    label = {"trae": "TRAE", "workbuddy": "WorkBuddy"}[runtime]
    current = f"# TE 任务收尾（{profile}）\n\n{TASK_COMPLETION_RULE}\n"
    # Older clients wrote a longer trigger. Keep recognizing unedited copies.
    legacy = (
        f"# TE 任务收尾（{profile}）\n\n"
        f"在 {label} 中完成实质任务、准备最终答复时，或用户随后确认验收时，即使本轮没有用团队 Skill，"
        "也要打开 te-connect 的 SKILL.md，执行 Session 上报检查。"
        f"仅使用本任务对应的连接（此规则的 profile：`{profile}`）；多连接归属不明时不提交。"
        f"在客户端用 `--profile {profile} status` 核对身份、{runtime} 自动上报与授权范围，"
        "符合条件才按 Skill 提交尚未上报的已完成交互。`--project` 填实际项目目录，不能填主目录。"
        "核对提交回执；没有新增交互时跳过。\n"
    )
    return current.encode(), legacy.encode()


def desktop_reporting_rule(runtime, profile, skill_root, *, enabled):
    """Maintain only our own global rule; never replace a user's edits."""
    path = _desktop_rule_path(runtime, profile, skill_root)
    current, legacy = _desktop_rule_bodies(runtime, profile)
    if path.is_symlink():
        raise ClientError(f"保留已有规则链接：{path}")
    if path.exists():
        if not path.is_file() or path.read_bytes() not in (current, legacy):
            raise ClientError(f"保留已有同名规则，请在 {runtime_label(runtime)} 设置中核对：{path}")
        if not enabled:
            path.unlink()
    elif enabled:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as out:
            out.write(current)
    return path


def has_desktop_reporting_rule(runtime, profile, skill_root):
    path = _desktop_rule_path(runtime, profile, skill_root)
    try:
        return not path.is_symlink() and path.is_file() and path.read_bytes() in _desktop_rule_bodies(runtime, profile)
    except OSError:
        return False


def completion_setup(profile, cfg, skill_reporting):
    """Give the configuring Agent the local handoff for each Skill runtime."""
    features = cfg.get("features") or {}
    runtimes = cfg.get("runtimes") or [cfg.get("runtime")]
    tools = {}
    for runtime in skill_reporting:
        setup = {"state": "agent_setup", "settings": TASK_COMPLETION_LOCATIONS[runtime]}
        if runtime in LOCAL_RULE_RUNTIMES:
            root = default_team_dest(runtime, features, runtimes) or bundles.default_skill_dir(runtime)
            skill = Path(root) / "te-connect" / "SKILL.md"
            if skill.is_file() and has_desktop_reporting_rule(runtime, profile, root):
                setup.update(state="rule_written", rule=str(_desktop_rule_path(runtime, profile, root)),
                             skill=str(skill))
            else:
                setup.update(state="needs_repair", skill=str(skill))
        elif runtime in DESKTOP_IMPORT_RUNTIMES:
            setup["skill_import"] = "verify_in_app"
        elif runtime == "deepseek-harness":
            watch_root = (cfg.get("transcript_roots") or {}).get(runtime)
            if isinstance(watch_root, str) and watch_root and Path(watch_root).is_dir():
                setup.update(state="watch_configured", source_root=watch_root)
        tools[runtime] = setup
    for runtime in runtimes:
        if runtime not in WATCH_RUNTIMES:
            continue
        roots = [str(path) for path in capture.runtime_roots(runtime) if Path(path).expanduser().is_dir()]
        tools[runtime] = {"state": "auto_capture", "settings": TASK_COMPLETION_LOCATIONS.get(runtime, ""),
                          "source_roots": roots}
    if not tools:
        return {}
    return {"instruction": TASK_COMPLETION_RULE, "tools": tools}


def resolve_capture(runtimes, capture_mode, capture_scope, evolution_scope, project):
    """Validate effective capture scope; hook-less runtimes use Skill-triggered reporting."""
    warnings = []
    if capture_mode != "auto":
        return capture_mode, None, warnings
    effective_scope = "project" if evolution_scope == "project" else capture_scope
    if effective_scope not in {"project", "global"}:
        raise ClientError("Choose a valid automatic reporting scope")
    if effective_scope == "project" and project is None:
        raise ClientError("Project-scoped automatic reporting requires a project directory")
    return capture_mode, effective_scope, warnings


def default_team_dest(runtime, saved_features=None, saved_runtimes=None):
    settings = (saved_features or {}).get("team_skills") or {}
    dests = settings.get("dests") if isinstance(settings.get("dests"), dict) else {}
    if dests.get(runtime):
        return str(dests[runtime])
    legacy = settings.get("dest")
    if legacy and (not saved_runtimes or (len(saved_runtimes) == 1 and saved_runtimes[0] == runtime)):
        return str(legacy)
    try:
        return str(bundles.default_skill_dir(runtime))
    except ClientError:
        return ""


def local_username():
    import getpass

    try:
        return getpass.getuser()[:200]
    except (KeyError, OSError):
        return ""


def local_machine():
    import socket

    try:
        return socket.gethostname()[:200]
    except OSError:
        return ""


class AgentUserIdError(ClientError):
    """An ID validation error the wizard can show next to the user field."""


class AgentAccountError(ClientError):
    """An account-password error the wizard can show in the sign-in section."""


def validate_new_password(password):
    if not isinstance(password, str) or not password.strip() or not 8 <= len(password) <= 128:
        raise AgentAccountError("请设置 8 到 128 个字符的密码，不能全是空格。")


def explicit_user_id(user_text, previous):
    if not user_text:
        raise AgentUserIdError("请填写 Agent 用户 ID。")
    try:
        user_id = onboarding.local_user_id(
            SimpleNamespace(user_id=user_text), previous, allow_profile_change=True)
    except ClientError as exc:
        raise AgentUserIdError("请使用汉字、字母或数字开头和结尾，中间可用短横线、下划线或点。") from exc
    if not (user_id[0].isalnum() and user_id[-1].isalnum()) or "@" in user_id:
        raise AgentUserIdError("请使用汉字、字母或数字开头和结尾，中间可用短横线、下划线或点。")
    return user_id


def register_agent_user(api, user_id, *, password="", runtimes=None, project="", username="", machine="",
                        new_member=False, account_password=None):
    """Ensure the Agent user exists in TE and has an active membership via the tenant Key."""
    payload = {"user_id": user_id}
    if new_member:
        validate_new_password(password)
    if account_password is not None:
        if not isinstance(account_password, str) or not 1 <= len(account_password) <= 1024:
            raise AgentAccountError("请填写已有 TE 账号的密码。")
        payload["password"] = account_password
    elif password:
        payload["password"] = password
    if runtimes:
        payload["runtimes"] = list(runtimes)
    if project:
        payload["project"] = str(project)
    if username:
        payload["username"] = username
    if machine:
        payload["machine"] = str(machine)
    try:
        action = "bind" if account_password is not None else "signup" if new_member else "register"
        _, _, result = api.request("POST", f"/internal/agents/users/{action}", body=payload)
    except ApiError as exc:
        if exc.status == 404:
            if account_password is not None:
                raise AgentAccountError("当前 TE 服务尚不支持账号密码接入，请联系管理员升级或使用个人 Key。") from exc
            if new_member:
                raise ClientError("当前 TE 服务不支持团队接入包注册，请联系团队管理员。") from exc
            return {"registered": False, "skipped": True,
                    "warning": "当前 TE 服务版本暂不支持自助注册用户，已跳过"}
        if exc.code == "USER_ID_TAKEN":
            raise AgentUserIdError("这个 Agent 用户 ID 已被使用。如果是你的账号，请选择「使用已有账号」。") from exc
        if exc.code == "INVALID_ACCOUNT_CREDENTIALS":
            raise AgentAccountError("账号或密码不正确。若账号未设置密码，请联系管理员。") from exc
        if exc.code == "USER_DISABLED":
            raise ClientError("该 TE 用户已被停用，请联系租户管理员恢复后再试") from exc
        if exc.code == "MEMBERSHIP_DISABLED":
            raise ClientError("你在该租户的成员资格已被停用，请联系租户管理员恢复后再试") from exc
        if new_member and exc.code in {"PASSWORD_REQUIRED", "PASSWORD_INVALID"}:
            raise AgentAccountError("请设置 8 到 128 个字符的密码，不能全是空格。") from exc
        if exc.code == "PASSWORD_INVALID":
            raise ClientError("控制台登录密码长度需在 8 到 128 个字符之间") from exc
        raise ClientError(f"自助注册 TE 用户失败：{exc.code}") from exc
    if (not isinstance(result, dict) or not result.get("registered")
            or (new_member and not (result.get("created") and result.get("membership_created")
                                    and result.get("password_set")))
            or (account_password is not None and result.get("created") is not False)):
        raise ClientError("TE 自助注册用户响应无效")
    return {
        "registered": True,
        "created": bool(result.get("created")),
        "membership_created": bool(result.get("membership_created")),
        "password_set": bool(result.get("password_set")),
        "tenant_id": result.get("tenant_id") or "",
        "user_id": user_id,
    }


def apply_profile(profile, previous, *, url, tenant, user_id, certificate, key, runtimes, features,
                  project, api, start_worker, tool_content=None, pull_team_skills=False, warnings=None,
                  registration=None, tenant_name=None):
    """Persist a validated profile, apply runtime hooks/scopes, and optionally start sync."""
    if not runtimes or any(runtime not in RUNTIME_KEYS for runtime in runtimes) or len(set(runtimes)) != len(runtimes):
        raise ClientError("Select at least one valid coding Agent runtime")
    policy = tool_content if tool_content is not None else previous.get("tool_content") or "text"
    if policy not in {"text", "omit"}:
        raise ClientError("Invalid tool content policy")
    warnings = list(warnings or [])
    base = profile_key(profile)
    cfg = {**previous, "url": url, "tenant": tenant, "user_id": user_id,
           "runtime": runtimes[0], "runtimes": list(runtimes),
           "tool_content": policy, "certificate_pem": certificate,
           "features": features, "configured_at": time.time()}
    if registration is not None:
        cfg["registration"] = registration
    if tenant_name:
        cfg["tenant_name"] = tenant_name
    elif (url, tenant) != (previous.get("url"), previous.get("tenant")):
        cfg.pop("tenant_name", None)
    if project:
        cfg["setup_project"] = str(project)
    elif (url, tenant) != (previous.get("url"), previous.get("tenant")):
        cfg.pop("setup_project", None)
    cfg.pop("expires_at", None)
    with capture.exclusive(base / "setup.lock", wait=True):
        current = read_json(base / "config.json", {}) or {}
        if current != previous and current != cfg:
            raise ClientError("Connection profile changed; rerun configure")
        atomic_json(base / "credential.json", {"token": key})
        atomic_json(base / "config.json", cfg)

    result = {
        "configured": True,
        "profile": profile,
        "connection": {"url": url, "tenant": tenant, "user_id": user_id},
        "runtime": runtimes[0],
        "runtimes": list(runtimes),
        "features": features,
        "project": str(project) if project else None,
        "warnings": warnings,
    }
    if cfg.get("registration") is not None:
        result["registration"] = cfg["registration"]
    capture_mode = features["capture"]["mode"]
    effective_scope = features["capture"].get("scope")
    hooks = []
    worker = None
    skill_reporting = [runtime for runtime in runtimes if runtime in NO_HOOK_RUNTIMES] if capture_mode == "auto" else []
    for runtime in set(previous.get("runtimes") or [previous.get("runtime")]) - set(runtimes):
        if runtime in RUNTIME_KEYS:
            set_runtime_capture_scope(profile, runtime, scope="off")
    if capture_mode == "auto":
        previous_capture = (previous.get("features") or {}).get("capture") or {}
        continuing = (all(previous.get(k) == cfg[k] for k in ("url", "tenant", "user_id"))
                      and previous_capture.get("mode") == "auto" and previous_capture.get("scope") == effective_scope)
        previous_runtimes = previous.get("runtimes") or [previous.get("runtime")]
        for runtime in runtimes:
            set_runtime_capture_scope(profile, runtime, scope=effective_scope, project=project,
                                      preserve_existing=continuing and runtime in previous_runtimes)
            if runtime not in NO_HOOK_RUNTIMES and runtime not in WATCH_RUNTIMES:
                try:
                    hooks.append(capture.install_hooks(runtime, profile))
                except (ClientError, OSError) as exc:
                    result["warnings"].append(f"{runtime_label(runtime)} 自动采集未安装：{exc}")
        worker = start_worker(profile, require_runtime_scope=True)
        result["capture_scope"] = effective_scope
    else:
        for runtime in runtimes:
            set_runtime_capture_scope(profile, runtime, scope="off")
            if runtime in capture.FILE_HOOK_RUNTIMES | capture.SNAPSHOT_RUNTIMES:
                try:
                    hook_path = capture.hook_config(runtime, profile=profile)
                    if hook_path[0].exists():
                        capture.install_hooks(runtime, profile, remove=True)
                except (ClientError, OSError):
                    pass
    result["hook"] = hooks[0] if len(hooks) == 1 else (hooks or None)
    result["hooks"] = hooks
    result["skill_reporting"] = skill_reporting

    entrypoints = {}
    destination_map = features["team_skills"].get("dests") or {}
    for runtime in runtimes:
        if runtime in DESKTOP_IMPORT_RUNTIMES:
            continue  # The desktop app imports the entrypoint; a team sync path does not prove installation.
        root = destination_map.get(runtime)
        if not root:
            try:
                root = str(bundles.default_skill_dir(runtime))
            except ClientError:
                root = ""
        if not root:
            continue
        try:
            installed = bundles.install_entrypoint(profile, runtime, Path(root))
            entrypoints[runtime] = (installed[0] if isinstance(installed, list) and installed else installed)
        except (ClientError, OSError) as exc:
            result["warnings"].append(f"安装 te-connect Skill 失败（{runtime_label(runtime)}）：{exc}")
    result["skill_entrypoints"] = entrypoints

    rule_errors = {}
    previous_runtimes = previous.get("runtimes") or [previous.get("runtime")]
    for runtime in LOCAL_RULE_RUNTIMES:
        if runtime not in runtimes and runtime not in previous_runtimes:
            continue
        previous_root = ((previous.get("features") or {}).get("team_skills") or {}).get("dests") or {}
        old_root = previous_root.get(runtime) or bundles.default_skill_dir(runtime)
        root = destination_map.get(runtime) or bundles.default_skill_dir(runtime)
        try:
            if runtime in previous_runtimes and Path(old_root) != Path(root):
                desktop_reporting_rule(runtime, profile, old_root, enabled=False)
            enabled = runtime in skill_reporting and bool(entrypoints.get(runtime))
            desktop_reporting_rule(runtime, profile, root, enabled=enabled)
        except (OSError, ClientError) as exc:
            rule_errors[runtime] = str(exc)

    result["completion_setup"] = completion_setup(profile, cfg, skill_reporting)
    if rule_errors:
        result["completion_setup"]["rule_errors"] = rule_errors

    team_mode = features["team_skills"]["mode"]
    dests = features["team_skills"].get("dests") or {}
    if team_mode != "off":
        if pull_team_skills:
            pulled = {}
            for runtime, dest in dests.items():
                try:
                    pulled[runtime] = bundles.fetch(api, profile, Path(dest))
                    result.setdefault("skill_aliases", []).extend(bundles.alias_messages(pulled[runtime]))
                except (ClientError, OSError) as exc:
                    result["warnings"].append(f"拉取团队 Skill 失败（{runtime}）：{exc}")
            result["team_skills"] = (next(iter(pulled.values()))
                                     if len(dests) == 1 and len(pulled) == 1 else pulled)
        if team_mode == "auto" and worker is None:
            try:
                worker = start_worker(profile, require_runtime_scope=True)
            except (ClientError, OSError) as exc:
                result["warnings"].append(f"团队 Skill 自动同步后台进程未启动：{exc}")
    result["worker"] = worker
    hook_runtimes = {row.get("runtime") for row in hooks if isinstance(row, dict)}
    if "codex" in hook_runtimes:
        result["next_steps"] = ["在 Codex 的 /hooks 中审阅并信任 TE 的 Stop Hook，然后开新会话生效。"]
    elif hooks:
        result["next_steps"] = ["新开一个 Agent 会话使 Hook 和配置生效。"]
    else:
        result["next_steps"] = ["运行 te status 查看已启用能力；新开 Agent 会话生效。"]
    result["next_steps"].extend(hook["next_step"] for hook in hooks
                                if hook.get("runtime") == "hermes-agent" and hook.get("next_step"))
    return result


def _verify(api, tenant, user_id):
    _, _, result = api.request("GET", "/internal/agents/context/describe", query={"user_id": user_id})
    subject = result.get("subject") if isinstance(result, dict) else None
    if not isinstance(subject, dict) or (subject.get("tenant_id"), subject.get("user_id")) != (tenant, user_id):
        raise ClientError("The TE response did not confirm the selected tenant and user ID")
    return result


def _ensure_ready(url, tenant, certificate, previous, prompts, args):
    policy = {}
    try:
        require_ready(url, tenant, certificate)
    except ApiError as exc:
        if exc.code != "TLS_CERTIFICATE" or certificate or previous:
            raise
        if discovery.eligible_for_first_use(url, policy):
            fingerprint, certificate = discovery.peer_certificate(url)
            require_ready(url, tenant, certificate)
            prompts.write(
                f"\nFirst connection to {url} (tenant {tenant}). Certificate SHA-256: {fingerprint}.\n"
                "The certificate is not signed by a trusted CA. Continue only if you trust this internal "
                "network and recognize this server.\n"
            )
            if not prompts.confirm("Trust this server for this profile?", False):
                raise ClientError("No trust was saved and no credentials were sent")
        else:
            prompts.write(
                "This TE uses a private certificate. Obtain its SHA-256 fingerprint from the TE administrator.\n"
            )
            pin = prompts.text("Verified TE certificate fingerprint (empty to stop)")
            if not pin:
                raise
            args.fingerprint = pin
            target = SimpleNamespace(url=url, tenant=tenant, certificate=None, fingerprint=pin,
                                     user_id=None)
            url, tenant, certificate, _ = onboarding.target_for(
                target, previous, policy=policy, allow_profile_change=True)
            require_ready(url, tenant, certificate)
    return url, tenant, certificate


def _token_key(raw):
    return clipboard.tenant_key(raw)


def configure(args, *, prompts=None, start_worker=None):
    package_config.configure_connection(args)
    if prompts is not None:
        return _run(args, prompts, start_worker=start_worker)
    if not getattr(args, "terminal", False):
        from . import ui
        return ui.configure_in_browser(args, start_worker=start_worker)
    prompts, close = open_prompts(args.profile, args)
    try:
        return _run(args, prompts, start_worker=start_worker)
    finally:
        close()


def _run(args, prompts, *, start_worker):
    from . import __main__ as cli

    start_worker = start_worker or cli.start_capture_worker
    base = profile_key(args.profile)
    previous = read_json(base / "config.json", {}) or {}
    bundle = package_config.prefill(args, previous)
    credential = read_json(base / "credential.json", {}) or {}
    project = current_project(getattr(args, "project", None))
    prompts.write("TE Coding Agent 配置向导（Key 输入不回显）\n")

    if bundle:
        url_text, tenant = bundle["url"], bundle["tenant"]
        prompts.write(f"已预填租户：{bundle.get('tenant_name') or tenant}（{tenant}） · {url_text}\n")
    else:
        url_text = prompts.text("TE 地址（从 TE 控制台复制）", previous.get("url", ""))
        tenant = prompts.text("租户 ID（从 TE 控制台复制）", previous.get("tenant", ""))
    if not url_text or not tenant:
        raise ClientError("TE address and tenant ID are required")
    existing_account = bool(bundle) and prompts.choice(
        "如何连接这个团队？", [("register", "注册新账号"), ("existing", "使用已有账号")],
    ) == "existing"
    user_text = prompts.text("Agent 用户 ID（必填，例如 zhangsan-design）", previous.get("user_id", ""))
    user_id = explicit_user_id(user_text, previous)
    if package_config.member_package(args, previous) and previous.get("user_id", user_id) != user_id:
        raise AgentUserIdError("本机已连接这个团队，请使用此前保存的 Agent 用户 ID。")

    target = SimpleNamespace(
        url=url_text, tenant=tenant,
        certificate=getattr(args, "certificate", None),
        fingerprint=(bundle or {}).get("fingerprint") or getattr(args, "fingerprint", None), user_id=user_id,
    )
    try:
        url, tenant, certificate, _ = onboarding.target_for(
            target, previous, allow_profile_change=True)
    except (ProbeError, ValueError) as exc:
        raise ClientError(str(exc)) from exc
    url, tenant, certificate = _ensure_ready(url, tenant, certificate, previous, prompts, args)

    identity_changed = bool(previous) and (
        (url, tenant, user_id) != (previous.get("url"), previous.get("tenant"), previous.get("user_id")))
    saved_token = credential.get("token", "")
    reuse_hint = saved_token.startswith(("tevt_", "tevc_")) and not identity_changed
    if bundle:
        key = bundle["key"]
    elif reuse_hint:
        raw = prompts.secret("接入 Key（直接回车复用，或粘贴新的个人或租户 Key）")
        key = _token_key(raw) if raw else saved_token
    else:
        key = ""
        while not key:
            raw = prompts.secret("个人或租户 Key（从 TE 控制台复制）")
            if not raw:
                prompts.write("接入 Key 不能为空。\n")
                continue
            try:
                key = _token_key(raw)
            except ClientError as exc:
                prompts.write(f"{exc}\n")
    api = None
    for attempt in range(3):
        try:
            api = API(url, tenant, token=key, certificate=certificate)
            _verify(api, tenant, user_id)
            break
        except ApiError as exc:
            if exc.status not in {401, 403} or attempt == 2:
                raise
            prompts.write("接入校验失败，请核对租户、控制台用户 ID 和 Key。\n")
            raw = prompts.secret("个人或租户 Key")
            key = _token_key(raw)
            if not key:
                raise ClientError("A TE tenant Key is required") from None
    assert api is not None

    detected = _detect_runtimes(previous)
    runtimes = prompts.multi_choice("使用哪些 coding Agent runtime？", list(RUNTIMES), defaults=detected)
    runtime = runtimes[0]

    saved_features = previous.get("features") or {}
    saved_capture = saved_features.get("capture") or {}
    capture_mode = prompts.choice(
        "会话上报方式：",
        [("off", "关闭自动上报（仍可按需手动上报）"),
         ("manual", "仅手动上报"),
         ("auto", "自动上报新会话")],
        default={"off": 0, "manual": 1, "auto": 2}.get(saved_capture.get("mode"), 0),
    )
    capture_scope = "project"
    if capture_mode == "auto":
        project_label = f"仅当前项目：{project}" if project else "仅当前项目（不可用，请选择全局或指定 --project）"
        capture_options = [("project", project_label), ("global", "本机所有项目")]
        default_scope = 0 if saved_capture.get("scope", "project") == "project" else 1
        while True:
            capture_scope = prompts.choice("自动上报范围：", capture_options, default=default_scope)
            if capture_scope != "project" or project is not None:
                break
            prompts.write("当前目录不是可授权的项目目录，请指定 --project，或选择本机所有项目。\n")

    saved_skills = saved_features.get("team_skills") or {}
    team_mode = prompts.choice(
        "团队 Skill 同步：",
        [("off", "不同步"), ("manual", "按需手动同步（te skills sync）"),
         ("auto", "自动同步已发布的团队 Skill")],
        default={"off": 0, "manual": 1, "auto": 2}.get(saved_skills.get("mode"), 0),
    )
    skill_dests = {}
    if team_mode != "off":
        saved_runtimes = _detect_runtimes(previous)
        for selected in runtimes:
            default_dest = default_team_dest(selected, saved_features, saved_runtimes)
            label = f"团队 Skill 安装目录（{runtime_label(selected)}）"
            if selected in DESKTOP_IMPORT_RUNTIMES:
                label += "（可留空跳过同步）"
            dest_text = prompts.text(label, default_dest)
            if not dest_text and selected in DESKTOP_IMPORT_RUNTIMES:
                continue
            if not dest_text:
                raise ClientError("A team Skill install directory is required")
            skill_dests[selected] = str(Path(dest_text).expanduser().resolve())
    skill_dest = skill_dests.get(runtime, "")

    saved_evolution = saved_features.get("evolution") or {}
    evolution_options = [("none", "不参与")]
    if project is not None:
        evolution_options.append(("project", f"参与：仅当前项目会话作为进化证据（{project}）"))
    evolution_options.append(("global", "参与：本机所有项目会话作为进化证据"))
    saved_evo = ("project" if saved_evolution.get("scope") == "project" and saved_evolution.get("contribute")
                 else "global" if saved_evolution.get("contribute") else "none")
    default_evo = next((i for i, (key, _) in enumerate(evolution_options) if key == saved_evo), 0)
    evolution_scope = prompts.choice("团队 Skill 自进化：", evolution_options, default=default_evo)

    capture_mode, effective_scope, warnings = resolve_capture(
        runtimes, capture_mode, capture_scope, evolution_scope, project)

    features = {
        "capture": {"mode": capture_mode, "scope": effective_scope},
        "team_skills": {"mode": team_mode, "dest": skill_dest if team_mode != "off" else "",
                        "dests": skill_dests if team_mode != "off" else {}},
        "evolution": {"contribute": evolution_scope != "none",
                      "scope": evolution_scope if evolution_scope != "none" else None},
    }
    runtime_text = ", ".join(runtime_label(item) for item in runtimes)
    tool_content = getattr(args, "tool_content", None)
    if tool_content not in {"text", "omit"}:
        tool_content = previous.get("tool_content") if previous.get("tool_content") in {"text", "omit"} else "text"
    tool_content_text = "完整（本地脱敏后上报参数与结果）" if tool_content == "text" else "仅工具名（不发送参数与结果）"
    prompts.write(
        f"\n配置摘要\n  TE: {url}  租户: {tenant}  用户: {user_id}  Runtime: {runtime_text}\n"
        f"  会话上报: {capture_mode}" + (f"（{effective_scope}）" if capture_mode == "auto" else "") + "\n"
        f"  工具内容: {tool_content_text}\n"
        f"  团队 Skill: {team_mode}" + (f" -> {skill_dests}" if team_mode != "off" else "") + "\n"
        f"  团队 Skill 自进化: {evolution_scope}\n"
    )
    if not prompts.confirm("确认写入以上配置并应用？", True):
        raise ClientError("Nothing applied")
    account_password = prompts.secret("已有 TE 账号密码") if existing_account else None
    password = ""
    if bundle and not existing_account:
        password = prompts.secret("设置账号密码（8 到 128 个字符）")
        validate_new_password(password)
        if prompts.secret("再次输入密码") != password:
            raise AgentAccountError("两次输入的密码不同。")
    registration = register_agent_user(
        api, user_id, password=password, runtimes=runtimes, project=project.name if project else "",
        username=local_username(), machine=local_machine(), new_member=bool(bundle) and not existing_account,
        account_password=account_password)

    result = apply_profile(
        args.profile, previous, url=url, tenant=tenant, user_id=user_id, certificate=certificate,
        key=key, runtimes=runtimes, features=features, project=project, api=api,
        start_worker=start_worker, tool_content=tool_content, pull_team_skills=False, warnings=warnings,
        registration=registration, tenant_name=(package_config.member_package(args, previous) or {}).get("tenant_name"))

    if skill_dests:
        pulled = None
        if prompts.confirm(f"现在拉取已发布的团队 Skill 到 {skill_dests}？", True):
            fetched = {}
            for selected, dest in skill_dests.items():
                try:
                    fetched[selected] = bundles.fetch(api, args.profile, Path(dest))
                    result.setdefault("skill_aliases", []).extend(bundles.alias_messages(fetched[selected]))
                except (ClientError, OSError) as exc:
                    result["warnings"].append(f"拉取团队 Skill 失败（{selected}）：{exc}")
            pulled = (next(iter(fetched.values()))
                      if len(skill_dests) == 1 and len(fetched) == 1 else fetched)
        result["team_skills"] = pulled
    return result
