"""Pinned MA Skill Replay. Runtime execution receives no evaluation rules."""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import io
import json
import re
import time
import zipfile
from collections import Counter

import httpx

from teamEvolver.managed_agents import MAError
from teamEvolver.managed_agents.events import child_threads, complete, metrics, stable_end, tag_values, text, turns

from ..artifacts import archived_delivery_hashes, skill_treatment_files, skill_treatment_members
from ..hooks import AgentObservation, ReplayUnsupported
from .ma_materials import SANDBOX_MATERIAL_ROOT, bootstrap_environment
from .ma_scratch import scratch_environment, scratch_resource

ARTIFACT_REGISTRATION_SECONDS = 60
ARTIFACT_OPTIONAL_SECONDS = 5
# Video source/frame archives routinely exceed 200 MiB. Keep bounded reads
# below PostgreSQL's single-value ceiling while retaining complete packages.
ARTIFACT_MAX_FILE_BYTES = 768 * 1024 * 1024
ARTIFACT_MAX_TOTAL_BYTES = 2 * 1024 * 1024 * 1024


def declared_outputs(events):
    """Read native Write paths and MA display references, never task requirements.

    Write/Edit paths are required unless their native result explicitly failed.
    Failed attempts stay in the trajectory for the judge; they are not files
    the Files API should have registered.
    Display references are best-effort because custom tools may never register
    their outputs in the MA Files API.
    """
    prefix = "/mnt/session/outputs/"
    required, optional = set(), set()
    failed_writes = {
        event.get("tool_use_id")
        for event in events
        if event.get("type") == "agent.tool_result" and event.get("tool_use_id")
        and (event.get("is_error") is True or event.get("has_error") is True)
    }
    for event in events:
        inputs = event.get("input") or event.get("arguments") or {}
        candidates = []
        if (event.get("type") == "agent.tool_use" and event.get("id") not in failed_writes
                and str(event.get("name", "")).lower() in {"write", "edit"}):
            if isinstance(inputs, dict):
                candidates.append(inputs.get("file_path") or inputs.get("path") or "")
        if event.get("type") == "agent.message":
            candidates.extend(re.findall(r"<display>(/mnt/session/outputs/[^<]+)</display>", text(event)))
        for path in candidates:
            if isinstance(path, str) and path.startswith(prefix):
                relative = path[len(prefix):]
                if relative and all(p not in {"", ".", ".."} for p in relative.split("/")):
                    (required if event.get("type") == "agent.tool_use" else optional).add(relative)
    return required, optional


def _raise_replay_error(events):
    for event in events:
        if event.get("type") != "session.error":
            continue
        error = event.get("error") or {}
        code = error.get("code") or error.get("type") or "unknown"
        try:
            detail = json.loads(error.get("message") or "{}")
            if isinstance(detail, dict) and isinstance(detail.get("error"), dict):
                code = detail["error"].get("code") or code
        except (ValueError, TypeError):
            pass
        raise RuntimeError("MA session error: " + str(code))
    for event in events:
        if event.get("type") == "agent.custom_tool_use":
            name = str(event.get("name") or "unknown")[:200]
            thread = str(event.get("session_thread_id") or "main")[:200]
            ident = str(event.get("id") or "unknown")[:200]
            raise ReplayUnsupported(
                f"MA custom tool executor unavailable: {name} (event={ident}, thread={thread}); "
                "no result is fabricated"
            )
    if any(e.get("stop_reason", {}).get("type") == "requires_action" for e in events
           if e.get("type") in {"session.status_idle", "session.thread_status_idle"}):
        raise ReplayUnsupported("MA requires human tool confirmation; no result is fabricated")


class ManagedAgentsFactory:
    """Dispatch recorded MA targets while retaining an optional non-MA factory."""

    def __init__(self, records, capabilities, fallback=None):
        self.records = copy.deepcopy(records)
        self.capabilities, self.fallback = capabilities, fallback
        self.revision = "managed-agents.skill-only.v11"

    def open(self, context):
        if context.runtime_type != "managed-agents":
            if self.fallback:
                return self.fallback.open(context)
            raise ReplayUnsupported("No Replay adapter configured for this runtime")
        runtime = context.source_session.get("runtime") or {}
        matches = [r for r in self.records.values() if r["connection_id"] == runtime.get("connection_id")
                   and r["agent_graph"] == runtime.get("agent_graph")
                   and (not runtime.get("environment") or r["environment"] == runtime["environment"])]
        if not matches:
            raise ReplayUnsupported("Frozen MA execution target is unavailable")
        return ManagedAgentsSession(context, matches[0], self.capabilities)


def _archive(name, files):
    if len(files) > 500:
        raise ReplayUnsupported("MA Skill file limit exceeded")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, data in sorted(files.items()):
            if path.startswith("/") or "\\" in path or any(p in {"", ".", ".."} for p in path.split("/")):
                raise ReplayUnsupported("Unsafe Replay Skill path")
            archive.writestr(name + "/" + path, data)
    result = output.getvalue()
    if len(result) > 30 * 1024 * 1024:
        raise ReplayUnsupported("MA Skill compressed limit exceeded")
    return result


def _agent_config(value):
    return {k: copy.deepcopy(v) for k, v in value.items()
            if k not in {"id", "type", "version", "created_at", "updated_at", "overridden_fields", "scene"}}


