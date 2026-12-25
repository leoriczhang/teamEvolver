"""Portable TE remote CLI. Run as `te` or `python3 te.pyz`."""

import argparse
import getpass
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

from . import (
    bundles,
    capture,
    clipboard,
    configure,
    discovery,
    onboarding,
    operations,
    receipts,
    repair,
    reporting,
    transcripts,
    update_state,
    updater,
)
from .http import API, ApiError, require_ready
from .local import (
    ClientError,
    atomic_json,
    authorize_project,
    automatic_connection,
    capture_global_policy,
    capture_policy,
    config,
    connection_profiles,
    normalized_url,
    profile_key,
    project_path,
    read_json,
    runtime_capture_policy,
)


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def console(url, tenant, username, *, certificate=None):
    if not sys.stdin.isatty():
        raise ClientError("Console login requires an interactive human terminal")
    print(f"Sign in to TE at {url} (tenant {tenant}).", file=sys.stderr)
    username = username or input("TE console username: ").strip()
    if not username:
        raise ClientError("A TE console user is required")
    api = API(url, tenant, certificate=certificate)
    api.request("POST", "/api/auth/login", body={"username": username, "password": getpass.getpass("TE password: ")})
    return api


def logout(api):
    try:
        api.request("POST", "/api/auth/logout")
    except ClientError:
        pass


def tenant_key(a):
    """Secrets are accepted only on stdin or from an interactive hidden prompt."""
    if a.key_stdin and sys.stdin.isatty():
        raise ClientError("For terminal use, omit --key-stdin and paste the Key at the hidden prompt")
    if a.key_stdin:
        raw = sys.stdin.read(513)
    elif sys.stdin.isatty():
        raw = getpass.getpass("TE personal or tenant Key: ")
    else:
        raise ClientError("Provide the tenant Key via private --key-stdin or run setup in your terminal")
    return clipboard.tenant_key(raw)


def save_tenant_connection(a, previous, url, tenant, certificate, *, imported_key=None):
    base = profile_key(a.profile)
    key = imported_key if imported_key is not None else tenant_key(a)
    user_id = onboarding.local_user_id(a, previous)
    api = API(url, tenant, token=key, certificate=certificate)
    verify_identity(api, tenant, user_id)
    cfg = {**previous, "url": url, "tenant": tenant, "user_id": user_id,
           "tool_content": a.tool_content or previous.get("tool_content", "text"),
           "certificate_pem": certificate}
    cfg.pop("expires_at", None)
    with capture.exclusive(base / "setup.lock", wait=True):
        current = read_json(base / "config.json", {})
        if current != previous and current != cfg:
            raise ClientError("Connection profile changed; rerun setup")
        atomic_json(base / "credential.json", {"token": key})
        atomic_json(base / "config.json", cfg)
    return cfg


def clipboard_target(a):
    data = clipboard.parse(clipboard.read_clipboard())
    if ((a.url and normalized_url(a.url) != data["url"]) or (a.tenant and a.tenant != data["tenant"])):
        raise ClientError("The copied TE address or tenant does not match the requested connection")
    pin = data.get("fingerprint")
    if pin and (a.certificate or (a.fingerprint and discovery.normalize_fingerprint(a.fingerprint) != pin)):
        raise ClientError("The copied certificate fingerprint conflicts with the specified trust settings")
    a.url, a.tenant, a.fingerprint = data["url"], data["tenant"], pin or a.fingerprint
    return data["key"]


