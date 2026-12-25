"""Local browser settings window for the TE coding Agent client."""

from __future__ import annotations

import hmac
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from . import capture, clipboard, configure, onboarding, package_config, runtime_logos
from .http import API, ApiError, require_ready
from .local import (
    ClientError,
    atomic_json,
    automatic_connection,
    capture_global_policy,
    capture_policy,
    connection_profiles,
    home,
    profile_key,
    read_json,
    runtime_capture_policy,
)
from .ui_html import HTML

DEFAULT_RUNTIMES = ("trae", "codex", "doubao-work")
LOCAL_HOST, LOCAL_PORT = "127.0.0.1", 17643


def _local_url():
    return f"http://{LOCAL_HOST}:{LOCAL_PORT}/"


def _settings_token():
    root = home()
    with capture.exclusive(root / "ui-token.lock", wait=True):
        path = root / "ui-access.json"
        token = read_json(path)
        if token is None:
            token = secrets.token_urlsafe(32)
            atomic_json(path, token)
        if not isinstance(token, str) or len(token) != 43 or not all(c.isascii() and (c.isalnum() or c in "-_")
                                                                    for c in token):
            raise ClientError("无法读取本机设置的访问凭据。")
        return token


def _settings_running(token):
    challenge = secrets.token_hex(16)
    request = Request(_local_url() + "api/ping?challenge=" + challenge)
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=.25) as response:
            proof = json.load(response)
            expected = hmac.digest(token.encode(), challenge.encode(), "sha256").hex()
            return isinstance(proof, str) and hmac.compare_digest(proof, expected)
    except (OSError, ValueError):
        return False


def start_local_settings(profile):
    """Start the user-local service independently of the browser and calling terminal."""
    profile_key(profile)
    token = _settings_token()
    if not _settings_running(token):
        argv = capture.client_argv(profile, "ui", "--serve")
        entry = Path(sys.argv[0]).resolve()
        if entry.suffix == ".pyz":
            # Start the running release even if the stored seed predates the UI service.
            argv[1] = str(entry)
        detach = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
                  if os.name == "nt" else {"start_new_session": True})
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, **detach)
        for _ in range(20):
            if _settings_running(token):
                break
            time.sleep(.1)
        else:
            if child.poll() is None:
                child.terminate()
            raise ClientError(f"本机设置未能启动，请检查端口 {LOCAL_PORT} 是否被占用。")
    return f"{_local_url()}?profile={profile}#access={token}"


def serve_local_settings(profile):
    profiles = connection_profiles()
    if profile == "default" and profiles and not any(item["profile"] == profile for item in profiles):
        profile = profiles[0]["profile"]
    handler = _handler_factory(profile, SimpleNamespace(persistent=True), _settings_token(),
                               None, {}, None, persistent=True)
    with ThreadingHTTPServer((LOCAL_HOST, LOCAL_PORT), handler) as server:
        server.serve_forever(poll_interval=.25)


def open_local_settings(profile):
    profiles = connection_profiles()
    if profile == "default" and profiles and not any(item["profile"] == profile for item in profiles):
        profile = profiles[0]["profile"]
    url = start_local_settings(profile)
    webbrowser.open(url, new=2)
    return {"url": _local_url(), "profile": profile}


def _local_path_label(value):
    if not value:
        return ""
    path = Path(value)
    home = Path.home()
    for root in (home, home.resolve()):
        if path.is_relative_to(root):
            return str(Path("~") / path.relative_to(root))
    return str(value)


def _saved_runtimes(cfg):
    runtimes = cfg.get("runtimes") if isinstance(cfg.get("runtimes"), list) else []
    valid = [runtime for runtime in runtimes if runtime in configure.RUNTIME_KEYS]
    if valid:
        return valid
    if cfg.get("runtime") in configure.RUNTIME_KEYS:
        return [cfg["runtime"]]
    return []