def _same_agent_fields(actual, desired, members):
    """Allow native display normalization, while checking expanded execution fields."""
    for key, wanted in desired.items():
        observed = actual.get(key)
        if key == "skills":
            def references(values):
                return [{k: v for k, v in item.items() if k != "display_name"} for item in values or []]
            if references(observed) != references(wanted):
                return False
        elif key == "multiagent" and isinstance(wanted, dict) and isinstance(observed, dict):
            if {k: v for k, v in wanted.items() if k != "agents"} != {
                    k: v for k, v in observed.items() if k != "agents"}:
                return False
            expected_refs, actual_refs = wanted.get("agents") or [], observed.get("agents") or []
            if len(expected_refs) != len(actual_refs):
                return False
            for expected, expanded in zip(expected_refs, actual_refs):
                if not _same_agent_fields(expanded, expected, members):
                    return False
                frozen = members.get((expected.get("id"), str(expected.get("version")))) or {}
                # The Session API expands pinned references. Verify every extra
                # execution field against the exact original or cloned member.
                extra = {k: v for k, v in expanded.items() if k not in expected and k != "name"}
                if any(k not in frozen for k in extra):
                    return False
                if not _same_agent_fields(extra, {k: frozen[k] for k in extra}, members):
                    return False
        elif observed != wanted:
            return False
    return True


def _same_environment(actual, desired):
    # MA omits explicitly cleared TOS in GET readback. No other execution
    # field is normalized, and any inherited output destination still fails.
    def normalized(config):
        return {k: v for k, v in config.items() if k != "tos" or v is not None}
    return isinstance(actual, dict) and normalized(actual) == normalized(desired)


async def _polled_stream(stream):
    """Keep SSE alive while allowing child-completion history checks."""
    pending = asyncio.create_task(anext(stream))
    try:
        while True:
            done, _ = await asyncio.wait({pending}, timeout=2)
            if not done:
                yield {"type": "bridge.poll"}
                continue
            try:
                event = pending.result()
            except StopAsyncIteration:
                return
            pending = asyncio.create_task(anext(stream))
            yield event
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)