def setup(a):
    """Connect from explicit input; never authorize capture by default."""
    interactive = sys.stdin.isatty()
    if not interactive and not (a.key_stdin or a.clipboard):
        raise ClientError("Run setup in an interactive terminal, or use --clipboard or --key-stdin")
    if a.project is not None and not interactive:
        raise ClientError("Enabling Session capture requires confirmation in a human terminal")
    base = profile_key(a.profile)
    previous = read_json(base / "config.json", {})
    imported_key = clipboard_target(a) if a.clipboard else None
    if not interactive and (not (a.url or previous.get("url")) or not (a.tenant or previous.get("tenant"))):
        raise ClientError("Supply --url and --tenant when connecting with --key-stdin")
    if not a.url and not previous.get("url"):
        a.url = input("TE address (HTTP or HTTPS): ").strip()
    if not a.tenant and not previous.get("tenant"):
        a.tenant = input("TE tenant ID: ").strip()
    policy = {}
    url, tenant, certificate, _ = onboarding.target_for(a, previous, policy=policy)
    if not url or not tenant:
        raise ClientError("Provide the TE base URL and tenant ID")
    project = project_path(a.project) if a.project is not None else None
    if project is not None:
        capture.hook_config(a.runtime, profile=a.profile)
        acknowledge(f"Connect to {url}, tenant {tenant}, and enable background reporting under {project}? "
                    "This registers a local hook and starts a local worker. Historical turns are excluded.")
    try:
        require_ready(url, tenant, certificate)
    except ApiError as exc:
        if exc.code != "TLS_CERTIFICATE" or certificate or previous:
            raise
        if not interactive:
            if discovery.eligible_for_first_use(url, policy):
                raise ClientError("First-use confirmation requires a terminal; omit --key-stdin") from exc
            raise
        if discovery.eligible_for_first_use(url, policy):
            fingerprint, certificate = discovery.peer_certificate(url)
            # Verify hostname, expiration and possession with the fetched certificate before prompting.
            # This probe sends no credentials and never follows redirects.
            require_ready(url, tenant, certificate)
            print(f"First connection to {url} (tenant {tenant}). Certificate SHA-256: {fingerprint}.",
                  file=sys.stderr)
            print("The certificate is not signed by a trusted CA. An attacker could impersonate TE and read "
                  "your Key on this first connection. Continue only if you trust this internal network "
                  "and recognize this server; otherwise cancel and verify its fingerprint.", file=sys.stderr)
            if input("Trust this server for this profile? [y/N] ").strip().lower() not in {"y", "yes"}:
                raise ClientError("No trust was saved and no credentials were sent")
        else:
            print("This TE uses a private certificate. Obtain its SHA-256 fingerprint from the TE administrator.",
                  file=sys.stderr)
            a.fingerprint = input("Verified TE certificate fingerprint (empty to stop): ").strip()
            if not a.fingerprint:
                raise
            url, tenant, certificate, _ = onboarding.target_for(a, previous)
            require_ready(url, tenant, certificate)
    credential = read_json(base / "credential.json", {})
    reuse = bool(previous and credential.get("token", "").startswith(("tevt_", "tevc_"))
                 and not (a.key_stdin or a.clipboard))
    if reuse:
        try:
            verify_client(a.profile, {**previous, "certificate_pem": certificate})
        except ApiError as exc:
            if exc.status != 401:
                raise
            reuse = False
    if reuse:
        cfg = {**previous, "certificate_pem": certificate}
        cfg.pop("expires_at", None)
        if cfg != previous:
            atomic_json(base / "config.json", cfg)
    else:
        if imported_key is None:
            cfg = save_tenant_connection(a, previous, url, tenant, certificate)
        else:
            cfg = save_tenant_connection(a, previous, url, tenant, certificate, imported_key=imported_key)
    result = {"connected": True, "tenant": cfg["tenant"], "user_id": cfg["user_id"], "profile": a.profile}
    if project is None:
        return {**result, "capture_configured_by_setup": False}
    hook = capture.install_hooks(a.runtime, a.profile)
    with capture.exclusive(base / "capture-policy.lock", wait=True):
        authorize_project(a.profile, project, True)
    return {**result, "project": str(project), "hook": hook, "worker": start_capture_worker(a.profile)}


def verify_identity(api, tenant, user_id):
    _, _, result = api.request("GET", "/internal/agents/context/describe", query={"user_id": user_id})
    subject = result.get("subject") if isinstance(result, dict) else None
    if not isinstance(subject, dict) or (subject.get("tenant_id"), subject.get("user_id")) != (tenant, user_id):
        raise ClientError("The TE response did not confirm the selected tenant and user ID")
    return result


def verify_client(profile, cfg):
    return verify_identity(service_api(profile, cfg), cfg["tenant"], cfg["user_id"])


def worker_owns_lock(path):
    try:
        with capture.exclusive(path):
            return False
    except ClientError:
        return True


def start_capture_worker(profile, *, require_runtime_scope=False):
    """Start a worker for the explicitly authorized connection profile."""
    base = profile_key(profile)
    running = worker_owns_lock(base / "worker.lock")
    child = None if running else subprocess.Popen(
        capture.client_argv(profile, "capture", "run"), cwd=base,
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )
    # An older detached worker shares worker.lock, but does not understand runtime-specific rules.
    lock = base / ("worker-runtime-scope.lock" if require_runtime_scope else "worker.lock")
    for _ in range(20):
        if worker_owns_lock(lock):
            return "already-running" if running else "started"
        if child is not None and child.poll() is not None:
            break
        time.sleep(.1)
    if require_runtime_scope and worker_owns_lock(base / "worker.lock"):
        raise ClientError("An older TE capture worker is running. Stop it or restart the machine, then retry")
    raise ClientError("Capture worker did not start; use capture run to diagnose")


def service_api(profile, cfg=None):
    cfg = cfg or config(profile)
    credential = read_json(profile_key(profile) / "credential.json", {})
    if not credential.get("token"):
        raise ClientError("No client credential; run te connect")
    return API(normalized_url(cfg["url"]), cfg["tenant"], token=credential["token"],
               certificate=cfg.get("certificate_pem"))