def _hook_installed(runtime, profile):
    if runtime not in capture.FILE_HOOK_RUNTIMES | capture.SNAPSHOT_RUNTIMES:
        return False
    try:
        path, command = capture.hook_config(runtime, profile=profile)
        if runtime in {"zcode", "kimi-code"}:
            from . import native_hooks

            return native_hooks.hook_present(runtime, path, command)
        if runtime in capture.SNAPSHOT_RUNTIMES:
            slug = f"teamevolver-{profile}"
            if runtime == "hermes-agent":
                return (path / slug / "__init__.py").is_file() and (path / slug / "plugin.yaml").is_file()
            return (path / f"{slug}.ts").is_file()
        doc = read_json(path, {}) or {}
        hooks = doc.get("hooks") if isinstance(doc, dict) else {}
        if runtime == "cursor":
            return {"command": command} in hooks.get("stop", []) if isinstance(hooks, dict) else False
        for groups in hooks.values() if isinstance(hooks, dict) else []:
            for group in groups if isinstance(groups, list) else []:
                if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                    continue
                if any(isinstance(hook, dict) and hook.get("command") == command for hook in group["hooks"]):
                    return True
    except (ValueError, OSError, TypeError, AttributeError):
        return False
    return False


def build_state(profile, project_hint=None, *, infer_project=True):
    """Return the redacted configuration view used by the local settings page."""
    base = profile_key(profile)
    cfg = read_json(base / "config.json", {}) or {}
    credential = read_json(base / "credential.json", {}) or {}
    features = cfg.get("features") or {}
    saved = _saved_runtimes(cfg)
    fresh = not cfg
    detected = configure._detect_runtimes(cfg) if cfg else configure._detect_runtimes({})
    project = configure.current_project(project_hint) if project_hint or infer_project else None
    team = features.get("team_skills") or {}
    dests = (team["dests"] if isinstance(team.get("dests"), dict)
             else {saved[0]: team["dest"]} if team.get("dest") and saved else {})
    runtime_options = []
    for key, label in configure.RUNTIMES:
        dest = configure.default_team_dest(key, features, saved)
        manual_import = key in configure.DESKTOP_IMPORT_RUNTIMES
        root = Path(dest) if dest else None
        if root is None:
            try:
                root = configure.bundles.default_skill_dir(key)
            except ClientError:
                root = None
        runtime_options.append({
            "key": key,
            "label": label,
            "dest": _local_path_label(dest),
            "hook_installed": _hook_installed(key, profile),
            "skill_installed": None if manual_import else bool(root and (root / "te-connect" / "SKILL.md").is_file()),
            "manual_import": manual_import,
            "reporting": ("skill" if key in configure.NO_HOOK_RUNTIMES
                          else "auto" if key in configure.WATCH_RUNTIMES else "hook"),
        })
    return {
        "profile": profile,
        "profiles": connection_profiles(),
        "routes": {runtime: automatic_connection(str(project), runtime=runtime)
                   for runtime in (saved or detected)} if project else {},
        "configured": bool(cfg.get("user_id")),
        "connection": {
            "url": cfg.get("url") or "",
            "tenant": cfg.get("tenant") or "",
            "tenant_name": cfg.get("tenant_name") or cfg.get("tenant") or "",
            "user_id": cfg.get("user_id") or "",
            "has_key": credential.get("token", "").startswith(("tevt_", "tevc_")),
        },
        "runtimes": list(DEFAULT_RUNTIMES) if fresh else saved,
        "detected": detected,
        "runtime_options": runtime_options,
        "project": _local_path_label(project) if project else None,
        "tool_content": cfg.get("tool_content") if cfg.get("tool_content") in {"text", "omit"} else "text",
        "features": {
            "capture": ({"mode": "auto", "scope": "global"} if fresh else
                        features.get("capture") or {"mode": "off", "scope": None}),
            "team_skills": {"mode": "auto" if fresh else team.get("mode") or "off",
                            "dests": {runtime: _local_path_label(path) for runtime, path in dests.items()}},
            "evolution": ({"contribute": True, "scope": "global"} if fresh else
                          features.get("evolution") or {"contribute": False, "scope": None}),
        },
        "authorized_projects": capture_policy(profile),
        "runtime_projects": runtime_capture_policy(profile),
        "global_capture": capture_global_policy(profile),
        "registration": cfg.get("registration") if isinstance(cfg.get("registration"), dict) else {},
        "capture_status": read_json(base / "capture-status.json", {}) or {},
        "skills_sync": read_json(base / "skills-sync.json", {}) or {},
    }


