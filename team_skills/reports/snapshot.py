"""Schedule and freeze a tenant's daily report at the Beijing cutoff."""

import json
import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from openai import APIError

from team_replay.history import daily_replay_evidence
from team_skills.commands import enqueue_command
from team_skills.evolution.model import model_for
from team_skills.evolution.repository import EvolutionRepository
from team_skills.reports.queries import DailyReportQueries
from team_skills.reports.summary import brief_inputs, summarize, summarize_brief
from teamEvolver.runtime import HandlerResult

BEIJING = ZoneInfo("Asia/Shanghai")
CUTOFF = time(23)
OPERATION = "daily_report_snapshot"
logger = logging.getLogger(__name__)


def command_id(day):
    return f"daily-report:v2:{day.isoformat()}"


async def daily_report_tick(services, *, tenant_id, now=None):
    now = (now or datetime.now(BEIJING)).astimezone(BEIJING)
    end = datetime.combine(now.date(), CUTOFF, BEIJING)
    if now < end:
        end -= timedelta(days=1)
    start = end - timedelta(days=1)
    job_id = command_id(end.date())
    async with services.tx.tenant_tx(tenant_id) as conn:
        if await EvolutionRepository(services.tx).has_command(conn, tenant_id, job_id):
            return {"state": "scheduled"}
        config = await services.extras["config_repo"].read_tenant_module(conn, "skills")
        request = {"start": start.isoformat(), "end": end.isoformat()}
        _, created = await enqueue_command(
            conn, services, tenant_id=tenant_id, command_id=job_id,
            kind="skill.evolve", worker_kind="skill.daily_report", request=request,
            payload={**request, "operation": OPERATION, "config_revision": config.revision,
                     "model": config.config.get("model") or {}},
        )
    return {"state": "enqueued" if created else "scheduled"}


async def run_snapshot(task, services, payload):
    start, end = (datetime.fromisoformat(payload[key]) for key in ("start", "end"))
    replay_start = end - timedelta(days=2)
    queries = DailyReportQueries(services.tx)
    tenant = task.tenant_id
    events, runs = [], []
    async with services.tx.tenant_tx(tenant) as conn:
        await conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        offset = 0
        while True:
            page = await queries.read(conn, tenant_id=tenant, start=start, end=end, limit=50, offset=offset)
            events.extend(page["events"])
            if offset + 50 >= page["activity_count"]:
                break
            offset += 50
        offset = 0
        while True:
            page = await daily_replay_evidence(conn, services, start=replay_start, end=end, limit=10, offset=offset)
            runs.extend(page["replays"])
            if not page["has_more"]:
                break
            offset += 10

    files, notes, incomplete = brief_inputs(events)

    async def read_bodies(hashes):
        async with services.tx.tenant_tx(tenant) as conn:
            return await queries.experience_bodies(conn, tenant, hashes)

    report = {"start": payload["start"], "end": payload["end"], "replay_start": replay_start.isoformat(),
              "events": events, "replays": runs}
    model = None
    if files or notes or runs:
        model = await model_for(services, tenant, payload["model"])
    report["brief"] = {
        **await summarize_brief(model, files, notes, read_bodies),
        "historical_incomplete": incomplete,
    }
    if runs:
        try:
            report["summary"] = {"groups": await summarize(model, runs)}
        except (APIError, TimeoutError, RuntimeError, ValueError) as error:
            logger.warning("daily_report.replay_summary_unavailable tenant=%s task=%s error=%s",
                           tenant, task.task_id, type(error).__name__)
    for event in events:
        if event["prompt_changes"] is not None:
            event["prompt_changes"].pop("brief_evidence", None)
    for run in runs:
        for case in run["cases"]:
            case.pop("checks")

    # Persist the evidence and summaries together after all model work finishes.
    report = json.loads(json.dumps(report, default=lambda value: value.isoformat()))
    async with services.tx.tenant_tx(tenant) as conn:
        await services.tasks.require_current(conn, task)
        await EvolutionRepository(services.tx).finish(conn, task.task_id, report)
    return HandlerResult.succeed(task.task_id)
