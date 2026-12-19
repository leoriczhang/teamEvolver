"""Tool registry, implementations, and the code-owned protocol appendix.

The appendix is appended to the (Prompt-Studio-overridable) task card by the
runner and is NOT overridable: the loop protocol, the tool contracts and
the final-decision schemas are mechanical contracts owned by this code.
Studio overrides should describe the mission and the editing rules, not
the wire format.
"""

from __future__ import annotations

import inspect
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from team_skills.config import SkillsModuleConfig
from team_skills.evolution.kernel.enums import SLUG_RE
from team_skills.evolution.kernel.skill_edits import apply_skill_edits, format_edit_failures
from teamEvolver.prompts.skills.agent import (
    CREATE_FINAL_SCHEMA,
    EVOLVE_FINAL_SCHEMA,
    FINAL_PROTOCOL,
    MERGE_FINAL_PROTOCOL,
    PENDING_CANDIDATE_PROTOCOL,
    PROTOCOL_INTRO,
    READ_CANDIDATE_DOC,
    TOOL_SECTION_HEADING,
)
from teamEvolver.prompts.skills.agent import (
    EVIDENCE_SCHEMA as _EVIDENCE_SCHEMA,
)
from teamEvolver.prompts.skills.agent import (
    PLAN_SCHEMA as _PLAN_SCHEMA,
)
from teamEvolver.prompts.skills.agent import (
    TOOL_DOCS as _TOOL_DOCS,
)

# Per-part read caps (chars). Effect first, but bounded so one runaway
# observation cannot blow the context window.
_READ_CAPS = {
    "summary": 12000,
    "user_turns": 16000,
    "trajectory": 30000,
    "tail": 4000,
    "full": 36000,
    "source_contract": 10000,
}
_SEARCH_MAX_MATCHES = 20
_LIBRARY_SKILL_CAP = 20000
_GENERALIZATION_MAX_SUSPECTS = 40


@dataclass
class ToolContext:
    """Everything the tools need, including the staged-edit state."""

    stage: str
    skill_name: str = ""
    sessions: list[dict] = field(default_factory=list)
    current_skill: Optional[dict] = None
    existing_skill_names: list[str] = field(default_factory=list)
    read_library_names: set[str] = field(default_factory=set)
    library_reader: Optional[Callable[[str], Any]] = None
    candidate_reader: Optional[Callable[[str], Any]] = None
    read_candidate_ids: list[str] = field(default_factory=list)
    relevant_candidate_ids: list[str] = field(default_factory=list)
    bundle_contract: dict[str, Any] = field(default_factory=lambda: SkillsModuleConfig(0, {}).bundle_edit_options)
    compact_source_contracts: bool = False

    original_content: str = ""
    staged_content: str = ""
    editable_files: dict[str, str] = field(default_factory=dict)
    applied_edits: int = 0
    propose_attempts: int = 0
    read_session_ids: list[str] = field(default_factory=list)
    read_outcome_ids: set[str] = field(default_factory=set)
    read_bundle_paths: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.sessions = list(self.sessions or [])
        skill = self.current_skill or {}
        content = str(skill.get("content") or "")
        self.original_content = content
        self.staged_content = content
        editable = skill.get("_editable_bundle_files")
        self.editable_files = dict(editable) if isinstance(editable, dict) else {}
        self.sessions_by_id = {
            str(session.get("session_id") or "?"): session for session in self.sessions
        }


def _heading_list(content: str, limit: int = 40) -> list[str]:
    return [
        line.strip()
        for line in content.splitlines()
        if line.lstrip().startswith("#")
    ][:limit]


def _nearest_heading(content: str, position: int) -> str:
    for line in reversed(content[:position].splitlines()):
        if line.lstrip().startswith("#"):
            return line.strip()
    return "(frontmatter/intro)"