def _settings_state(profile, args):
    persistent = getattr(args, "persistent", False)
    state = (build_state(profile, getattr(args, "project", None), infer_project=False)
             if persistent else build_state(profile, getattr(args, "project", None)))
    bundle = package_config.member_package(args, state["connection"])
    if bundle:
        state["connection"].update(url=bundle["url"], tenant=bundle["tenant"])
        state["bundled_tenant"] = bundle.get("tenant_name") or bundle["tenant"]
    return state


def _project_from_payload(payload, args):
    raw = payload.get("project")
    if isinstance(raw, str) and raw.strip():
        return configure.current_project(Path(raw.strip()))
    hint = getattr(args, "project", None)
    return configure.current_project(hint) if hint or not getattr(args, "persistent", False) else None


def apply_payload(profile, payload, args=None, *, start_worker=None):
    """Validate and apply a JSON payload from the local settings page."""
    from . import __main__ as cli

    if not isinstance(payload, dict):
        raise ClientError("Invalid configuration request")
    start_worker = start_worker or cli.start_capture_worker
    base = profile_key(profile)
    previous = read_json(base / "config.json", {}) or {}
    bundle = package_config.prefill(args, previous)
    member_package = package_config.member_package(args, previous)
    existing_account = bool(bundle) and payload.get("account_mode") == "existing"
    account_password = str(payload.get("account_password") or "") if existing_account else None
    signup = bool(bundle) and not existing_account
    if signup:
        password = payload.get("account_password")
        configure.validate_new_password(password)
        if payload.get("confirm_password") != password:
            raise configure.AgentAccountError("两次输入的密码不同。")
    else:
        password = "" if member_package else str(payload.get("register_password") or "")
        if password and not 8 <= len(password) <= 128:
            raise ClientError("控制台登录密码长度需在 8 到 128 个字符之间")
    credential = read_json(base / "credential.json", {}) or {}
    project = _project_from_payload(payload, args)

    url_text = member_package["url"] if member_package else str(payload.get("url") or "").strip()
    tenant = member_package["tenant"] if member_package else str(payload.get("tenant") or "").strip()
    user_text = str(payload.get("user_id") or "").strip()
    if not url_text or not tenant:
        raise ClientError("TE 地址和租户 ID 必填")
    user_id = configure.explicit_user_id(user_text, previous)
    if member_package and previous.get("user_id", user_id) != user_id:
        raise configure.AgentUserIdError("本机已连接这个团队，请使用此前保存的 Agent 用户 ID。")
    target = SimpleNamespace(
        url=url_text, tenant=tenant,
        certificate=getattr(args, "certificate", None) if args is not None else None,
        fingerprint=(bundle or {}).get("fingerprint") or getattr(args, "fingerprint", None),
        user_id=user_id,
    )
    url, tenant, certificate, _ = onboarding.target_for(
        target, previous, allow_profile_change=True)
    try:
        require_ready(url, tenant, certificate)
    except ApiError as exc:
        if exc.code == "TLS_CERTIFICATE":
            raise ClientError("该 TE 使用私有 TLS 证书，请先在终端运行 configure --terminal 完成首次信任") from exc
        raise

    runtimes = payload.get("runtimes")
    if (not isinstance(runtimes, list) or not runtimes
            or any(not isinstance(item, str) or item not in configure.RUNTIME_KEYS for item in runtimes)
            or len(set(runtimes)) != len(runtimes)):
        raise ClientError("请至少选择一个有效的 Coding Agent Runtime")
    runtimes = [runtime for runtime in configure.RUNTIME_KEYS if runtime in runtimes]

    identity_changed = bool(previous) and (
        (url, tenant, user_id) != (previous.get("url"), previous.get("tenant"), previous.get("user_id")))
    raw_key = str(payload.get("key") or "").strip()
    saved_token = credential.get("token", "")
    if bundle:
        key = bundle["key"]
    elif raw_key:
        key = clipboard.tenant_key(raw_key)
    elif saved_token.startswith(("tevt_", "tevc_")) and not identity_changed:
        key = saved_token
    else:
        raise ClientError("请粘贴个人 Key 或租户 Key")
    api = API(url, tenant, token=key, certificate=certificate)
    try:
        configure._verify(api, tenant, user_id)
    except ApiError as exc:
        if exc.status in {401, 403}:
            raise ClientError("接入校验失败，请核对租户、控制台用户 ID 和 Key") from exc
        raise
    capture_payload = payload.get("capture") if isinstance(payload.get("capture"), dict) else {}
    capture_mode = capture_payload.get("mode") or "off"
    if capture_mode not in {"off", "manual", "auto"}:
        raise ClientError("无效的会话上报模式")
    capture_scope = capture_payload.get("scope") or "project"
    if capture_scope not in {"project", "global"}:
        raise ClientError("无效的自动上报范围")
    evolution_payload = payload.get("evolution") if isinstance(payload.get("evolution"), dict) else {}
    evolution_scope = evolution_payload.get("scope") or "none"
    if evolution_scope not in {"none", "project", "global"}:
        raise ClientError("无效的团队 Skill 自进化范围")
    if evolution_scope == "project" and project is None:
        raise ClientError("当前没有可用项目目录，请填写项目目录或改选不参与/全局")
    capture_mode, effective_scope, warnings = configure.resolve_capture(
        runtimes, capture_mode, capture_scope, evolution_scope, project)
    tool_content = payload.get("tool_content", previous.get("tool_content", "text"))
    if tool_content not in {"text", "omit"}:
        raise ClientError("无效的工具内容策略")

    team_payload = payload.get("team_skills") if isinstance(payload.get("team_skills"), dict) else {}
    team_mode = team_payload.get("mode") or "off"
    if team_mode not in {"off", "manual", "auto"}:
        raise ClientError("无效的团队 Skill 同步模式")
    raw_dests = team_payload.get("dests") if isinstance(team_payload.get("dests"), dict) else {}
    skill_dests = {}
    if team_mode != "off":
        saved_features = previous.get("features") or {}
        saved_runtimes = _saved_runtimes(previous)
        for runtime in runtimes:
            if (runtime in configure.DESKTOP_IMPORT_RUNTIMES and runtime in raw_dests
                    and not str(raw_dests[runtime] or "").strip()):
                continue
            value = str(raw_dests.get(runtime)
                        or configure.default_team_dest(runtime, saved_features, saved_runtimes)
                        or "").strip()
            if not value and runtime in configure.DESKTOP_IMPORT_RUNTIMES:
                continue
            if not value:
                raise ClientError(f"请填写 {configure.runtime_label(runtime)} 的团队 Skill 安装目录")
            path = Path(value).expanduser().resolve()
            if path.exists() and not path.is_dir():
                raise ClientError(f"{configure.runtime_label(runtime)} 的团队 Skill 路径不是目录")
            skill_dests[runtime] = str(path)

    features = {
        "capture": {"mode": capture_mode, "scope": effective_scope},
        "team_skills": {"mode": team_mode,
                        "dest": skill_dests.get(runtimes[0], "") if team_mode != "off" else "",
                        "dests": skill_dests if team_mode != "off" else {}},
        "evolution": {"contribute": evolution_scope != "none",
                      "scope": evolution_scope if evolution_scope != "none" else None},
    }
    pull = bool(payload.get("pull_skills", True))
    registration = configure.register_agent_user(
        api, user_id, password=password, runtimes=runtimes,
        project=project.name if project else "", username=configure.local_username(),
        machine=configure.local_machine(), new_member=signup,
        account_password=account_password)
    return configure.apply_profile(
        profile, previous, url=url, tenant=tenant, user_id=user_id, certificate=certificate,
        key=key, runtimes=runtimes, features=features, project=project, api=api,
        start_worker=start_worker, tool_content=tool_content, pull_team_skills=pull, warnings=warnings,
        registration=registration, tenant_name=(member_package or {}).get("tenant_name"))