class ManagedAgentsSession:
    def __init__(self, context, record, capabilities):
        self.context, self.record, self.cap = context, copy.deepcopy(record), capabilities
        self.owner = context.request_id
        self.client, self.effects, self.session_id = None, None, ""
        self.seen, self.turn_num, self.closed = set(), 0, False
        self.deadline = time.monotonic() + context.timeout_seconds if context.timeout_seconds > 0 else None
        self.execution_guard = None
        self.material_blocks, self.runtime_tree = [], ""
        self.root_thread_id = ""
        self.bootstrap_metrics = {}
        self.execution_snapshot = {}
        self.final_diagnostics = {}
        self.evidence_cache = {}

    def diagnostics(self):
        """Failure evidence survives even when send() never returns an observation."""
        return copy.deepcopy(self.final_diagnostics)

    def remaining(self):
        if self.deadline is None:
            return None
        value = self.deadline - time.monotonic()
        if value <= 0:
            raise TimeoutError("MA Replay branch deadline exceeded")
        return value

    def exclude_assessment_time(self, seconds):
        """Local accounting only: judge waiting is outside MA execution."""
        if self.deadline is not None:
            self.deadline += max(0.0, float(seconds))

    def set_execution_guard(self, guard):
        """Check task cancellation and ownership even while the transport waits."""
        self.execution_guard = guard

    async def _guarded_send(self, message):
        if self.execution_guard is None:
            return await self._send(message)
        pending = asyncio.create_task(self._send(message))
        try:
            while True:
                done, _ = await asyncio.wait({pending}, timeout=2)
                await asyncio.to_thread(self.execution_guard)
                if done:
                    return pending.result()
        finally:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    def send(self, user_message):
        if self.closed:
            raise RuntimeError("MA Replay Session is closed")
        async def bounded():
            try:
                async with asyncio.timeout(self.remaining()):
                    return await self._guarded_send(user_message)
            except TimeoutError:
                raise TimeoutError("MA Replay branch deadline exceeded") from None
        remaining = self.remaining()
        return self.cap["run"](bounded(), timeout=remaining + 5 if remaining is not None else None)

    def prepare_detached(self):
        async def prepare():
            await self._start()
            events, _ = await self._history()
            return {
                "session_id": self.session_id, "seen": [event["id"] for event in events],
                "root_thread_id": self.root_thread_id, "material_blocks": self.material_blocks,
                "execution_snapshot": self.execution_snapshot, "bootstrap_metrics": self.bootstrap_metrics,
            }
        try:
            return self.cap["run"](prepare(), timeout=180)
        finally:
            self.disconnect()

    def restore_detached(self, state, turn):
        self.session_id = state["session_id"]
        self.seen = set(state["seen"])
        self.turn_num = turn
        self.root_thread_id = state["root_thread_id"]
        self.material_blocks = state["material_blocks"]
        self.execution_snapshot = state["execution_snapshot"]
        self.bootstrap_metrics = state["bootstrap_metrics"] if turn == 1 else {}

    async def _connect_detached(self):
        self.client = await self.cap["client"](self.record)
        self.effects = self.cap["effects"](self.record["connection_id"], self.owner)

    def disconnect(self):
        if self.client is not None:
            client, self.client = self.client, None
            self.cap["run"](client.close(), timeout=15)

    async def _post_message(self, content):
        send = self.cap.get("send_message")
        if send:
            return await send(self.client, self.record, self.owner, self.session_id, content)
        return await self.client.request("POST", f"sessions/{self.session_id}/events",
                                         json={"events": [{"type": "user.message", "content": content}]})

    def submit_detached(self, message):
        async def submit():
            await self._connect_detached()
            content = [{"type": "text", "text": message}]
            if self.turn_num == 1:
                content.extend(self.material_blocks)
            async def recover(_):
                events = await self.client.history(self.session_id)
                matches = [event for event in events if event["id"] not in self.seen
                           and event.get("type") == "user.message" and event.get("content") == content]
                return {"data": matches} if len(matches) == 1 else None

            receipt = await self.effects.apply(
                f"{self.owner}:message:{self.turn_num}", "replay-event",
                {"session_id": self.session_id, "content": content},
                lambda: self._post_message(content),
                recover,
            )
            ids = [event["id"] for event in receipt.get("data", [])]
            if not ids:
                raise RuntimeError("MA message acceptance lacks event IDs")
            return ids
        try:
            return self.cap["run"](submit(), timeout=60)
        finally:
            self.disconnect()

    def poll_detached(self, accepted_ids):
        async def poll():
            await self._connect_detached()
            actual = await self.client.request("GET", f"sessions/{self.session_id}")
            status = actual.get("status")
            if status in {"running", "rescheduling", "pending", "queued", "created"}:
                return None
            events, children_done = await self._history()
            events = [event for event in events if event["id"] not in self.seen]
            _raise_replay_error(events)
            if status in {"failed", "terminated", "cancelled", "requires_action"}:
                raise RuntimeError(f"MA Session ended with status {status}")
            processed = {event["id"] for event in events if event.get("processed_at")}
            if (status not in {"idle", "completed"} or not set(accepted_ids) <= processed
                    or not children_done or not stable_end(events)):
                return None
            observation = await self._observe(events)
            return observation, [event["id"] for event in events]
        try:
            return self.cap["run"](poll(), timeout=150)
        finally:
            self.disconnect()

    def close_detached(self):
        self.cap["run"](self._connect_detached(), timeout=30)
        self.close()

    def original_artifacts(self, baseline):
        """Read only final files pinned by the archived delivery receipt."""
        expected = archived_delivery_hashes(baseline["interactions"])
        if not expected:
            return []

        async def read():
            await self._connect_detached()
            return await self._download_artifacts(scope_id=baseline["session_id"], expected=expected)

        try:
            return self.cap["run"](read(), timeout=120)
        except (MAError, httpx.HTTPError, TimeoutError, ReplayUnsupported):
            return []
        finally:
            self.disconnect()

    async def _original_material(self, material, raw):
        """Verify existing native Files without acquiring cleanup ownership."""
        from teamEvolver.managed_agents.client import _bounded, validate_url

        lookup = self.cap.get("original_file_id")
        ident = await lookup(self.record, material) if lookup else ""
        if not ident:
            return ""
        if not re.fullmatch(r"[A-Za-z0-9_-]+", ident):
            return ""
        try:
            native = await self.client.request("GET", f"files/{ident}")
        except MAError as exc:
            if exc.status in {404, 410}:
                return ""
            raise
        url = native.get("download_url")
        if native.get("id") != ident or native.get("status") != "active" or not url:
            return ""
        validate_url(url.split("?", 1)[0], allow_loopback=self.client.allow_loopback)
        async with self.client.download_http.stream("GET", url) as response:
            # An expired signed URL is not a credential failure on the MA API.
            if response.status_code in {403, 404, 410}:
                return ""
            if response.status_code != 200:
                raise MAError(response.status_code, "OriginalMaterialDownloadFailed")
            try:
                data = await _bounded(response, len(raw))
            except MAError as exc:
                if exc.code == "DownloadTooLarge":
                    return ""
                raise
        return ident if data == raw else ""

    async def _start(self):
        config = self.record["config"]
        historical_graph = self.record["agent_graph"]
        graph = self.record.get("execution_agent_graph", historical_graph)
        capability = self.cap["replay_capability"](config, graph, self.record["replay_environment"])
        if not capability["supported"]:
            raise ReplayUnsupported(capability["reason"])
        self.client = await self.cap["client"](self.record)
        self.effects = self.cap["effects"](self.record["connection_id"], self.owner)
        members = skill_treatment_members(self.context.treatment.skill)
        replacement = {}
        for member in members:
            files = skill_treatment_files(member)
            semantic_name = member["name"]
            # Remote name is unique; ZIP root retains the semantic name.
            remote_name = "te-replay-" + hashlib.sha256((self.owner + semantic_name).encode()).hexdigest()[:32]
            async def find_owned_skill(row, title=remote_name, tree=member["bundle"]["tree_sha256"]):
                from team_skills.library.bundle import bundle_tree_sha256
                from team_skills.transfer.packages import discover, read_zip
                matches = [s for s in await self.client.listing("skills") if s.get("display_title") == title]
                if len(matches) != 1:
                    return None
                value = matches[0]
                version = str(value.get("latest_version") or value.get("version") or "1")
                raw = await self.client.download(f"skills/{value['id']}/versions/{version}/content")
                packages = discover(read_zip(raw))
                if len(packages) != 1 or bundle_tree_sha256(packages[0].files) != tree:
                    return None
                return {**value, "version": version}
            receipt = await self.effects.apply(
                self.owner + ":skill:" + semantic_name, "replay-skill",
                {"name": remote_name, "tree_sha256": member["bundle"]["tree_sha256"]},
                lambda n=semantic_name, f=files, title=remote_name:
                    self.client.upload_skill(n, _archive(n, f), display_title=title),
                find_owned_skill,
            )
            replacement[semantic_name] = {"type": "custom", "skill_id": receipt["id"],
                                          "version": str(receipt.get("version")
                                                         or receipt.get("latest_version") or "1")}
        refs, member_configs = {}, {}
        bindings = self.record["skill_bindings"]
        target_name = self.record.get("target_skill_name")
        entry = graph["entry_agent_id"]
        root_config = None
        # JSON persistence may reorder keys; traverse dependencies explicitly.
        ordered, visited = [], set()
        def visit(ident):
            if ident in visited:
                return
            visited.add(ident)
            for child in (graph["agents"][ident].get("multiagent") or {}).get("agents") or []:
                if child.get("type") != "self":
                    visit(child["id"])
            ordered.append(ident)
        visit(entry)
        for ident in ordered:
            agent = graph["agents"][ident]
            desired = _agent_config(agent)
            skills = copy.deepcopy(agent.get("skills") or [])
            for skill in skills:
                if skill.get("type") == "custom" and skill.get("version") is not None:
                    # MA's Session snapshot includes the resolved version even
                    # for originally dynamic references. Execution must use it.
                    skill.pop("use_latest", None)
            for name, binding in bindings.items():
                remote = binding.get("id")
                recorded = any(s.get("skill_id") == remote for s in skills)
                if not recorded and ident not in binding.get("agents", []):
                    continue
                if name in replacement:
                    skills = [s for s in skills if s.get("skill_id") != remote]
                    skills.append(replacement[name])
                elif name == target_name:
                    skills = [s for s in skills if s.get("skill_id") != remote]
            desired["skills"] = skills
            if desired.get("multiagent"):
                for child in desired["multiagent"].get("agents") or []:
                    if child.get("type") != "self":
                        child.update(refs[child["id"]])
            if ident == entry:
                # A source Session can override its native Agent's model or
                # tools without changing that Agent reference/version. Freeze
                # these controls on both sides instead of inheriting cloud values.
                root_config = {key: copy.deepcopy(desired[key]) for key in (
                    "system", "model", "tools", "skills", "multiagent", "context_management",
                ) if key in desired}
                if config.get("replay_model_id"):
                    root_config["model"] = {"id": config["replay_model_id"]}
                continue
            if desired == _agent_config(historical_graph["agents"][ident]):
                refs[ident] = {"type": "agent", "id": ident, "version": agent["version"]}
                member_configs[(ident, str(agent["version"]))] = desired
                continue
            desired["name"] = "te-replay-" + hashlib.sha256((self.owner + ident).encode()).hexdigest()[:32]
            async def find_owned_agent(row, payload=desired):
                matches = [a for a in await self.client.listing("agents") if a.get("name") == payload["name"]]
                if len(matches) != 1:
                    return None
                actual = await self.client.request("GET", f"agents/{matches[0]['id']}")
                return actual if all(actual.get(k) == v for k, v in payload.items()) else None
            receipt = await self.effects.apply(
                self.owner + ":agent:" + ident, "replay-agent", desired,
                lambda payload=desired: self.client.request("POST", "agents", json=payload),
                find_owned_agent,
            )
            refs[ident] = {"type": "agent", "id": receipt["id"], "version": receipt["version"]}
            member_configs[(receipt["id"], str(receipt["version"]))] = desired
        environment_config = copy.deepcopy(self.record["environment"]["config"])
        # Keep the recorded environment in both native Session sandboxes. Clear
        # shared output storage so MA allocates per-Session output locations.
        replay_environment = self.record["replay_environment"]
        environment_config["tos"] = None
        binding = copy.deepcopy(config.get("runtime_binding") or {})
        runtime_files = {}
        # Runtime is a control variable: never install candidate runtime bytes.
        # Both branches recover the same version from the frozen execution graph.
        if binding and binding.get("source") != "openviking":
            from team_skills.transfer.packages import discover, read_zip
            bound = bindings.get(binding["skill_name"]) or {}
            runtime_refs = [s for a in graph["agents"].values() for s in a.get("skills") or []
                    if s.get("skill_id") == bound.get("id")]
            if not runtime_refs or len({str(s["version"]) for s in runtime_refs}) != 1:
                raise ReplayUnsupported("Recorded runtime Skill reference is missing or ambiguous")
            data = await self.client.download(
                f"skills/{runtime_refs[0]['skill_id']}/versions/{runtime_refs[0]['version']}/content")
            packages = discover(read_zip(data))
            if len(packages) != 1:
                raise ReplayUnsupported("Recorded runtime Bundle is unavailable")
            runtime_files = packages[0].files
            # Prompt-only treatments retain the recorded runtime bytes. Their
            # replacement mount no longer contains those files.
            if binding.get("source") == "skill_mount":
                binding.update(source="embedded", archive_compression="xz")
        if binding:
            environment_config, self.runtime_tree = self.cap["runtime_binding"](
                environment_config, binding, runtime_files,
            )
        # Allocate storage for both standard and custom callers, even when
        # there are no attachments. The original TOS prefix is never mounted.
        scratch = scratch_resource(self.record, self.owner)
        if scratch:
            environment_config = scratch_environment(environment_config)
        resources, mounted_paths, material_proofs = ([scratch] if scratch else []), set(), []
        for index, material in enumerate(self.context.materials):
            raw = base64.b64decode(material["content_b64"], validate=True)
            if hashlib.sha256(raw).hexdigest() != material["sha256"] or len(raw) > 20 * 1024 * 1024:
                raise ReplayUnsupported("Replay material content mismatch or size limit")
            path = material.get("original_path") or material["path"]
            if path.startswith("/") or "\\" in path or any(p in {"", ".", ".."} for p in path.split("/")):
                raise ReplayUnsupported("Unsafe Replay material path")
            mount_path = path
            for prefix in ("mnt/session/uploads/", "uploads/"):
                if path.startswith(prefix):
                    mount_path = path[len(prefix):]
                    break
            if mount_path in mounted_paths:
                raise ReplayUnsupported("Replay materials resolve to the same mount path")
            mounted_paths.add(mount_path)
            filename = "te-replay-" + hashlib.sha256((self.owner + str(index)).encode()).hexdigest()[:24]
            file_id = await self._original_material(material, raw)
            transport = "verified_original" if file_id else "uploaded"
            if not file_id:
                import mimetypes
                media_type = material.get("media_type") or "application/octet-stream"
                filename += mimetypes.guess_extension(media_type) or ""
                receipt = await self.effects.apply(
                    f"{self.owner}:file:{index}", "replay-file",
                    {"path": path, "filename": filename, "sha256": material["sha256"]},
                    lambda p=filename, data=raw, mime=media_type: self.client.request(
                        "POST", "files", data={"purpose": "agent"},
                        files={"file": (p.rsplit("/", 1)[-1], data, mime)},
                    ),
                )
                file_id = receipt["id"]
            resources.append({"type": "file", "file_id": file_id, "mount_path": mount_path})
            material_proofs.append({"path": path, "sha256": material["sha256"], "size": len(raw),
                                    "file_id": file_id, "mount_path": mount_path, "transport": transport})
            input_type = material.get("input_type")
            if input_type in {"video", "image"} or (
                    input_type == "document" and material.get("media_type") == "application/pdf"):
                source = {"type": "file", "file_id": file_id}
                if input_type == "video" and material.get("fps") is not None:
                    source["fps"] = material["fps"]
                self.material_blocks.append({"type": input_type, "source": source})
            else:
                self.material_blocks.append({"type": "text", "text":
                    f"Provided material {path} mounted at: /mnt/session/uploads/{mount_path}"})
        payload = {
            "agent": {"type": "agent_with_overrides", "id": entry, "version": graph["agents"][entry]["version"],
                      **root_config},
            "environment": {"type": "environment_with_overrides", "id": replay_environment["id"],
                            "config": environment_config},
            "vault_ids": config.get("replay_vault_ids") or [],
            "tags": [{"key": "te-replay", "value": self.owner}], "resources": resources,
            "title": self.context.session_title(str(entry)),
        }
        async def find_owned_session(row):
            matches = [s for s in await self.client.listing("sessions", agent_id=entry)
                       if "te-replay:" + self.owner in tag_values(s.get("tags"))]
            return matches[0] if len(matches) == 1 else None
        try:
            receipt = await self.effects.apply(self.owner + ":session", "replay-session", payload,
                                              lambda: self.client.request("POST", "sessions", json=payload),
                                              find_owned_session)
        except MAError as exc:
            if (exc.status != 403 or exc.code != "OperationDenied.FileQuotaExceeded"
                    or not material_proofs
                    or any(m["transport"] != "verified_original" for m in material_proofs)):
                raise
            credentials = []
            for vault_id in config.get("replay_vault_ids") or []:
                credentials.extend(await self.client.listing(f"vaults/{vault_id}/credentials"))
            if not any((c.get("auth") or {}).get("type") == "environment_variable"
                       and (c.get("auth") or {}).get("secret_name") == "ARK_API_KEY" for c in credentials):
                raise
            environment_config = bootstrap_environment(environment_config, self.client.base_url, material_proofs)
            payload["environment"]["config"] = environment_config
            payload["resources"] = [scratch] if scratch else []
            for index, material in enumerate(material_proofs):
                material["transport"] = "sandbox_download"
                material["sandbox_path"] = SANDBOX_MATERIAL_ROOT + "/" + material["mount_path"]
                if self.material_blocks[index]["type"] == "text":
                    self.material_blocks[index] = {"type": "text", "text":
                        f"Provided material {material['path']} available at: {material['sandbox_path']}"}
            # The rejected intent stays immutable. This distinct, owned intent
            # copies the same verified inputs without allocating native Files.
            receipt = await self.effects.apply(self.owner + ":session:material-bootstrap", "replay-session", payload,
                                              lambda: self.client.request("POST", "sessions", json=payload),
                                              find_owned_session)
        self.session_id = receipt["id"]
        actual = await self.client.request("GET", f"sessions/{self.session_id}")
        if scratch and not any(
            all(resource.get(key) == value for key, value in scratch.items())
            for resource in actual.get("resources") or []
        ):
            raise ReplayUnsupported("MA Session scratch mount differs from the frozen isolated prefix")
        actual_agent, actual_env = actual.get("agent") or {}, actual.get("environment") or {}
        mismatches = []
        if (actual_agent.get("id") != entry
                or str(actual_agent.get("version")) != str(graph["agents"][entry]["version"])):
            mismatches.append("agent_ref")
        mismatches.extend(
            f"agent.{key}" for key, value in root_config.items()
            if not (key == "model" and config.get("replay_model_id")
                    and isinstance(actual_agent.get("model"), dict)
                    and actual_agent["model"].get("id") == config["replay_model_id"]
                    and not actual_agent["model"].get("base_url")
                    and actual_agent["model"].get("provider") in (None, "", "ark"))
            and not _same_agent_fields(actual_agent, {key: value}, member_configs)
        )
        if actual_env.get("id") != replay_environment["id"]:
            mismatches.append("environment_ref")
        if not _same_environment(actual_env.get("config"), environment_config):
            actual_config = actual_env.get("config") or {}
            env_fields = [
                f"environment.{key}" for key in sorted(actual_config.keys() | environment_config.keys())
                if actual_config.get(key) != environment_config.get(key)
            ] if isinstance(actual_config, dict) else []
            mismatches.extend(env_fields or ["environment_config"])
        if (actual.get("vault_ids") or []) != (config.get("replay_vault_ids") or []):
            mismatches.append("vault_ids")
        if mismatches:
            raise ReplayUnsupported("MA Session readback differs from the frozen execution target: "
                                    + ", ".join(mismatches))
        self.execution_snapshot = {
            "session_id": self.session_id, "agent_id": entry,
            "model_id": (actual_agent.get("model") or {}).get("id"),
            "source_model_id": (historical_graph["agents"][entry].get("model") or {}).get("id"),
            "agent_version": str(actual_agent["version"]), "environment_id": actual_env["id"],
            "vault_ids": list(actual.get("vault_ids") or []),
            "environment_config_sha256": hashlib.sha256(
                json.dumps(actual_env["config"], sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
            "runtime_tree_sha256": self.runtime_tree,
            "runtime_ready_verified": False,
            "agent_override_fields": sorted(root_config),
            "agent_execution_config_sha256": hashlib.sha256(json.dumps({
                key: actual_agent[key] for key in ("system", "model", "tools", "context_management")
                if key in root_config
            }, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
            "skills": copy.deepcopy(actual_agent.get("skills") or []),
            "materials": material_proofs,
            **({"online_skill_versions": self.record["live_skill_versions"]}
               if "live_skill_versions" in self.record else {}),
        }
        if scratch:
            self.execution_snapshot["scratch_mount"] = {"path": "/mnt/session/storage", **scratch}
        await self.cap["save_artifact"](
            "ma-session-snapshot.json", json.dumps(self.execution_snapshot, sort_keys=True).encode(), self.owner,
        )
        if binding.get("ready_file") and self.runtime_tree:
            await self._ready()

    async def _ready(self):
        """Read a bootstrap proof from real Files bytes before any task message."""
        from teamEvolver.managed_agents.client import _bounded, validate_url
        probe = (self.record["config"].get("runtime_binding") or {}).get("ready_probe_message")
        if probe:
            # Some real MA deployments register setup outputs only after a tool
            # turn. Both branches run the same configured runtime-only probe.
            observed = await self._send(probe, probe=True)
            self.bootstrap_metrics = dict(observed.metrics)
        for _ in range(90):
            self.remaining()
            files = await self.client.request("GET", "files", params={"scope_id": self.session_id, "purpose": "agent"})
            proof = next((f for f in files.get("data", [])
                          if (f.get("filename") or f.get("name")) == "team-evolver-runtime-ready.json"), None)
            if proof:
                url = proof.get("download_url")
                if not url:
                    url = (await self.client.request("GET", f"files/{proof['id']}")).get("download_url")
                if not url:
                    raise ReplayUnsupported("Runtime ready proof has no downloadable bytes")
                validate_url(url.split("?", 1)[0], allow_loopback=self.client.allow_loopback)
                async with self.client.download_http.stream("GET", url) as response:
                    if response.status_code != 200:
                        raise ReplayUnsupported("Runtime ready proof cannot be downloaded")
                    data = await _bounded(response, 1024 * 1024)
                value = json.loads(data)
                if value.get("ready") is not True or value.get("runtime_tree_sha256") != self.runtime_tree:
                    raise ReplayUnsupported("Runtime ready proof/tree hash mismatch")
                saved = await self.cap["save_artifact"]("team-evolver-runtime-ready.json", data, self.owner)
                self.execution_snapshot.update(runtime_ready_verified=True, runtime_ready_proof=saved)
                return
            await asyncio.sleep(min(2, self.remaining() or 2))
        raise ReplayUnsupported("Runtime bootstrap proof unavailable before task execution")

    async def _history(self):
        events = await self.client.history(self.session_id)
        self.root_thread_id = next((e["session_thread_id"] for e in events
                                    if e.get("type") == "session.thread_status_running"
                                    and e.get("session_thread_id")), self.root_thread_id)
        threads = await self.client.listing(f"sessions/{self.session_id}/threads", max_pages=10)
        done = True
        for thread in child_threads(events, threads):
            history = await self.client.history(self.session_id, thread["id"])
            events.extend({**e, "session_thread_id": thread["id"]} for e in history)
            if thread.get("status") not in {"idle", "terminated", "failed", "completed"}:
                done = False
            if history and history[-1].get("stop_reason", {}).get("type") == "requires_action":
                done = False
        result = complete(events)
        result.sort(key=lambda e: str(e.get("processed_at") or "\uffff"))
        return result, done

    async def _send(self, message, *, probe=False):
        if not self.session_id:
            await self._start()
        if not probe:
            self.turn_num += 1
        collected, sent, accepted_ids, final_events = {}, False, set(), None
        seeded = False
        for _ in range(5):  # bounded reconnects, never re-submit an accepted event
            stream = self.client.stream(self.session_id)
            polled = _polled_stream(stream)
            try:
                async for event in polled:
                    self.remaining()
                    if event.get("type") == "bridge.ready":
                        history, _ = await self._history()
                        if not sent:
                            if not seeded:
                                self.seen.update(e["id"] for e in history)
                                seeded = True
                            content = [{"type": "text", "text": message}]
                            if self.turn_num == 1 and not probe:
                                content += self.material_blocks
                            async def find_message(row):
                                history = await self.client.history(self.session_id)
                                matches = [e for e in history if e["id"] not in self.seen
                                           and e.get("type") == "user.message" and e.get("content") == content]
                                return {"data": matches} if len(matches) == 1 else None
                            receipt = await self.effects.apply(
                                f"{self.owner}:message:{'runtime-probe' if probe else self.turn_num}", "replay-event",
                                {"session_id": self.session_id, "content": content},
                                lambda: self._post_message(content),
                                find_message,
                            )
                            accepted_ids = {e["id"] for e in receipt.get("data", [])}
                            if not accepted_ids:
                                raise RuntimeError("MA message acceptance lacks event IDs")
                            sent = True
                            collected.update({e["id"]: e for e in history if e["id"] not in self.seen})
                        else:
                            collected.update({e["id"]: e for e in history if e["id"] not in self.seen})
                    elif event.get("type") == "bridge.poll" and sent:
                        history, _ = await self._history()
                        collected.update({e["id"]: e for e in history if e["id"] not in self.seen})
                    elif event.get("id") and event["id"] not in self.seen:
                        collected[event["id"]] = event
                    arrival = complete(collected.values())
                    current = sorted(arrival, key=lambda e: str(e.get("processed_at") or "\uffff"))
                    if not sent:
                        continue
                    processed = {e["id"] for e in current if e.get("processed_at")}
                    if not accepted_ids <= processed:
                        continue
                    _raise_replay_error(current)
                    last_end = stable_end(current)
                    if last_end:
                        history, children_done = await self._history()
                        # A reconnect can deliver later SSE events before the
                        # initiating user event arrives via history. Rebuild
                        # with history in protocol order (including ties).
                        ordered = {e["id"]: e for e in history if e["id"] not in self.seen}
                        for ident, item in collected.items():
                            if ident not in ordered or (
                                not ordered[ident].get("processed_at") and item.get("processed_at")
                            ):
                                ordered[ident] = item
                        collected = ordered
                        # Some stream-only progress messages lack timestamps.
                        # Place them before the next timed non-user SSE event
                        # instead of moving them after the final response.
                        event_keys, anchor = {}, "\uffff"
                        for item in reversed(arrival):
                            stamp = item.get("processed_at")
                            if stamp and item.get("type") != "user.message":
                                anchor = stamp
                            elif not stamp:
                                event_keys[item["id"]] = (anchor, -1)
                        reconciled = sorted(complete(collected.values()),
                                            key=lambda e: (str(e["processed_at"]), 0) if e.get("processed_at")
                                            else event_keys.get(e["id"], ("\uffff", 0)))
                        _raise_replay_error(reconciled)
                        actual_end = stable_end(reconciled)
                        if children_done and actual_end and actual_end["id"] == last_end["id"]:
                            final_events = reconciled
                            break
                if final_events is not None:
                    break
            except MAError as exc:
                if exc.status not in {408, 429, 500, 502, 503, 504}:
                    raise
            except httpx.HTTPError:
                pass  # replacement SSE opens before history recovery
            finally:
                await polled.aclose()
                await stream.aclose()
        if final_events is None:
            raise TimeoutError("MA turn did not reach stable end_turn")
        events = final_events
        self.seen.update(e["id"] for e in events)
        _raise_replay_error(events)
        if probe:
            results = [e for e in events if e.get("type") in {
                "agent.tool_result", "agent.mcp_tool_result", "user.tool_result", "user.custom_tool_result",
            }]
            if results and results[-1].get("is_error") is True:
                code = ("task_service_unavailable" if "task service unavailable" in text(results[-1]).lower()
                        else "tool_error")
                raise ReplayUnsupported("MA runtime readiness probe failed: " + code)
        return await self._observe(events, probe=probe)

    async def _observe(self, events, *, probe=False):
        response = "\n".join(text(e) for e in events if e.get("type") == "agent.message"
                             and e.get("session_thread_id") in {None, "", self.root_thread_id})
        if not response:
            raise RuntimeError("MA turn produced no complete response")
        if any(e.get("type") in {"session.thread_status_terminated", "session.status_terminated"} or
               e.get("stop_reason", {}).get("type") == "retries_exhausted" for e in events):
            raise RuntimeError("MA turn or child thread failed")
        observed = metrics(events)
        if not probe and self.bootstrap_metrics:
            for key, value in self.bootstrap_metrics.items():
                if key in observed:
                    observed[key] += value
            self.bootstrap_metrics = {}
        required, optional = declared_outputs(events)
        artifacts = await self._artifacts(required=required, optional=optional)
        # Persist the exact protocol events as well as the judge projection.
        # The adapter's transport metrics still count only real tool events.
        await self.cap["save_artifact"](
            f"ma-events-turn-{self.turn_num}.json",
            json.dumps(events, ensure_ascii=False, sort_keys=True).encode(), self.owner,
        )
        projected = turns([
            {k: v for k, v in e.items() if k != "session_thread_id"}
            if self.root_thread_id and e.get("session_thread_id") == self.root_thread_id else e
            for e in events
        ])
        return AgentObservation(
            response=response, messages=tuple(m for t in projected for m in t["messages"]),
            artifacts=tuple(artifacts), metrics=observed, trace_id=self.session_id + ":" + str(self.turn_num),
            metrics_incomplete_reason="MA model usage unavailable" if "total_tokens" not in observed else "",
            execution_snapshot=copy.deepcopy(self.execution_snapshot),
        )

    async def _artifacts(self, *, required=(), optional=()):
        # MA may register Write outputs after the stable end_turn event. Keep
        # the Session alive until required output bytes have actually arrived.
        deadline = time.monotonic() + ARTIFACT_REGISTRATION_SECONDS
        optional_deadline = time.monotonic() + ARTIFACT_OPTIONAL_SECONDS
        if self.deadline is not None:
            deadline = min(self.deadline, deadline)
            optional_deadline = min(self.deadline, optional_deadline)
        required, optional = set(required), set(optional)
        expected = required | optional
        while True:
            result = await self._download_artifacts()
            # Files API may return only a basename for an output in a nested
            # directory. Match it only when both sides identify a unique file;
            # a supplied directory must still match exactly.
            expected_names = Counter(path.rsplit("/", 1)[-1] for path in expected)
            normalized = [item["path"].removeprefix("/mnt/session/outputs/") for item in result]
            actual_names = Counter(path.rsplit("/", 1)[-1] for path in normalized)
            for item, path in zip(result, normalized, strict=True):
                if ("/" not in path and expected_names[path] == 1 and actual_names[path] == 1):
                    path = next(p for p in expected if p.rsplit("/", 1)[-1] == path)
                if path != item["path"]:
                    item["ma_filename"], item["path"] = item["path"], path
            actual = {item["path"] for item in result}
            missing_required = required - actual
            if not missing_required:
                if not (optional - actual) or time.monotonic() >= optional_deadline:
                    return result
            elif time.monotonic() >= deadline:
                raise ReplayUnsupported("Declared MA outputs unavailable after tool completion: "
                                        + ", ".join(sorted(missing_required)))
            wait_until = deadline if missing_required else optional_deadline
            await asyncio.sleep(max(0, min(1, wait_until - time.monotonic())))

    async def _download_artifacts(self, *, scope_id=None, expected=None):
        result, after, total = [], None, 0
        for _ in range(20):
            page = await self.client.request("GET", "files", params={
                "scope_id": scope_id or self.session_id, "purpose": "agent", "limit": 100,
                **({"after": after} if after else {}),
            })
            for item in page.get("data", []):
                name = item.get("filename") or item.get("name") or item["id"]
                short_name = name.removeprefix("/mnt/session/outputs/")
                if expected is not None and short_name not in expected:
                    continue
                url = item.get("download_url")
                if not url:
                    item = await self.client.request("GET", f"files/{item['id']}")
                    url = item.get("download_url")
                if not url:
                    continue
                from teamEvolver.managed_agents.client import _bounded, validate_url
                validate_url(url.split("?", 1)[0], allow_loopback=self.client.allow_loopback)
                async with self.client.download_http.stream("GET", url) as response:
                    if response.status_code != 200:
                        continue
                    data = await _bounded(response, ARTIFACT_MAX_FILE_BYTES)
                if expected is not None and hashlib.sha256(data).hexdigest() != expected[short_name]:
                    continue
                total += len(data)
                if total > ARTIFACT_MAX_TOTAL_BYTES or len(result) >= 100:
                    raise ReplayUnsupported("Replay artifacts exceed archival limits")
                saved = await self.cap["save_artifact"](name, data, self.owner)
                from ..evidence import archive_evidence
                cache_key = (hashlib.sha256(data).hexdigest(), name.rsplit(".", 1)[-1].lower())
                if cache_key not in self.evidence_cache:
                    self.evidence_cache[cache_key] = await archive_evidence(
                        name, data, saved, lambda path, raw: self.cap["save_artifact"](path, raw, self.owner),
                    )
                evidence = copy.deepcopy(self.evidence_cache[cache_key])
                result.append({**saved, "evidence": evidence, "source_session_id": scope_id or self.session_id,
                               "source_file_id": item["id"], "round": self.turn_num})
            if not page.get("has_more"):
                return result
            after = page.get("last_id")
            if not after:
                raise RuntimeError("MA output pagination missing cursor")
        raise ReplayUnsupported("Replay artifact page limit exceeded")

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.client:
            async def finish():
                try:
                    self.final_diagnostics = {"session_id": self.session_id,
                                              "execution_snapshot": copy.deepcopy(self.execution_snapshot)}
                    if self.session_id:
                        try:
                            events, done = await asyncio.wait_for(self._history(), timeout=20)
                            final = {"events": events, "children_complete": done, "metrics": metrics(events)}
                            self.final_diagnostics.update(
                                observed_metrics=final["metrics"], children_complete=done,
                            )
                        except Exception:
                            final = {"available": False, "reason": "Final MA history unavailable"}
                        saved = await self.cap["save_artifact"](
                            "ma-final-session.json", json.dumps(final, ensure_ascii=False, sort_keys=True).encode(),
                            self.owner,
                        )
                        self.final_diagnostics["final_history"] = saved
                finally:
                    try:
                        await self.cap["cleanup"](self.record["connection_id"], self.owner, self.client)
                    finally:
                        await self.client.close()
            self.cap["run"](finish(), timeout=60)