def acknowledge(message):
    if not sys.stdin.isatty() or input(f"{message}\nType APPLY in a human terminal: ") != "APPLY":
        raise ClientError("Nothing applied; human confirmation is required")


def doctor(a, cfg):
    context = verify_client(a.profile, cfg)
    base = profile_key(a.profile)
    credential = read_json(base / "credential.json", {})
    tenant_key_configured = credential.get("token", "").startswith("tevt_")
    return {"profile": a.profile, "instance": cfg["url"], "tenant": cfg["tenant"], "user_id": cfg["user_id"],
            "authorized_projects": capture_policy(a.profile),
            "runtime_projects": runtime_capture_policy(a.profile), "tool_content": cfg.get("tool_content", "text"),
            "pending_markers": len(list((base / "capture-inbox").glob("*.json"))),
            "capture_status": read_json(base / "capture-status.json", {}),
            "pending_skill_reports": sum(1 for _ in (base / "report-outbox").glob("*.json")),
            "credential_type": "tenant_key" if tenant_key_configured else "personal_key",
            "expires_at": None if tenant_key_configured else cfg.get("expires_at"),
            "context": context, "runtime_adapters": {
                "codex": "hooks-or-skill-report", "claude-code": "hooks-or-skill-report",
                "deepseek-harness": "skill-report-or-jsonl-watch", "trae": "skill-report",
                "workbuddy": "skill-report", configure.DOUBAO_WORK: "skill-report",
                "qwenwork": "skill-report", "opencode": "v2-plugin", "pi-agent": "extension",
                "cursor": "desktop-generation-hooks", "qoder": "cli-transcript", "hermes-agent": "cli-plugin",
                "zcode": "native-turn-hooks", "kimi-code": "cli-wire-journal"}}


def project_capture(a):
    cfg = config(a.profile)
    if a.action == "enable":
        return enable_project_capture(a, cfg)
    if a.action == "projects":
        return {"projects": capture_policy(a.profile), "runtime_projects": runtime_capture_policy(a.profile),
                "global_runtimes": capture_global_policy(a.profile)}
    if a.action == "recent":
        cursor_dir = profile_key(a.profile) / "capture-cursors"
        entries = [read_json(path, {}) for path in cursor_dir.glob("*.json")]
        binding = [cfg["url"], cfg["tenant"], cfg["user_id"]]
        records = [read_json(path) for path in (profile_key(a.profile) / "session-receipts").glob("*/*.json")]
        history = {r["external_id"]: r for r in records if r.get("binding") == binding and r.get("accepted_at")}
        entries = [*history.values(), *(r for r in entries if r.get("external_id") not in history)]
        entries.sort(key=lambda item: item.get("accepted_at", 0), reverse=True)
        return {"receipts": [{k: row.get(k) for k in ("external_id", "ingestion_id", "accepted_at", "runtime",
                                                      "pre_authorization_turns")}
                             for row in entries[:20]]}
    if a.action in {"allow", "deny"}:
        if a.action == "allow":
            acknowledge(f"Enable background upload of new task prompts and replies under {a.project.resolve()}?")
        with capture.exclusive(profile_key(a.profile) / "capture-policy.lock", wait=True):
            projects = authorize_project(a.profile, a.project, a.action == "allow")
        return {"projects": projects, "runtime_projects": runtime_capture_policy(a.profile)}
    if a.action in {"install", "uninstall"}:
        if a.action == "install":
            acknowledge(f"Install TE lifecycle hooks for {a.runtime}? Only enabled projects can enqueue Sessions.")
        return capture.install_hooks(a.runtime, a.profile, scope=a.config, remove=a.action == "uninstall")
    if a.action == "source-root":
        root = a.directory.resolve(strict=True)
        if not root.is_dir() or root in {Path(root.anchor), Path.home().resolve()}:
            raise ClientError("Choose a dedicated transcript directory")
        acknowledge(f"Allow {a.runtime} capture to read transcript files from {root}?")
        cfg.setdefault("transcript_roots", {})[a.runtime] = str(root)
        if a.runtime in {"deepseek-harness", "workbuddy", "doubao-work"}:
            cfg["harness_watch_since"] = time.time()
        atomic_json(profile_key(a.profile) / "config.json", cfg)
        return {"runtime": a.runtime, "source_root": str(root)}
    if a.action == "flush":
        api = service_api(a.profile)
        return {**capture.drain(a.profile, api),
                "reconciliation": repair.sweep(a.profile, api, time.time(), force=True)}
    if a.action == "gaps":
        base = profile_key(a.profile)
        info = read_json(base / "capture-reconciliation.json", {})
        return {"checked_at": info.get("checked_at"), "outcome": info.get("outcome", {}), "sessions": [
            {**{k: v for k, v in state.items() if k != "stamp"},
             **{k: v for k, v in read_json(base / "capture-sources" / f"{marker}.json", {}).items()
                if k in ("runtime", "id", "path")}} for marker, state in info.get("files", {}).items()
            if state.get("before_authorization") or state.get("needs_review")],
            "recorded_issues": [read_json(p) for p in (base / "capture-issues").glob("*.json")]}
    if a.action == "run":
        base = profile_key(a.profile)
        if not 2 <= a.interval <= 300:
            raise ClientError("Capture interval must be between 2 and 300 seconds")
        with (capture.exclusive(base / "worker.lock"),
              capture.exclusive(base / "worker-runtime-scope.lock")):
            while True:
                updater.scheduled_check()
                try:
                    api = service_api(a.profile)
                    outcome = capture.drain(a.profile, api)
                    if repaired := repair.sweep(a.profile, api, time.time()):
                        outcome["reconciliation"] = repaired
                    skills_sync = None
                    try:
                        skills_sync = bundles.sync_configured(a.profile, api)
                    except (ClientError, OSError) as exc:
                        skills_sync = {"error": str(exc)}
                    if skills_sync is not None:
                        outcome["team_skills"] = skills_sync
                except ClientError as exc:
                    outcome = {"error": str(exc)}
                atomic_json(base / "capture-status.json", {"last_poll": time.time(), "outcome": outcome,
                                                           "client_release": updater.running_release()})
                report = {key: value for key, value in outcome.items() if key != "waiting"}
                if report:
                    emit(report)
                    sys.stdout.flush()
                if _worker_needs_restart():
                    break
                time.sleep(a.interval)
        # No upload is in flight and both worker locks have been released.
        argv = capture.client_argv(a.profile, "capture", "run", "--interval", str(a.interval))
        os.execv(argv[0], argv)