def _handler_factory(profile, args, token, done, holder, start_worker, *, persistent=False):
    def args_for(selected):
        if persistent:
            cfg = read_json(profile_key(selected) / "config.json", {}) or {}
            # Older profiles may have only one explicitly authorized project.
            projects = set(capture_policy(selected)) | {
                path for paths in runtime_capture_policy(selected).values() for path in paths
            }
            project = cfg.get("setup_project") or (next(iter(projects)) if len(projects) == 1 else None)
            return SimpleNamespace(project=project, persistent=True)
        # Connection defaults belong to the profile that opened the wizard.
        return args if selected == profile else SimpleNamespace(project=getattr(args, "project", None))

    class Handler(BaseHTTPRequestHandler):
        server_version = "TELocalSetup/1.0"

        def log_message(self, format, *values):
            return

        def _send(self, status, body, content_type="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                             "connect-src 'self'; img-src data:; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self, allow_query=False):
            header = self.headers.get("X-TE-Token") or ""
            if hmac.compare_digest(header, token):
                return True
            if allow_query:
                query = parse_qs(urlsplit(self.path).query)
                supplied = (query.get("token") or [""])[0]
                return hmac.compare_digest(supplied, token)
            return False

        def _local_request(self):
            host = f"{LOCAL_HOST}:{self.server.server_port}"
            origin = self.headers.get("Origin")
            if self.headers.get("Host") == host and (origin is None or origin == f"http://{host}"):
                return True
            self._send(403, {"error": "仅允许从本机设置页面访问"})
            return False

        def do_GET(self):
            if not self._local_request():
                return
            parsed = urlsplit(self.path)
            if parsed.path == "/":
                query = parse_qs(parsed.query)
                supplied = (query.get("token") or [""])[0]
                if not persistent and not hmac.compare_digest(supplied, token):
                    self._send(403, {"error": "Invalid setup token"})
                    return
                page = (HTML.replace("__TE_TOKEN__", "" if persistent else token)
                        .replace("__TE_PERSISTENT__", str(persistent).lower())
                        .replace("__TE_RUNTIME_LOGOS__", runtime_logos.browser_logos()).encode("utf-8"))
                self._send(200, page, "text/html; charset=utf-8")
                return
            if parsed.path == "/api/ping" and persistent:
                challenge = (parse_qs(parsed.query).get("challenge") or [""])[0]
                if len(challenge) != 32 or any(c not in "0123456789abcdef" for c in challenge):
                    self._send(400, {"error": "Invalid challenge"})
                    return
                self._send(200, hmac.digest(token.encode(), challenge.encode(), "sha256").hex())
                return
            if parsed.path == "/api/connection" and persistent:
                if not self._authorized():
                    self._send(403, {"error": "请运行 te ui 打开本机设置"})
                    return
                selected = (parse_qs(parsed.query).get("profile") or [profile])[0]
                self._send(200, {"status": _connection_status(selected)})
                return
            if parsed.path == "/api/state":
                if not self._authorized():
                    self._send(403, {"error": "Invalid setup token"})
                    return
                try:
                    selected = (parse_qs(parsed.query).get("profile") or [profile])[0]
                    self._send(200, _settings_state(selected, args_for(selected)))
                except (ClientError, OSError) as exc:
                    self._send(400, {"error": str(exc)})
                return
            self._send(404, {"error": "Not found"})

        def do_POST(self):
            if not self._local_request():
                return
            parsed = urlsplit(self.path)
            if parsed.path == "/api/close":
                if persistent or not self._authorized(allow_query=True):
                    self._send(403, {"error": "Invalid setup token"})
                    return
                length = int(self.headers.get("Content-Length") or 0)
                body = {}
                if length and length <= 65536:
                    try:
                        body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                    except (ValueError, UnicodeError):
                        body = {}
                if holder.get("result") is not None and not body.get("applied", True):
                    pass
                self._send(200, {"ok": True})
                done.set()
                return
            if not self._authorized():
                self._send(403, {"error": "Invalid setup token"})
                return
            if parsed.path != "/api/apply":
                self._send(404, {"error": "Not found"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 512 * 1024:
                self._send(400, {"error": "Invalid request size"})
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(payload, dict):
                    raise ClientError("Invalid configuration request")
                selected = payload.get("profile", profile)
                if not isinstance(selected, str):
                    raise ClientError("Invalid profile name")
                selected_args = args_for(selected)
                result = apply_payload(selected, payload, selected_args, start_worker=start_worker)
                local_page = None
                if not persistent:
                    holder["result"] = result
                    try:
                        local_page = start_local_settings(selected)
                    except (OSError, ClientError) as exc:
                        result.setdefault("warnings", []).append(str(exc))
                state_args = SimpleNamespace(project=_project_from_payload(payload, selected_args),
                                             onboarding_bundle=getattr(selected_args, "onboarding_bundle", None),
                                             persistent=persistent)
                public_result = {key: value for key, value in result.items() if key != "completion_setup"}
                self._send(200, {"ok": True, "result": public_result,
                                 "local_page": local_page,
                                 "state": _settings_state(selected, state_args)})
            except configure.AgentUserIdError as exc:
                self._send(200, {"ok": False, "field": "user_id", "error": str(exc)})
            except configure.AgentAccountError as exc:
                self._send(200, {"ok": False, "field": "account_password", "error": str(exc)})
            except (ClientError, OSError, ValueError, UnicodeError) as exc:
                self._send(200, {"ok": False, "error": str(exc)})

    return Handler


def _connection_status(profile):
    try:
        base = profile_key(profile)
        cfg = read_json(base / "config.json", {}) or {}
        if not cfg.get("user_id"):
            return "unconfigured"
        token = (read_json(base / "credential.json", {}) or {}).get("token", "")
        if not token:
            return "unauthorized"
        api = API(cfg["url"], cfg["tenant"], token=token, certificate=cfg.get("certificate_pem"))
        configure._verify(api, cfg["tenant"], cfg["user_id"])
        return "connected"
    except ApiError as exc:
        return "unauthorized" if exc.status in {401, 403} else "unreachable"
    except (ClientError, OSError, KeyError):
        return "unreachable"


def configure_in_browser(args, *, start_worker=None):
    """Start a loopback-only settings page, open it, and wait for the user to finish."""
    profile = args.profile
    token = secrets.token_urlsafe(24)
    done = threading.Event()
    holder = {"result": None}
    handler = _handler_factory(profile, args, token, done, holder, start_worker)
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/?token={token}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.15}, daemon=True)
    thread.start()
    try:
        print(f"TE Coding Agent 配置窗口：{url}", file=sys.stderr, flush=True)
        print("如果浏览器没有自动打开，请把上面的地址复制到本机浏览器。", file=sys.stderr, flush=True)
        try:
            webbrowser.open(url, new=2)
        except Exception:
            pass
        deadline = time.monotonic() + 1800
        while not done.wait(0.2):
            if time.monotonic() >= deadline:
                raise ClientError("配置窗口等待超时；请重新运行 configure")
    finally:
        server.shutdown()
        server.server_close()
    result = holder.get("result")
    if result is None:
        raise ClientError("Configuration cancelled")
    return result
