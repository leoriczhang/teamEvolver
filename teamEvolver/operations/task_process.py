"""Compose the workbench task timeline and source metadata from durable ledgers."""

from session_ingestion.queries import SessionQueries
from team_replay.repository import ReplayRepository
from team_skills.evolution.repository import EvolutionRepository

_SKILL_COMMANDS = {"skill.evolve", "skill.experience", "skill.validate"}
_EVENT_LIMIT = 100


def _skill_checkpoint(row, kind):
    key = row["id"]
    if key == "__inputs__":
        step = "已固定本轮输入"
    elif key.startswith("__signals__:"):
        step = "已保存会话信号"
    elif key.startswith("__methodology__:"):
        step = "已提取 Skill 方法"
    elif key.startswith(("experience-window:", "experience-auto-window:")):
        step = "提炼窗口已完成"
    elif key.startswith("__experience__:"):
        step = "经验草稿已汇总"
    elif key == "historical_cases":
        step = "已准备历史回放用例"
    elif key == "replay_assessment":
        step = "已保存回放评估"
    else:
        step = "经验归并结果" if kind == "skill.experience" else "Skill 分组结果"
    subject = row["subject"]
    if not subject and key.startswith(("__methodology__:", "__experience__:")):
        subject = key.split(":", 1)[1]
    elif not subject and step in {"经验归并结果", "Skill 分组结果"} and not key.startswith("__"):
        subject = key
    return {
        "id": "skill:" + key, "at": row["at"], "step": step, "subject": subject,
        "outcome": row["outcome"] or row["action"], "candidate": row["experience_candidate"] or row["candidate"],
        "summary": row["summary"] if step == "Skill 分组结果" else None,
        "session_count": row["session_count"], "notes": row["notes"], "methods": row["methods"],
        "signals": row["signals"], "files": row["files"],
    }


class TaskProcess:
    def __init__(self, tx):
        self.sessions = SessionQueries(tx)
        self.skills = EvolutionRepository(tx)
        self.replays = ReplayRepository(tx)

    async def history(self, conn, tenant, start, end, offset, limit):
        rows = await self.skills.activity_history(conn, tenant, start, end, limit + 1, offset)
        return {
            "jobs": [{
                **row, "job_id": row["task_id"],
                "category": "experience" if row["kind"] == "skill.experience" else "skill",
            } for row in rows[:limit]],
            "has_more": len(rows) > limit,
        }

    async def events(self, conn, job, before_at=None, before_id=""):
        kind, ident = job["kind"], job["task_id"]
        events = []
        if kind in _SKILL_COMMANDS:
            rows = await self.skills.activity_events(conn, ident, _EVENT_LIMIT + 1, before_at, before_id)
            events = [_skill_checkpoint(row, kind) for row in rows]
            receipt = await self.skills.activity_result(conn, ident, before_at, before_id)
            if receipt:
                events.append({
                    **receipt, "id": "result:final", "step": "最终结果", "session_count": receipt["sessions"],
                })
        if kind in {"skill.validate", "replay.run", "dataset.run"}:
            cases = await self.replays.activity_events(
                conn, "dataset" if kind == "dataset.run" else "skill", ident, _EVENT_LIMIT + 1, before_at, before_id,
            )
            events += [{
                "id": "case:" + row["id"], "at": row["at"], "subject": row["id"],
                "step": "等待回放返回" if row["stage"] == "historical_waiting" else "回放用例已记录",
                "outcome": row["outcome"], "verdict": row["verdict"],
            } for row in cases]
        events.sort(key=lambda row: (row["at"], row["id"]))
        return {"events": events[-_EVENT_LIMIT:], "truncated": len(events) > _EVENT_LIMIT}

    async def sources(self, conn, job, offset, limit):
        ids = await self.skills.activity_sources(conn, job["task_id"]) if job["kind"] in _SKILL_COMMANDS else []
        page = ids[offset:offset + limit]
        metadata = await self.sessions.report_sources(conn, page)
        return {
            "total": len(ids),
            "items": [{"session_id": sid, "archived": sid in metadata, **metadata.get(sid, {})} for sid in page],
        }