def _worker_needs_restart():
    entry = Path(sys.argv[0]).resolve()
    if entry.suffix != ".pyz":
        return False
    try:
        selected = update_state.active()
        return selected.is_file() and selected != entry
    except (ClientError, OSError):
        return False


def enable_project_capture(a, cfg):
    """Opt one project into future reporting using a verified saved connection."""
    if cfg["tenant"] != a.tenant:
        raise ClientError("The saved TE connection does not match the requested tenant")
    if a.runtime in capture.SNAPSHOT_RUNTIMES | capture.MANAGED_HOOK_RUNTIMES and not capture._runtime_auto(
            cfg, a.runtime):
        raise ClientError("Configure automatic reporting for this runtime before enabling a project")
    if not a.project.is_absolute():
        raise ClientError("Supply the absolute path of the one project to enable")
    project = project_path(a.project)
    verify_client(a.profile, cfg)
    try:
        hook = capture.install_hooks(a.runtime, a.profile)
        worker = start_capture_worker(a.profile, require_runtime_scope=True)
        with capture.exclusive(profile_key(a.profile) / "capture-policy.lock", wait=True):
            projects = authorize_project(a.profile, project, True, runtime=a.runtime)
    except PermissionError as exc:
        raise ClientError(f"Need permission to write the {a.runtime} Hook and start the TE capture worker") from exc
    return {"profile": a.profile, "instance": cfg["url"], "tenant": cfg["tenant"], "project": str(project),
            "authorized_since": projects[str(project)], "hook": hook, "worker": worker}


