"""Select bounded tool evidence of production decisions and their outcomes."""
import json
import re

from team_skills.evolution.stages.trace_analyze import _tool_error_signals
from teamEvolver.logging_runtime import redact

_SIGNALS = {
    "research": re.compile(
        r"可运行示例|官方文档|开源|授权|许可|覆盖范围|数据来源|方案对比|"
        r"\b(?:quickstart|official docs?|documentation|licen[cs]e|attribution|coverage|data source)\b", re.I,
    ),
    "implementation": re.compile(
        r"\b(?:MapLibre(?: GL JS)?|Three\.js|THREE\.\w+|WebGL|Leaflet|Cesium|D3\.js|Blender|"
        r"import +.+?from |raster-dem|setTerrain|Terrarium|DEM|PMTiles|GeoJSON|hillshade|heightmap|"
        r"vector.tiles?|shaders?|compositing|FFmpeg|seed(?:ance|ream|3d)\w*)\b|高程|瓦片|地形|材质|渲染器", re.I,
    ),
    "appearance": re.compile(
        r"等高线|色带|地貌|海岸|坡面|阴影|照明|配色|画风|叙事|旁白|取景|相机|视口|"
        r"\b(?:camera|viewport|contours?|palette|lighting|texture|style|layer)\b", re.I,
    ),
    "verification": re.compile(
        r"visible.delivery|sha256|frame_count|render(?:ed)?[ :]+\d|capture(?:d)?[ :]+\d|"
        r"decode|pixel|footage|抽帧|验收|成片|帧数|回执|可辨|对齐|入镜", re.I,
    ),
}
_FAILURE = re.compile(r"(?im)^\s*(?:Traceback \(most recent call last\)|"
                      r"(?:exit[_ ]?code|returncode)\s*[:=]\s*[1-9]\d*\b|"
                      r"(?:error|failed):\s)|\"(?:is_error|has_error)\"\s*:\s*true|"
                      r"\"(?:status|task_status)\"\s*:\s*\"(?:failed|error|cancelled|timed_out)\"")
_PRIVATE_URL = re.compile(r"https?://[^\s\"'<>]+")
_REFERENCE = re.compile(r"/(?:mnt/skills|\.agents/skills)/|/references/.*\.md|SKILL\.md", re.I)
_SHELL_READ = re.compile(r"^\s*(?:cat|head|tail|less|sed|grep|rg|nl)\b")
_SEARCH_TOOLS = {"web_search", "web_fetch", "search_web", "websearch", "webfetch"}


def excerpt(text, limit):
    return redact(text[:limit * 2])[:limit] if isinstance(text, str) else ""


def _matches(text, pattern, *, limit=2):
    return " … ".join(excerpt(text[max(0, m.start() - 48):m.end() + 117], 210)
                      for m in list(pattern.finditer(text))[:limit])


def _action(call):
    function = call.get("function") or {}
    raw = function.get("arguments")
    try:
        values = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return ""
    if not isinstance(values, dict):
        return ""
    # Only pass selected excerpts of operations, never dump the whole arguments.
    return "\n".join(v for k in ("command", "description", "file_path", "path", "content",
                                 "new_string", "query") if isinstance(v := values.get(k), str))[:24_000]


def _failed_result(result):
    text = result.get("content")
    return result.get("has_error") or (isinstance(text, str) and _FAILURE.search(text[:24_000]))


def production_receipts(turn):
    """Keep diverse evidence across a long turn, including middle and child steps."""
    tracks = [turn, *(t for t in turn.get("agent_threads") or [] if isinstance(t, dict))]
    calls = {c.get("id"): c for track in tracks for c in track.get("tool_calls") or []
             if isinstance(c, dict) and c.get("id")}
    selected = {key: [] for key in _SIGNALS}
    seen = set()
    for track in tracks:
        for result in track.get("tool_results") or []:
            if not isinstance(result, dict) or _failed_result(result):
                continue
            tool = excerpt(result.get("tool_name"), 80)
            text = result.get("content")
            if not tool or not isinstance(text, str) or not text.strip():
                continue
            raw = text[:24_000]
            action = _action(calls.get(result.get("tool_call_id"), {}))
            kind = tool.lower()
            if raw.strip().lower().startswith("sandbox is initializing"):
                continue
            if _REFERENCE.search(action) and (kind in {"read", "glob", "grep"}
                                              or (kind == "bash" and _SHELL_READ.match(action))):
                continue  # Reading a guide does not implement it.
            raw, action = (_PRIVATE_URL.sub("[URL]", segment) for segment in (raw, action))
            for group, pattern in _SIGNALS.items():
                if kind in _SEARCH_TOOLS and group != "research":
                    continue
                output = _matches(raw, pattern)
                invoked = _matches(action, pattern)
                if not output and not invoked:
                    continue
                key = (group, tool, output, invoked)
                if key in seen:
                    continue
                seen.add(key)
                selected[group].append((bool(output) + bool(invoked), {
                    "role": group, "tool": tool,
                    "result": output or excerpt(raw, 150),
                    **({"action": invoked} if invoked else {}),
                }))
    # Keep observations from both halves of a long run. Prefer paired
    # evidence so a late flood of screenshots does not displace build details.
    receipts = []
    for items in selected.values():
        if len(items) <= 4:
            receipts.extend(item for _, item in items)
            continue
        mid = len(items) // 2
        for half in (items[:mid], items[mid:]):
            ids = sorted(sorted(range(len(half)), key=lambda i: (-half[i][0], -i))[:2])
            receipts.extend(half[i][1] for i in ids)
    return receipts


def turn_evidence(turn, production=None):
    errors = _tool_error_signals(turn)
    for thread in turn.get("agent_threads") or []:
        if isinstance(thread, dict):
            errors.extend(_tool_error_signals(thread))
    results = []
    for result in turn.get("tool_results") or []:
        if not isinstance(result, dict):
            continue
        if _failed_result(result):
            if not result.get("has_error"):
                errors.append(f"{result.get('tool_name', '')}: {excerpt(result.get('content'), 150)}")
        else:
            results.append(result)
    assistant = turn.get("response_text") or ""
    if not isinstance(assistant, str):
        assistant = ""
    production = production_receipts(turn) if production is None else production
    return {
        "tool_errors": list(dict.fromkeys(excerpt(e, 180) for e in errors))[:8],
        "user": excerpt(turn.get("prompt_text"), 1300),
        "assistant": (excerpt(assistant[:600], 600) + " … " + excerpt(assistant[-1100:], 1100)
                      if len(assistant) > 1700 else excerpt(assistant, 1700)),
        "tool_receipts": [{"tool": excerpt(r.get("tool_name"), 80), "result": excerpt(r.get("content"), 180)}
                          for r in results[-4:]],
        **({"production_receipts": production} if production else {}),
    }