async def _tool_read_session(ctx: ToolContext, args: dict) -> dict:
    session_id = str(args.get("session_id") or "").strip()
    part = str(args.get("part") or "full").strip().lower()
    if part not in _READ_CAPS:
        return {"ok": False, "error": f"part 必须是 {'|'.join(_READ_CAPS)} 之一"}
    session = ctx.sessions_by_id.get(session_id)
    if session is None:
        return {
            "ok": False,
            "error": f"unknown session_id: {session_id}",
            "known": list(ctx.sessions_by_id)[:50],
        }
    from team_skills.evolution.source_context import contract_index, source_contract
    contract = source_contract(session)
    if part == "source_contract":
        index = contract_index(contract)
        agent_id = str(args.get("agent_id") or (contract.get("entry_agent_id") or "")).strip()
        agents = contract.get("agents") or []
        agent = next((a for a in agents if str(a.get("id")) == agent_id), None)
        if not agent and not agent_id and len(agents) == 1:
            agent = agents[0]
        if not agent:
            return {"ok": True, "session_id": session_id, "part": part, "source_contract": index,
                    "content": "", "note": "Select an agent_id from the source contract index"}
        offset = args.get("offset", 0)
        if type(offset) is not int or offset < 0:
            return {"ok": False, "error": "offset must be a nonnegative integer"}
        system = agent.get("system") or ""
        end = offset + _READ_CAPS[part]
        return {"ok": True, "session_id": session_id, "part": part, "agent_id": agent.get("id"),
                "content": system[offset:end], "next_offset": end if end < len(system) else None,
                "source_contract": index}
    if ctx.compact_source_contracts:
        contract = contract_index(contract)
    summary = str(session.get("_summary") or "")
    trajectory = str(session.get("_trajectory") or "")
    turn_text_clipped = False
    if part == "summary":
        text = summary
    elif part == "user_turns":
        lines = []
        turns = session.get("_sop_turns") or [
            {"turn": t.get("turn_num") or i, "text": t.get("prompt_text")}
            for i, t in enumerate(session.get("turns") or [], 1) if isinstance(t, dict)
        ]
        for turn in turns:
            prompt = str(turn.get("text") or "").strip()
            if prompt:
                turn_text_clipped |= len(prompt) > 1500
                lines.append(f"Turn {turn['turn']}: {prompt[:1500]}"
                             + ("…(本轮截断)" if len(prompt) > 1500 else ""))
        text = "\n\n".join(lines)
    elif part == "trajectory":
        text = trajectory
    elif part == "tail":
        text = trajectory[-_READ_CAPS["tail"] :]
    else:
        text = f"{summary}\n\n---\n\n{trajectory}" if (summary or trajectory) else ""
    cap = _READ_CAPS[part]
    if part == "user_turns" and len(text) > cap:
        half = (cap - 32) // 2
        text = text[:half] + "\n…(中间用户轮次截断)…\n" + text[-half:]
        turn_text_clipped = True
    truncated = turn_text_clipped or len(text) > cap
    if len(text) > cap:
        text = text[:cap] + "\n…(截断；可用 part=tail 或 part=summary 读取其余部分)"
    if not text.strip():
        return {
            "ok": True,
            "session_id": session_id,
            "part": part,
            "content": "",
            "note": "该会话没有所请求的证据",
            "source_contract": contract,
        }
    if session_id not in ctx.read_session_ids:
        ctx.read_session_ids.append(session_id)
    if part in {"full", "trajectory", "tail"} and trajectory.strip():
        ctx.read_outcome_ids.add(session_id)
    return {
        "ok": True,
        "session_id": session_id,
        "part": part,
        "content": text,
        "truncated": truncated,
        "source_contract": contract,
    }


async def _tool_search_sessions(ctx: ToolContext, args: dict) -> dict:
    query = str(args.get("query") or "").strip()
    if not query:
        return {"ok": False, "error": "query 必填"}
    try:
        pattern = re.compile(query, re.IGNORECASE)
    except re.error:
        pattern = re.compile(re.escape(query), re.IGNORECASE)
    matches: list[dict] = []
    for session in ctx.sessions:
        session_id = str(session.get("session_id") or "?")
        for field_name, label in (("_summary", "summary"), ("_trajectory", "trajectory")):
            text = str(session.get(field_name) or "")
            found = pattern.search(text)
            if not found:
                continue
            start = max(0, found.start() - 120)
            snippet = " ".join(text[start : found.end() + 120].split())
            matches.append(
                {"session_id": session_id, "field": label, "snippet": snippet[:300]}
            )
            break
        if len(matches) >= _SEARCH_MAX_MATCHES:
            break
    return {
        "ok": True,
        "query": query,
        "matches": matches,
        "matched_sessions": [m["session_id"] for m in matches],
    }


async def _tool_read_skill(ctx: ToolContext, args: dict) -> dict:
    if ctx.stage != "evolve_skill" or not ctx.current_skill:
        return {
            "ok": False,
            "error": "read_skill 仅在 evolve_skill 阶段可用（当前没有待改进的 skill）",
        }
    skill = ctx.current_skill
    out: dict[str, Any] = {
        "ok": True,
        "name": skill.get("name", ""),
        "description": skill.get("description", ""),
        "category": skill.get("category", "general"),
        "content": ctx.staged_content,
        "note": (
            "这是当前正文（含已暂存的编辑）。propose_edits 的 old_string/anchor "
            "必须从这份 content 逐字节复制——包括反斜杠转义、缩进、空行与标点风格。"
        ),
    }
    if ctx.editable_files:
        out["editable_files"] = {
            path: len(text) for path, text in sorted(ctx.editable_files.items())
        }
    return out