def session(a, cfg):
    if a.action == "reconcile":
        return receipts.reconcile(service_api(a.profile, cfg), a.profile, cfg, a)
    if a.action == "status":
        return service_api(a.profile, cfg).request("GET", "/api/session-intake/push-status",
                                                   query={"user_id": cfg["user_id"], "external_id": a.id})[2]
    if a.action == "report":
        return reporting.report_session(
            service_api(a.profile, cfg), a.profile, cfg,
            runtime=a.runtime, project=a.project, source=a.file)
    if a.action == "submit":
        body = read_json(a.preview)
        if not isinstance(body, dict) or body.get("binding") != [cfg["url"], cfg["tenant"], cfg["user_id"]]:
            raise ClientError("Preview belongs to a different TE profile or is missing")
        payload = transcripts.check_size(body.get("session"))
        if not isinstance(payload, dict) or (payload.get("runtime_context") or {}).get("user_id") != cfg["user_id"]:
            raise ClientError("Invalid Session preview")
        acknowledge(f"Upload the reviewed preview {a.preview.resolve()} to {cfg['tenant']} at {cfg['url']}?")
        with capture.exclusive(profile_key(a.profile) / "capture.lock", wait=True):
            if config(a.profile) != cfg:
                raise ClientError("Connection changed after preview confirmation")
            return receipts.submit_preview(service_api(a.profile, cfg), a.profile, cfg, body, a.preview)
    mode = cfg.get("tool_content", "text")
    if a.action == "preview-import":
        payload = transcripts.import_envelope(read_json(a.file), cfg["user_id"], mode)
    else:
        turns = transcripts.parse(a.file, a.runtime, a.id)
        if a.from_turn < 1 or (a.to_turn is not None and a.to_turn < a.from_turn):
            raise ClientError("Invalid completed-turn range")
        turns = [t for t in turns if t.start and t.completed >= t.start and any(t.prompts) and t.response]
        if a.to_turn is not None and a.to_turn > len(turns):
            raise ClientError(f"Only {len(turns)} completed turns; requested range is incomplete")
        turns = turns[a.from_turn - 1:a.to_turn]
        payload = transcripts.envelope(a.runtime, a.id, cfg["user_id"], turns,
                                       known=bundles.skill_observer(a.profile), tool_content=mode)
    if a.out.exists() or a.out.is_symlink():
        raise ClientError("Choose a new preview output file")
    doc = {"binding": [cfg["url"], cfg["tenant"], cfg["user_id"]], "session": payload}
    if a.action == "preview":
        source = payload["runtime_context"]["client_source_id"]
        from .local import fingerprint
        doc["batch_starts"] = ["te-client-" + fingerprint(cfg["user_id"], source, t.key) for t in turns]
    atomic_json(a.out, doc)
    receipts.journal(a.profile, cfg, payload, preview=a.out)
    return {"preview": str(a.out), "session_id": payload["session_id"], "turns": len(payload["turns"]),
            "tool_content": mode, "uploaded": False}


def skills(a, cfg):
    if a.action == "install-entrypoint":
        return bundles.install_entrypoint(a.profile, a.runtime, a.dest)
    api = service_api(a.profile, cfg)
    if a.action == "list":
        return bundles.fetch(api, a.profile)
    if a.action == "sync":
        explicit = getattr(a, "dest", None)
        if explicit is not None:
            dests = {cfg.get("runtime") or "codex": explicit}
        else:
            dests = bundles.configured_dests(cfg)
        if not dests:
            runtime = cfg.get("runtime") or "codex"
            try:
                dests = {runtime: bundles.default_skill_dir(runtime)}
            except ClientError:
                raise ClientError("No team Skill directory configured; run configure or pass --dest") from None
        results = {}
        for runtime, dest in dests.items():
            results[runtime] = bundles.fetch(api, a.profile, Path(dest), preview=getattr(a, "preview", False))
        return next(iter(results.values())) if len(results) == 1 else results
    if not a.preview and not a.name and not a.all:
        raise ClientError("Select --name or explicitly select --all to install published bundles")
    return bundles.fetch(api, a.profile, a.dest or bundles.default_skill_dir(a.runtime),
                         names=a.name, preview=a.preview)


def status(a):
    cfg = read_json(profile_key(a.profile) / "config.json")
    if not isinstance(cfg, dict) or not cfg.get("user_id"):
        return {"configured": False, "profile": a.profile}
    credential = read_json(profile_key(a.profile) / "credential.json", {})
    runtimes = reporting.configured_runtimes(cfg)
    features = cfg.get("features") or {}
    capture_mode = (features.get("capture") or {}).get("mode")
    skill_reporting = ([runtime for runtime in runtimes if runtime in configure.NO_HOOK_RUNTIMES]
                       if capture_mode == "auto" else [])
    return {
        "configured": True,
        "profile": a.profile,
        "connection": {"url": cfg.get("url"), "tenant": cfg.get("tenant"),
                       "user_id": cfg.get("user_id")},
        "runtime": cfg.get("runtime"),
        "runtimes": runtimes,
        "skill_reporting": skill_reporting,
        "completion_setup": configure.completion_setup(a.profile, cfg, skill_reporting),
        "installed_team_skills": bundles.installed_skills(a.profile),
        "features": features,
        "authorized_projects": capture_policy(a.profile),
        "runtime_projects": runtime_capture_policy(a.profile),
        "global_capture": capture_global_policy(a.profile),
        "credential_type": "tenant_key" if credential.get("token", "").startswith("tevt_") else "personal_key",
    }


def context(a, cfg):
    base = "/internal/agents/context"
    api = service_api(a.profile, cfg)
    if a.action in {"describe", "skills"}:
        return api.request("GET", base + "/" + a.action, query={"user_id": cfg["user_id"]})[2]
    body = read_json(a.body) if a.body else None
    if not isinstance(body, dict):
        raise ClientError("Provide --body with a JSON object")
    if a.action in {"remember", "forget"}:
        acknowledge(f"Apply personal Memory operation {a.action!r} for {cfg['user_id']}?")
    return api.request("POST", base + "/" + a.action, body={**body, "user_id": cfg["user_id"]})[2]


