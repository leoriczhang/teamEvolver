"""Fenced cloud Skill edits, native versions, deployment and durable receipts."""
from __future__ import annotations

import re

from team_skills.library.bundle import bundle_tree_sha256, decode_bundle_payload
from team_skills.library.repository import require_validated_update
from teamEvolver.managed_agents.membership import member_refs

from . import routing_merge
from .discovery import agent_graph, graph_postorder, skill_archive
from .effects import Effects
from .repository import MARepository
from .synchronization import update_agent


async def write_skill(task, services, client, connection, operation):
    provider, repo = services.extras["cloud_skill_provider"], MARepository(services.tx)
    request = operation["input"]["request"]
    name, ident, base = request["name"], request["skill_id"], request["base_version"]
    action = request["action"]
    merge = request["metadata"].get("ma_routing_merge")
    checkpoint = operation["checkpoint"]
    if merge and (not request["metadata"].get("candidate_id") or
                  action != ("update" if merge["target_ref"]["version"] else "publish")):
        raise ValueError("方舟归并必须发布已审阅的保留入口候选")
    if request["metadata"].get("candidate_id") and not request["agents"]:
        raise ValueError("Candidate publication requires at least one target MA member")
    effect_id = task.task_id + ":skill"
    effects = Effects(services, task.tenant_id, task.subject_id, task.task_id, task=task)
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        prior_effect = await repo.effect(conn, effect_id)
        validator = services.extras.get("cloud_candidate_guard")
        if validator:
            await validator(conn, task, request)
        if action == "bind":
            current = next((r["record"] for r in await repo.all_resources(conn, task.subject_id, kind="skill")
                            if r["logical_name"] == name), {})
            if set(current.get("desired_agents") or []) != set(request["agents"]):
                raise ValueError("MA target members changed after acceptance; reload before binding")
    if merge:
        await routing_merge.preflight(client, connection, request, merge, checkpoint)
    reuse_version = action == "bind" or request.get("no_change")
    # A confirmed upload can be resumed even though it already advanced the head.
    if not prior_effect or prior_effect["status"] == "failed":
        if ident:
            remote = await client.request("GET", f"skills/{ident}")
            latest = int(remote.get("latest_version") or 0)
            if latest != base and not (request["action"] == "delete" and latest == 0):
                raise ValueError("Cloud Skill changed after acceptance; reload before publishing")
            # MA titles belong to native versions. Identical bytes still need
            # a new version to replace an old internal recovery label.
            if action != "bind" and re.fullmatch(r"te-[0-9a-f]{32}", remote.get("display_title") or ""):
                reuse_version = False
        elif base:
            raise ValueError("New cloud Skill cannot have an existing base version")
    if prior_effect and prior_effect["kind"] == "cloud-skill-version":
        reuse_version = False
    if reuse_version:
        meta, bundle = await provider.fetch_version(task.tenant_id, connection, client, ident, name, base)
        if request.get("bundle") is not None and (
            meta["tree_sha256"] != bundle_tree_sha256(decode_bundle_payload(request["bundle"]))
        ):
            raise ValueError("Cloud unchanged package readback mismatch")
        version, tree = base, meta["tree_sha256"]
        receipt = {"id": ident, "version": str(base), "reused": True}
    elif action == "delete":
        async def remove():
            from teamEvolver.managed_agents import MAError
            versions = await client.listing(f"skills/{ident}/versions")
            if any(int(v["version"]) > base for v in versions):
                raise ValueError("Cloud Skill advanced during deletion; review the new version")
            # MA rejects Skill deletion while versions exist. Preserve checked
            # historical bytes before removing each owned version by native ID.
            for item in sorted(versions, key=lambda v: int(v["version"])):
                native = int(item["version"])
                await provider.fetch_version(task.tenant_id, connection, client, ident, name, native)

                async def drop(native=native):
                    await client.request("DELETE", f"skills/{ident}/versions/{native}")
                    return {"id": ident, "version": str(native), "deleted": True}

                async def gone(row, native=native):
                    try:
                        await client.request("GET", f"skills/{ident}/versions/{native}")
                    except MAError as exc:
                        if exc.status == 404:
                            return {"id": ident, "version": str(native), "deleted": True}
                        raise
                    return None
                await effects.apply(effect_id + f":version:{native}", "cloud-skill-version-delete",
                                    {"skill_id": ident, "version": native}, drop, gone)
            await client.request("DELETE", f"skills/{ident}")
            try:
                await client.request("GET", f"skills/{ident}")
            except MAError as exc:
                if exc.status != 404:
                    raise
            else:
                raise ValueError("Deleted cloud Skill remains readable")
            return {"id": ident, "deleted": True}
        async def removed(row):
            from teamEvolver.managed_agents import MAError
            try:
                await client.request("GET", f"skills/{ident}")
            except MAError as exc:
                if exc.status == 404:
                    return {"id": ident, "deleted": True}
                raise
            # DELETE targets the same resource ID and is idempotent. A readable
            # resource permits resuming its staged version cleanup after a
            # partial deletion, while each version has its own durable receipt.
            return await remove()
        version, tree = base, ""
    else:
        if action == "rollback":
            _, bundle = await provider.fetch_version(
                task.tenant_id, connection, client, ident, name, request["target_version"],
            )
        else:
            bundle = decode_bundle_payload(request["bundle"])
        if ident and base:
            _, baseline = await provider.fetch_version(task.tenant_id, connection, client, ident, name, base)
            require_validated_update(baseline, bundle, request.get("source"), request["metadata"])
        if request["metadata"].get("generated_boilerplate_cleanup"):
            from team_skills.evolution.generated_boilerplate import clean_generated_bundle
            if (not ident or not base or request.get("source") != "operator-release" or action != "update"
                    or baseline == bundle or clean_generated_bundle(baseline) != bundle):
                raise ValueError("Generated boilerplate cleanup can only remove verified Skill boilerplate")
        from team_skills.transfer.packages import package
        archive = skill_archive(package(name, bundle))
        tree = bundle_tree_sha256(bundle)
        intent = {"skill_id": ident, "name": name, "base_version": base, "tree_sha256": tree}
        if prior_effect:
            # In-flight effects retain their immutable intent and legacy
            # recovery title across upgrades.
            if any(prior_effect["intent"].get(k) != v for k, v in intent.items()):
                raise ValueError("Cloud Skill upload intent changed")
            intent = prior_effect["intent"]
        else:
            intent["title"] = name
            if not ident:
                native_skills = await client.listing("skills", source="custom")
                if merge and any(s.get("name") == name for s in native_skills):
                    raise ValueError("方舟已有同名 Skill，请更换归并名称")
                intent["existing_skill_ids"] = sorted(s["id"] for s in native_skills)
        title = intent["title"] if not ident else name

        async def recover(row):
            frozen = row["intent"]
            ids = [ident] if ident else [
                s["id"] for s in await client.listing("skills", source="custom")
                if s.get("display_title") == frozen["title"] and s.get("name") == name
                and s["id"] not in frozen.get("existing_skill_ids", [])
            ]
            matches = []
            for sid in ids:
                for item in await client.listing(f"skills/{sid}/versions"):
                    native = int(item["version"])
                    if native <= base:
                        continue
                    meta, _ = await provider.fetch_version(task.tenant_id, connection, client, sid, name, native)
                    if meta["tree_sha256"] == tree:
                        matches.append({"id": sid, "version": str(native)})
            return matches[0] if len(matches) == 1 else None

        async def upload():
            result = await client.upload_skill(name, archive, skill_id=ident, display_title=title)
            return {**result, "id": ident or result.get("skill_id") or result["id"],
                    "version": str(result.get("version") or result["latest_version"])}

        receipt = await effects.apply(
            effect_id, "cloud-skill-version",
            intent,
            upload, recover,
        )
        ident, version = receipt["id"], int(receipt["version"])
        meta, _ = await provider.fetch_version(task.tenant_id, connection, client, ident, name, version)
        remote = await client.request("GET", f"skills/{ident}")
        # MA assigns max+1 but does not expose upload CAS. A raced version stays
        # in history and is never falsely reported/deployed as a guarded publish.
        if version != base + 1 or int(remote["latest_version"]) != version:
            raise ValueError("Concurrent cloud Skill update; uploaded version retained, deployment paused")
        if meta["tree_sha256"] != tree:
            raise ValueError("Cloud Skill file tree readback mismatch")
        native = await client.request("GET", f"skills/{ident}/versions/{version}")
        if native.get("display_title") != title:
            raise ValueError("Cloud Skill display title readback mismatch")

    targets = set(request["agents"])
    if merge:
        if "routing_merge_version" not in checkpoint:
            async with services.tx.tenant_tx(task.tenant_id) as conn:
                await services.tasks.require_current(conn, task)
                checkpoint = {**checkpoint, "routing_merge_version": version, "routing_merge_id": ident}
                await repo.checkpoint(conn, task.task_id, checkpoint)
        elif checkpoint["routing_merge_version"] != version:
            raise ValueError("方舟归并恢复时的目标版本不一致")
        readback, floating_targets = await routing_merge.deploy(
            client, effects, connection["config"]["entry_agent_id"], routing_merge.resolved(merge, ident),
            version, task.task_id,
        )
    else:
        readback, floating_targets = await deploy_single(
            client, effects, connection, task.task_id, name, ident, version, targets, action,
        )
    if action == "delete":
        # MA may reject deletion while attached. Detach and verify the graph
        # first; durable Agent receipts make this order safe to resume.
        receipt = await effects.apply(effect_id, "cloud-skill-delete",
                                      {"skill_id": ident, "base_version": base}, remove, removed)
    else:
        remote = await client.request("GET", f"skills/{ident}")
        if int(remote["latest_version"]) != version:
            raise ValueError("Cloud Skill advanced during deployment; publication requires review")
    result = {
        "name": name, "skill_id": ident, "version": version, "previous_version": base,
        "action": action,
        "status": ("bindings_updated" if action == "bind" else
                   "unchanged" if reuse_version and not merge else "published"),
        "skill_backend": "managed-agents",
        "deployment_status": "deleted" if action == "delete" else "bound" if targets else "unbound",
        "bound_agents": sorted(targets) if action != "delete" else [],
        "mutation_id": request["mutation_id"], "deleted": action == "delete",
        "restored_from": request["target_version"], "files": sorted(bundle) if action != "delete" else [],
        **({"new_version": version} if action == "rollback" else {}),
        "written": sorted(bundle) if action != "delete" and not reuse_version else [],
        "cloud": {"synced": True}, "readback_verified": True,
    }
    if merge:
        result["routing_decision"] = {"target": name, "sources": [r["name"] for r in merge["sources"]],
                                      "reason": merge["reason"], "connection_id": task.subject_id}
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        records = {r["logical_name"]: r["record"] for r in await repo.all_resources(
            conn, task.subject_id, kind="skill"
        )}
        binding = {
            **records.get(name, {}), "id": ident, "name": name, "version": str(version), "source_version": str(version),
            "latest_version": str(version), "bound_version": str(version) if targets else None,
            "bound_versions": {m: str(version) for m in targets - floating_targets}, "agents": sorted(targets),
            "latest_agents": sorted(floating_targets),
            "tree_sha256": tree, "skill_backend": "managed-agents", "deleted": action == "delete",
        }
        if merge:
            binding["desired_agents"] = sorted(targets)
            for route in merge["sources"]:
                old = records.get(route["name"])
                if not old or old.get("id") != route["skill_id"]:
                    raise ValueError("方舟归并来源身份已变化")
                await repo.bind(conn, tenant_id=task.tenant_id, connection_id=task.subject_id,
                                kind="skill", name=route["name"], record={
                                    **old, "version": None, "source_version": None, "bound_version": None,
                                    "agents": [], "desired_agents": [], "latest_agents": [], "bound_versions": {},
                                })
        finalize = services.extras.get("cloud_skill_committed")
        if finalize and (not reuse_version or request["metadata"].get("candidate_id")):
            await finalize(conn, task, request, result, binding)
        await repo.bind(conn, tenant_id=task.tenant_id, connection_id=task.subject_id,
                        kind="skill", name=name, record=binding)
        for member, value in readback["agents"].items():
            await repo.bind(conn, tenant_id=task.tenant_id, connection_id=task.subject_id, kind="agent", name=member,
                            record={"id": member, "version": str(value["version"]),
                                    "name": value.get("name"), "snapshot": value})
        await repo.checkpoint(conn, task.task_id, {**checkpoint, "receipt": receipt}, result)
    # Reconciliation observes the cloud and records the full graph/environment;
    # it never uploads a TE library copy.
    from .commands import enqueue
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await enqueue(conn, services, tenant_id=task.tenant_id, connection_id=task.subject_id,
                      kind="ma.reconcile", operation_id=task.task_id + ":observe")
    return result