async def _tool_read_bundle_file(ctx: ToolContext, args: dict) -> dict:
    path = str(args.get("path") or "").strip()
    if path not in ctx.editable_files:
        return {
            "ok": False,
            "error": f"该路径不可编辑或不存在：{path}",
            "available": sorted(ctx.editable_files),
        }
    ctx.read_bundle_paths.add(path)
    return {"ok": True, "path": path, "content": ctx.editable_files[path]}


async def _tool_read_library_skill(ctx: ToolContext, args: dict) -> dict:
    name = str(args.get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "name 必填"}
    if ctx.library_reader is None:
        return {"ok": False, "error": "library reader 不可用（本阶段无法读取技能库）"}
    result = ctx.library_reader(name)
    if inspect.isawaitable(result):
        result = await result
    content = str(result or "")
    if not content:
        return {"ok": False, "error": f"技能库中没有该技能：{name}"}
    truncated = len(content) > _LIBRARY_SKILL_CAP
    ctx.read_library_names.add(name)
    return {
        "ok": True,
        "name": name,
        "content": content[:_LIBRARY_SKILL_CAP],
        "truncated": truncated,
    }


async def _tool_read_candidate(ctx: ToolContext, args: dict) -> dict:
    candidate_id = str(args.get("candidate_id") or "")
    if not ctx.candidate_reader:
        return {"ok": False, "error": "Candidate catalog is unavailable"}
    result = await ctx.candidate_reader(candidate_id)
    if candidate_id not in ctx.read_candidate_ids:
        ctx.read_candidate_ids.append(candidate_id)
    return {"ok": True, **result}


async def _tool_propose_edits(ctx: ToolContext, args: dict) -> dict:
    if not ctx.staged_content:
        return {"ok": False, "error": "没有可编辑的当前正文（read_skill 先确认）"}
    edits = args.get("edits")
    ctx.propose_attempts += 1
    application = apply_skill_edits(ctx.staged_content, edits)
    if not application.ok:
        return {
            "ok": False,
            "error": "编辑应用失败（本轮整批未生效，正文未变）",
            "failures": format_edit_failures(application.failures),
            "hint": (
                "old_string/anchor 必须从当前正文逐字节复制——包括反斜杠转义"
                '（如 JSON 示例中的 \\"）、缩进、空行与标点风格；匹配必须恰好一次。'
                "修正失败项后重新调用 propose_edits（可保留未失败的编辑）。"
            ),
        }
    before_chars = len(ctx.staged_content)
    ctx.staged_content = application.content
    ctx.applied_edits += application.applied
    return {
        "ok": True,
        "applied": application.applied,
        "total_applied_edits": ctx.applied_edits,
        "chars_before": before_chars,
        "chars_after": len(application.content),
        "headings": _heading_list(application.content),
        "note": "编辑已暂存生效；final 提交 improve_skill 时省略 content 即使用该结果",
    }