def manage(a, cfg):
    action, path, query, body = operations.validate(a)
    if a.preview:
        return {"tenant": cfg["tenant"], "domain": a.domain, "action": a.action, "target": a.id, "path": path,
                "query_keys": sorted(query), "body_keys": sorted(body or {}), "mutating": action.mutation,
                **({"candidate_revision": body["candidate_revision"]}
                   if a.domain == "candidate" and a.action == "publish" else {})}
    api = console(normalized_url(cfg["url"]), cfg["tenant"], a.username or cfg["user_id"],
                  certificate=cfg.get("certificate_pem"))
    try:
        headers = {"X-MA-Connection-Id": a.connection} if a.connection else None
        if action.mutation:
            if a.domain == "candidate" and a.action == "publish":
                detail = api.request("GET", path.removesuffix("/validate") + "/detail", headers=headers)[2]
                if detail.get("candidate_revision") != body["candidate_revision"]:
                    raise ClientError("Candidate revision changed; review the latest diff before publishing")
            acknowledge(f"Apply {a.domain} {a.action} to {a.id or '(selected scope)'} in tenant {cfg['tenant']}"
                        f"{f' using {a.body.resolve()}' if a.body else ''}?")
        _, _, result = api.request(action.verb, path, body=body, query=query, headers=headers)
        if a.wait and isinstance(result, dict) and result.get("job_id"):
            return {"receipt": safe_management_result(result), "job": wait_job(api, result["job_id"], a.wait)}
        return safe_management_result(result)
    finally:
        logout(api)


def safe_management_result(value):
    if isinstance(value, list):
        return [safe_management_result(item) for item in value]
    if isinstance(value, dict):
        blocked = {"agent_token", "tenant_token", "token", "api_key", "password", "root_key", "secret"}
        return {k: safe_management_result(v) for k, v in value.items() if k.casefold() not in blocked}
    return value


def wait_job(api, job_id, budget):
    deadline = time.monotonic() + budget
    while True:
        result = api.request("GET", "/api/jobs/" + quote(job_id, safe=""))[2]
        if result.get("status") in {"succeeded", "failed", "cancelled", "canceled"}:
            return result
        if time.monotonic() >= deadline:
            return {**result, "wait_timed_out": True}
        time.sleep(min(2, max(0, deadline - time.monotonic())))