async def deploy_single(client, effects, connection, task_id, name, ident, version, targets, action):
    graph = await agent_graph(client, connection["config"]["entry_agent_id"])
    if not targets <= set(graph["agents"]):
        raise ValueError("Selected MA members are absent from the current Agent graph")
    # Merge against actual live references, preserving unrelated external edits.
    # MA follows the cloud head when a member's Skill reference omits version.
    # Publishing new bytes should not turn that reference into a pinned one.
    floating_targets = {
        member for member in targets
        if action != "delete" and any(r.get("skill_id") == ident and r.get("version") is None
                                      for r in graph["agents"][member].get("skills") or [])
    }
    versions, affected = {}, targets - floating_targets
    for member in graph_postorder(graph):
        current = graph["agents"][member]
        refs = [r for r in current.get("skills") or [] if r.get("skill_id") == ident]
        bound = refs[0].get("version") if refs else str(version)
        if refs and member not in floating_targets:
            affected.add(member)
        entry = member == graph["entry_agent_id"]
        children = member_refs(current, entry=entry)
        if any(c.get("id") in affected for c in children):
            affected.add(member)
        expected = {} if member in floating_targets else {
            name: {"id": ident, "version": bound, "agents": [member] if refs else []}
        }
        desired = {} if member in floating_targets else {
            name: {"id": ident, "version": str(version), "agents": sorted(targets)}
        }
        value = (await update_agent(
            client, effects, member, desired, desired if action != "delete" else {}, versions,
            {name} if action == "delete" else set(), task_id, expected, entry=entry,
        ) if member in affected else current)
        versions[member] = {"id": member, "version": str(value["version"]), "name": value.get("name")}
    readback = await agent_graph(client, connection["config"]["entry_agent_id"])
    for member, agent in readback["agents"].items():
        refs = [r for r in agent.get("skills") or [] if r.get("skill_id") == ident]
        wanted = action != "delete" and member in targets
        desired_version = None if member in floating_targets else str(version)
        if (wanted and not any(
            (str(r["version"]) if r.get("version") is not None else None) == desired_version for r in refs
        )) or (not wanted and refs):
            raise ValueError("Cloud Skill Agent reference readback mismatch")
    return readback, floating_targets
