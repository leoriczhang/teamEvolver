"""Describe inputs that are checked by middleware or by the route's own JSON reader.

Only the generated OpenAPI document is changed. Request parsing, status codes and
authorization remain the responsibility of the original handlers.
"""

from copy import deepcopy
from functools import wraps

from teamEvolver.admin.authorization import control_path, public_path

from .control_bodies import BODIES as CONTROL
from .mining_bodies import BODIES as MINING
from .parameters import OVERRIDES, PARAMETERS
from .replay_bodies import BODIES as REPLAY
from .skill_bodies import BODIES as SKILLS

BODIES = {**CONTROL, **REPLAY, **SKILLS, **MINING}

IDEMPOTENT = {
    "POST /api/skills",
    "DELETE /api/skills/{name}",
    "POST /api/skills/import",
    "POST /api/skills/export",
    "POST /api/skill-candidates/{candidate_id}/evaluate",
    "POST /api/skill-candidates/{candidate_id}/validate",
    "POST /api/skill-evolution/trigger",
    "POST /api/skill-evolution/experience",
    "POST /api/skill-evolution/prompts/{stage_id}/test",
    "POST /api/replay-lab/datasets/synthesize",
    "POST /api/replay-lab/runs",
    "POST /api/replay-adapter/code/test",
    "POST /api/replays/{domain}",
    "POST /api/datasets/{dataset_id}/runs",
    "POST /api/aggregation/run",
    "POST /api/memory/maintenance/run",
    "POST /api/ma/connections",
    "PUT /api/ma/connections/{connection_id}/resources/{skill_name}/bindings",
    *(
        "POST /api/ma/connections/{connection_id}/" + suffix
        for suffix in ("discover", "collect", "reconcile", "prompt-evolution")
    ),
    *("POST /api/knowledge-mining/" + suffix for suffix in ("tasks", "upload", "graph", "content")),
    "DELETE /api/knowledge-mining/entry",
}


def _parameter(op, name, where, description, kind="string"):
    params = op.setdefault("parameters", [])
    if not any(p["in"] == where and p["name"].lower() == name.lower() for p in params):
        params.append(
            {"in": where, "name": name, "required": False, "schema": {"type": kind}, "description": description}
        )


def _annotate(schema):
    for path, methods in schema["paths"].items():
        for method, op in methods.items():
            for p in op.get("parameters", []):
                note = OVERRIDES.get((path, p["name"])) or PARAMETERS.get(p["name"])
                if note:
                    p.setdefault("description", note)
            scoped = not control_path(path) and not public_path(path)
            if (scoped or "/tenants/{tenant_id}/" in path) and not path.startswith(("/sync/", "/internal/agents/")):
                _parameter(
                    op,
                    "X-Tenant-Id",
                    "header",
                    "使用控制台登录态调用业务接口时必填；值取自 /api/identity/tenants。机器凭据自行确定租户。",
                )
            if path.startswith("/sync/"):
                _parameter(op, "If-None-Match", "header", "上一响应的 ETag；内容未变时返回 304。")
            key = f"{method.upper()} {path}"
            if key in IDEMPOTENT or (
                path.startswith(("/api/mining/", "/api/mined-jobs/")) and op.get("responses", {}).get("202")
            ):
                _parameter(op, "Idempotency-Key", "header", "相同操作重试时沿用同一个键；新操作使用新键。")
            if path.startswith(("/api/skills", "/api/replay-lab/runs", "/api/skill-candidates")) or key in {
                "POST /api/skill-evolution/trigger",
                "GET /api/skill-evolution/preview",
                "GET /api/skill-evolution/experience/drafts",
                "POST /api/skill-evolution/experience/drafts/publish",
            }:
                if key not in {
                    "GET /api/skill-candidates",
                    "GET /api/replay-lab/runs",
                    "GET /api/replay-lab/runs/{run_id}",
                }:
                    _parameter(op, "X-MA-Connection-Id", "header", "选择 MA 连接；已有候选以绑定的来源连接为准。")
                    _parameter(op, "connection_id", "query", "选择 MA 连接；优先于 X-MA-Connection-Id。")
            if key == "GET /api/sessions":
                _parameter(op, "limit", "query", "最多返回的归档记录数。", "integer")
                _parameter(op, "before", "query", "返回早于此业务时间的记录；翻页取上一页末条的 business_time。")
            if key in {"GET /api/knowledge-mining/content", "DELETE /api/knowledge-mining/entry"}:
                _parameter(op, "uri", "query", "目标文件 URI；提供时优先于 uri_value。")
            if key == "GET /api/mining/ov-sources":
                _parameter(op, "account", "query", "要查询的来源账户，省略使用租户配置。")
            if key in BODIES:
                body = op.setdefault("requestBody", {})
                media = body.setdefault("content", {}).setdefault("application/json", {})
                spec = deepcopy(BODIES[key])
                old = media.get("schema", {})
                nullable = any(item.get("type") == "null" for item in old.get("anyOf", []))
                media["schema"] = {"anyOf": [spec, {"type": "null"}]} if nullable else spec
                if "required" not in body and (
                    spec.get("required") or (spec.get("oneOf") and all(item.get("required") for item in spec["oneOf"]))
                ):
                    body["required"] = True
                body.setdefault("description", "展开 Schema 查看各字段的用途；标有 * 的字段必填。")
            elif path.endswith(("/daily-report/summary", "/daily-report/brief-summary")) and method == "post":
                body = op["requestBody"]
                note = (
                    "日报中所选回放的 run_id 数组。"
                    if path.endswith("/summary")
                    else "日报中的变更事件键数组，格式为候选 ID:事件序号。"
                )
                body["description"] = note
                body["content"]["application/json"]["schema"]["items"]["description"] = note.replace("数组", "")


def install_parameter_docs(app):
    generate = app.openapi
    annotated = None

    @wraps(generate)
    def openapi():
        nonlocal annotated
        schema = generate()
        if annotated is not schema:  # FastAPI caches by route version.
            _annotate(schema)
            annotated = schema
        return schema

    app.openapi = openapi