def build_parser():
    parser = argparse.ArgumentParser(prog="te", description="Remote TeamEvolver client")
    parser.add_argument("--profile", default="default", help="Local TE connection profile")
    main = parser.add_subparsers(dest="command", required=True)
    for command, help_text in (
        ("connect", "Save the current tenant Key for ongoing access"),
        ("setup", "Connect and optionally enable capture for one explicit project"),
    ):
        p = main.add_parser(command, help=help_text)
        p.add_argument("--url")
        p.add_argument("--tenant")
        p.add_argument("--certificate", type=Path, help="Optional public TE certificate or CA PEM from your operator")
        p.add_argument("--fingerprint", help="SHA-256 fingerprint of the TE certificate from a trusted source")
        input_source = p.add_mutually_exclusive_group()
        input_source.add_argument("--key-stdin", action="store_true", help="Read the tenant Key from private stdin")
        input_source.add_argument("--clipboard", action="store_true", help="Use the TE connection info copied locally")
        p.add_argument("--user-id", help="Optional stable Agent user ID; defaults to the local username")
        p.add_argument("--tool-content", choices=("omit", "text"),
                       help="Default text (best-effort redacted); omit sends tool names only")
        p.add_argument("--runtime", choices=("codex", "claude-code"), default="codex")
        p.add_argument("--project", type=Path, help="Opt this project into automatic reporting after confirmation")
    p = main.add_parser("configure", help="Open the guided setup window for a coding Agent connection")
    p.add_argument("--project", type=Path, help="Current project directory (defaults to the current repository)")
    p.add_argument("--certificate", type=Path, help="Optional public TE certificate or CA PEM from your operator")
    p.add_argument("--fingerprint", help="SHA-256 fingerprint of the TE certificate from a trusted source")
    p.add_argument("--terminal", action="store_true", help="Use the terminal prompts instead of the browser window")
    p.add_argument("--tool-content", choices=("omit", "text"),
                   help="Tool content policy; default text (best-effort redacted)")
    p = main.add_parser("ui", help="Open the persistent local TE settings page")
    p.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    connections = main.add_parser("connections", help="List local connections or resolve a project's automatic target")
    connections.add_argument("--project", type=Path)
    connections.add_argument("--runtime", choices=configure.RUNTIME_KEYS)
    main.add_parser("status", help="Show configured coding Agent capabilities without secrets")
    updates = main.add_parser("update", help="Manage signed portable client updates").add_subparsers(
        dest="action", required=True,
    )
    enroll = updates.add_parser("enable", help="Enroll in a trusted client update channel")
    enroll.add_argument("--repository", required=True)
    enroll.add_argument("--root", type=Path, required=True, help="Trusted TUF root metadata obtained from the operator")
    enroll.add_argument("--root-sha256", required=True, help="Trusted SHA-256 from the operator")
    enroll.add_argument("--verifier-python", type=Path, required=True, help="Python with TUF and its crypto extra")
    updates.add_parser("status", help="Show local version and the last update result")
    updates.add_parser("check", help="Check and apply a verified release now")
    updates.add_parser("rollback", help="Return to the previous release; the rejected release will not reinstall")
    updates.add_parser("disable", help="Stop checking; keep the selected release")
    onboard = main.add_parser("onboard", help="Inspect the TE target and print the exact setup command")
    onboard.add_argument("--url")
    onboard.add_argument("--tenant")
    onboard.add_argument("--certificate", type=Path, help="Optional public TE certificate or CA PEM from your operator")
    onboard.add_argument("--fingerprint", help="SHA-256 fingerprint of the TE certificate from a trusted source")
    onboard.add_argument("--runtime", choices=("codex", "claude-code"), default="codex")
    onboard.add_argument("--project", type=Path, help="Prepare a command for this one authorized project")
    onboard.add_argument("--user-id", help="Optional stable Agent user ID")
    main.add_parser("doctor", help="Check connection, scope and local capture status")
    p = main.add_parser("capture", help="Explicitly opt projects into automatic Session reporting")
    actions = p.add_subparsers(dest="action", required=True)
    q = actions.add_parser("enable", help="Configure reporting for one explicitly authorized project without prompting")
    q.add_argument("--project", type=Path, required=True, help="Absolute path of the authorized project")
    q.add_argument("--runtime", choices=sorted(capture.FILE_HOOK_RUNTIMES | capture.SNAPSHOT_RUNTIMES), required=True)
    q.add_argument("--tenant", required=True, help="Expected tenant ID of the existing connection")
    actions.add_parser("projects")
    actions.add_parser("recent", help="List the most recent background acceptance receipts, not Session content")
    actions.add_parser("gaps", help="List locally observed reporting gaps and original file paths; no upload")
    actions.add_parser("flush")
    for action in ("allow", "deny"):
        actions.add_parser(action).add_argument("project", type=Path)
    for action in ("install", "uninstall", "hook"):
        q = actions.add_parser(action)
        q.add_argument("--runtime", choices=sorted(capture.FILE_HOOK_RUNTIMES | capture.SNAPSHOT_RUNTIMES),
                       required=True)
        if action != "hook":
            q.add_argument("--config", help="Runtime hook configuration path override")
    q = actions.add_parser("adapter", help="Queue a native plugin snapshot locally")
    q.add_argument("--runtime", choices=sorted(capture.SNAPSHOT_RUNTIMES), required=True)
    mode = q.add_mutually_exclusive_group()
    mode.add_argument("--check", metavar="PROJECT")
    mode.add_argument("--hermes-export", nargs=3, metavar=("EXECUTABLE", "SESSION", "PROJECT"))
    mode.add_argument("--opencode-export", nargs=4, metavar=("EXECUTABLE", "SESSION", "PROJECT", "OBSERVED_MS"))
    q = actions.add_parser("source-root")
    q.add_argument("--runtime", choices=transcripts.RUNTIMES, required=True)
    q.add_argument("directory", type=Path)
    actions.add_parser("run").add_argument("--interval", type=int, default=10)
    p = main.add_parser("session", help="Prepare or submit a selected Session and verify its receipt")
    actions = p.add_subparsers(dest="action", required=True)
    actions.add_parser("status").add_argument("id")
    actions.add_parser("submit").add_argument("preview", type=Path)
    q = actions.add_parser("reconcile", help="Compare completed native turns with TE; never upload")
    q.add_argument("file", type=Path, nargs="?")
    q.add_argument("--runtime", choices=transcripts.RUNTIMES)
    q.add_argument("--id")
    q.add_argument("--source-id", help="Locate a TE Session fingerprint on its original Codex or Claude Code computer")
    q.add_argument("--preview-dir", type=Path, help="Prepare only missing ranges for manual review")
    q.add_argument("--include-history", action="store_true", help="Allow local previews before the authorization date")
    q = actions.add_parser("report", help="Submit a Skill-selected conversation segment")
    q.add_argument("--runtime", choices=configure.RUNTIME_KEYS, required=True)
    q.add_argument("--project", type=Path, required=True, help="Authorized project directory")
    q.add_argument("--file", required=True, help="Session report JSON file, or - for stdin")
    for action in ("preview", "preview-import"):
        q = actions.add_parser(action)
        q.add_argument("file", type=Path)
        q.add_argument("--out", type=Path, required=True)
        if action == "preview":
            q.add_argument("--runtime", choices=transcripts.RUNTIMES, required=True)
            q.add_argument("--id", required=True)
            q.add_argument("--from-turn", type=int, default=1)
            q.add_argument("--to-turn", type=int)
    p = main.add_parser("skills", help="Install the TE entrypoint and published team Skills")
    actions = p.add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    q = actions.add_parser("sync", help="Sync all published team Skills to the configured directory")
    q.add_argument("--dest", type=Path)
    q.add_argument("--preview", action="store_true")
    for action in ("pull", "install-entrypoint"):
        q = actions.add_parser(action)
        q.add_argument("--runtime", choices=configure.RUNTIME_KEYS, required=True)
        q.add_argument("--dest", type=Path)
        if action == "pull":
            selection = q.add_mutually_exclusive_group()
            selection.add_argument("--name", action="append")
            selection.add_argument("--all", action="store_true")
            q.add_argument("--preview", action="store_true")
    p = main.add_parser("context", help="Retrieve allowed Context and manage personal Memory")
    p.add_argument("action", choices=("describe", "skills", "resolve", "read", "remember", "forget"))
    p.add_argument("--body", type=Path)
    p = main.add_parser("manage", help="Named TE workflows under independent console authentication")
    p.add_argument("--username")
    domains = p.add_subparsers(dest="domain", required=True)
    for domain, commands in operations.ACTIONS.items():
        q = domains.add_parser(domain)
        q.add_argument("action", choices=sorted(commands))
        q.add_argument("--id", help="Target identifier for commands that address one object")
        q.add_argument("--query", action="append", help="KEY=VALUE (repeatable)")
        q.add_argument("--body", type=Path, help="Path to JSON object")
        q.add_argument("--connection", help="MA connection scope")
        q.add_argument("--preview", action="store_true", help="Show request outline without sending it")
        q.add_argument("--wait", type=int, default=0, choices=range(3601), metavar="0-3600")
    return parser


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        if a.command == "capture" and a.action == "hook":
            capture.hook_stdin(a.profile, a.runtime)
            return 0
        if a.command == "capture" and a.action == "adapter":
            if a.check is not None:
                return 0 if capture.adapter_authorized(a.profile, a.runtime, a.check) else 1
            if a.hermes_export is not None:
                if a.runtime != "hermes-agent":
                    return 1
                return 0 if capture.hermes_export(a.profile, *a.hermes_export) else 1
            if a.opencode_export is not None:
                if a.runtime != "opencode":
                    return 1
                return 0 if capture.opencode_export(a.profile, *a.opencode_export) else 1
            return 0 if capture.snapshot_stdin(a.profile, a.runtime) else 1
        if a.command in {"connect", "setup"}:
            result = setup(a)
        elif a.command == "configure":
            result = configure.configure(a)
        elif a.command == "ui":
            from . import ui

            if a.serve:
                ui.serve_local_settings(a.profile)
                return 0
            result = ui.open_local_settings(a.profile)
        elif a.command == "connections":
            if (a.project is None) != (a.runtime is None):
                raise ClientError("Supply both --project and --runtime to check automatic routing")
            result = {"profiles": connection_profiles()} if a.project is None else automatic_connection(
                str(project_path(a.project)), runtime=a.runtime)
        elif a.command == "status":
            result = status(a)
            updater.scheduled_check()
            update_status = updater.status()
            if update_status["repository"]:
                result["client_update"] = update_status
        elif a.command == "update":
            result = updater.command(a)
        elif a.command == "onboard":
            result = onboarding.onboarding_plan(a, verify=verify_client)
        elif a.command == "capture":
            result = project_capture(a)
        elif a.command == "skills" and a.action == "install-entrypoint":
            result = skills(a, None)
        else:
            cfg = config(a.profile)
            result = {"doctor": doctor, "session": session, "skills": skills,
                      "context": context, "manage": manage}[a.command](a, cfg)
        emit(result)
        return 0
    except KeyboardInterrupt:
        return 130
    except (ClientError, OSError, EOFError, ValueError) as exc:
        message = str(exc) if isinstance(exc, ClientError) else "Invalid input or local I/O failed"
        print(json.dumps({"error": getattr(exc, "code", "TE_CLIENT_ERROR"),
                          "message": message}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