_GENERALIZATION_PATTERNS: list[tuple[str, str]] = [
    ("absolute_path", r"(?:/Users/|/home/|/root/|/tmp/|/var/folders/|[A-Za-z]:\\\\)[^\s\"'`\)\]]+"),
    ("date", r"\b20\d{2}[-/.]\d{1,2}(?:[-/.]\d{1,2})?\b"),
    ("long_id", r"\b\d{7,}\b"),
    ("uuid", r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"),
]


async def _tool_check_generalization(ctx: ToolContext, args: dict) -> dict:
    content = ctx.staged_content or ctx.original_content
    if not content:
        return {"ok": False, "error": "没有可检查的正文"}
    suspects: list[dict] = []
    for kind, pattern in _GENERALIZATION_PATTERNS:
        for match in re.finditer(pattern, content):
            suspects.append(
                {
                    "kind": kind,
                    "snippet": " ".join(content[match.start() : match.start() + 80].split())[:80],
                    "section": _nearest_heading(content, match.start()),
                }
            )
            if len(suspects) >= _GENERALIZATION_MAX_SUSPECTS:
                break
        if len(suspects) >= _GENERALIZATION_MAX_SUSPECTS:
            break
    return {
        "ok": True,
        "checked_chars": len(content),
        "suspects": suspects,
        "note": (
            "这些只是嫌疑项，由你判定：环境稳定事实（端口/端点/固定 schema/领域规则）"
            "应保留具体写法；任务实例取值（本次路径/日期/数据集 ID/主体）应参数化为占位符"
            "并说明推导方式"
        ),
    }


async def _tool_check_name(ctx: ToolContext, args: dict) -> dict:
    name = str(args.get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "name 必填"}
    if not SLUG_RE.match(name):
        return {"ok": False, "error": f"name 不是合法 slug（小写字母数字与连字符）：{name}"}
    existing = set(ctx.existing_skill_names)
    if name in existing:
        return {
            "ok": False,
            "error": f"技能库中已存在同名技能：{name}",
            "hint": "换一个面向能力、简短、动作导向的名称后重试",
        }
    if ctx.skill_name and name == ctx.skill_name:
        return {"ok": False, "error": f"name 与当前技能同名：{name}"}
    return {"ok": True, "name": name}


_STAGE_TOOLS: dict[str, list[str]] = {
    "evolve_skill": [
        "read_candidate",
        "read_session",
        "search_sessions",
        "read_skill",
        "read_bundle_file",
        "propose_edits",
        "check_generalization",
    ],
    "create_skill": [
        "read_candidate",
        "read_session",
        "search_sessions",
        "read_library_skill",
        "check_name",
    ],
    "merge": [],
}


class ToolRegistry:
    """Dispatches tool calls and renders per-call observations."""

    def __init__(self, ctx: ToolContext, *, max_calls_per_round: int = 8) -> None:
        self.ctx = ctx
        self.max_calls_per_round = max(1, int(max_calls_per_round))
        self._tools: dict[str, Any] = {
            "read_session": _tool_read_session,
            "search_sessions": _tool_search_sessions,
            "read_skill": _tool_read_skill,
            "read_bundle_file": _tool_read_bundle_file,
            "read_library_skill": _tool_read_library_skill,
            "read_candidate": _tool_read_candidate,
            "propose_edits": _tool_propose_edits,
            "check_generalization": _tool_check_generalization,
            "check_name": _tool_check_name,
        }

    def names_for_stage(self) -> list[str]:
        return list(_STAGE_TOOLS.get(self.ctx.stage, []))

    async def execute(self, calls: Any) -> list[dict]:
        if not isinstance(calls, list):
            calls = []
        observations: list[dict] = []
        if len(calls) > self.max_calls_per_round:
            observations.append(
                {
                    "tool": "(limiter)",
                    "ok": False,
                    "error": f"tool_calls 超过每轮上限 {self.max_calls_per_round}，多余调用被丢弃",
                }
            )
            calls = calls[: self.max_calls_per_round]
        allowed = set(self.names_for_stage())
        for call in calls:
            if not isinstance(call, dict):
                observations.append({"ok": False, "error": "每个 tool call 必须是对象"})
                continue
            name = str(call.get("tool") or "").strip()
            args = call.get("args") if isinstance(call.get("args"), dict) else {}
            handler = self._tools.get(name)
            if handler is None or name not in allowed:
                observations.append(
                    {
                        "tool": name,
                        "ok": False,
                        "error": f"unknown or unavailable tool: {name}",
                        "available": sorted(allowed),
                    }
                )
                continue
            try:
                observation = await handler(self.ctx, args)
                if not isinstance(observation, dict):
                    observation = {"ok": False, "error": "tool returned non-dict"}
            except Exception as exc:  # noqa: BLE001 - one bad tool must not kill the loop
                observation = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            observation.setdefault("tool", name)
            if name == "read_candidate":
                observation.setdefault("candidate_id", str(args.get("candidate_id") or "")[:200])
            observations.append(observation)
        return observations


# ------------------------------------------------------------------ #
# Code-owned protocol appendix                                        #
# ------------------------------------------------------------------ #


def build_protocol_appendix(stage: str, *, max_tool_calls_per_round: int = 8) -> str:
    """The loop protocol + tool contracts + final schema (code-owned)."""
    tool_names = _STAGE_TOOLS.get(stage, [])
    sections = [PROTOCOL_INTRO.format(plan_schema=_PLAN_SCHEMA, max_tool_calls_per_round=max_tool_calls_per_round)]

    if tool_names:
        sections.extend(["", TOOL_SECTION_HEADING, ""])
        for name in tool_names:
            sections.append(
                READ_CANDIDATE_DOC
                if name == "read_candidate" else _TOOL_DOCS[name]
            )
            sections.append("")

    if stage == "merge":
        sections.append(MERGE_FINAL_PROTOCOL)
        return "\n".join(sections)

    sections.append(PENDING_CANDIDATE_PROTOCOL)
    schema = EVOLVE_FINAL_SCHEMA if stage == "evolve_skill" else CREATE_FINAL_SCHEMA
    sections.append(FINAL_PROTOCOL.format(final_schema=schema.replace("EVIDENCE", _EVIDENCE_SCHEMA)))
    return "\n".join(sections)
