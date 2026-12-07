"""Summarize finalized requirement comparisons in a durable Skill worker task."""

import json
from datetime import datetime

from team_replay.history import report_replay
from team_replay.repository import ReplayRepository
from team_skills.evolution.agent.contract import extract_json_object
from team_skills.evolution.model import model_for
from team_skills.evolution.repository import EvolutionRepository
from teamEvolver.prompts.skills.daily_report import REPLAY_SUMMARY, RETRY
from teamEvolver.runtime import HandlerResult

SCHEMA_VERSION = 1
CATEGORIES = {
    (True, False): "regressed", (False, False): "unresolved",
    (True, True): "retained", (False, True): "improved",
}


def _observations(runs):
    for run in runs:
        members = sorted((member["skill_name"], member["revision"]) for member in run["members"])
        for case in run["cases"]:
            historical = case["baseline"]["source"] == "original_session"
            baseline = "original_session" if historical else run["baseline_versions"] or "unversioned_baseline"
            for check in case["checks"]:
                yield {
                    "category": CATEGORIES[check["before"], check["after"]],
                    "scope": {"candidate": members, "baseline": baseline},
                    "run_id": run["run_id"], "case_id": case["case_id"],
                    "case": case["title"] or run["title"],
                    "independent_case": (case["baseline"]["session_id"] if historical else None) or case["case_id"],
                    "requirement": check["text"][:1000],
                    "before": check["before_evidence"][:1200], "after": check["after_evidence"][:1200],
                }


def _validated_groups(raw, observations):
    decoded = json.loads(extract_json_object(raw) or "{}")
    groups = decoded.get("groups")
    if not isinstance(groups, list):
        raise ValueError("missing AI summary groups")
    pending = set(observations)
    output = {key: [] for key in CATEGORIES.values()}
    for group in groups:
        title, finding, refs = group["title"], group["finding"], group["references"]
        if not (isinstance(title, str) and 0 < len(title.strip()) <= 120
                and isinstance(finding, str) and 0 < len(finding.strip()) <= 400
                and isinstance(refs, list) and refs):
            raise ValueError("invalid AI summary group")
        if any(type(ref) is not int or ref not in pending for ref in refs) or len(refs) != len(set(refs)):
            raise ValueError("unknown or repeated AI citation")
        rows = [observations[ref] for ref in refs]
        category, scope = rows[0]["category"], rows[0]["scope"]
        if any(row["category"] != category or row["scope"] != scope for row in rows):
            raise ValueError("AI group mixed categories or version ranges")
        pending.difference_update(refs)
        # Retried runs on the same original session/case do not add independent evidence.
        cases = {row["independent_case"] for row in rows}
        output[category].append({
            "title": title.strip(), "finding": finding.strip(), "case_count": len(cases),
            "evidence": [{key: row[key] for key in ("run_id", "case_id", "case", "requirement", "before", "after")}
                         for row in rows],
        })
    if pending:
        raise ValueError("AI summary omitted evidence")
    return output


async def summarize(llm, runs):
    observations = dict(enumerate(_observations(runs), 1))
    output = {key: [] for key in CATEGORIES.values()}
    # Keep each request bounded by grouping a manageable number of requirements.
    # Keep the same version and category together so the model can merge examples.
    scopes = {}
    for ref, row in observations.items():
        scope = json.dumps(row["scope"], sort_keys=True, ensure_ascii=False)
        scopes.setdefault((scope, row["category"]), []).append(ref)
    ordered = [ref for refs in scopes.values() for ref in refs]
    for index in range(0, len(ordered), 40):
        batch = {ref: observations[ref] for ref in ordered[index:index + 40]}
        data = [{**{key: row[key] for key in ("category", "scope", "requirement", "before", "after")},
                 "reference": ref} for ref, row in batch.items()]
        messages = [{"role": "system", "content": REPLAY_SUMMARY},
                    {"role": "user", "content": json.dumps(data, ensure_ascii=False)}]
        for attempt in range(2):
            raw = await llm.chat(
                messages, response_format={"type": "json_object"}, max_tokens=8192,
                total_timeout_seconds=150, trace_name="skill.evolution.daily_report",
            )
            try:
                groups = _validated_groups(raw, batch)
            except (ValueError, TypeError, AttributeError, KeyError):
                if attempt:
                    raise ValueError("AI daily replay summary did not cite the evidence correctly") from None
                messages = [*messages, {"role": "user", "content": RETRY}]
            else:
                for category, entries in groups.items():
                    output[category].extend(entries)
                break
    return output


async def run_daily_summary(task, services, payload):
    start, end = (datetime.fromisoformat(payload[key]) for key in ("start", "end"))
    repo = ReplayRepository(services.tx)
    runs = []
    for run_id in payload["run_ids"]:
        async with services.tx.tenant_tx(task.tenant_id) as conn:
            record = await repo.get(conn, "skill", run_id)
        if record["finished_at"] and start <= record["finished_at"] < end and (run := report_replay(record)):
            runs.append(run)
    if len(runs) != len(payload["run_ids"]):
        return HandlerResult.fail("daily_report_replay_evidence_changed")
    model = await model_for(services, task.tenant_id, payload["model"])
    groups = await summarize(model, runs)
    result = {"run_ids": payload["run_ids"], "groups": groups}
    async with services.tx.tenant_tx(task.tenant_id) as conn:
        await services.tasks.require_current(conn, task)
        await EvolutionRepository(services.tx).finish(conn, task.task_id, result)
    return HandlerResult.succeed(task.task_id)
