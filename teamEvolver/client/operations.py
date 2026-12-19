"""Named management workflows; no arbitrary HTTP or inherited admin credential."""

from dataclasses import dataclass
from urllib.parse import quote

from .local import ClientError, read_json


@dataclass(frozen=True)
class Action:
    verb: str
    path: str
    mutation: bool = False


def get(path):
    return Action("GET", path)


def post(path):
    return Action("POST", path, True)


def put(path):
    return Action("PUT", path, True)


def patch(path):
    return Action("PATCH", path, True)


def delete(path):
    return Action("DELETE", path, True)


ACTIONS = {
    "sessions": {"list": get("/api/sessions/page"), "show": get("/api/sessions/{id}/content"),
                 "stages": get("/api/sessions/{id}/stages")},
    "evolution": {"preview": get("/api/skill-evolution/preview"), "run": post("/api/skill-evolution/trigger"),
                  "result": get("/api/skill-evolution/jobs/{id}/result"),
                  "experience": post("/api/skill-evolution/experience"),
                  "experience-drafts": get("/api/skill-evolution/experience/drafts"),
                  "daily-report": get("/api/skill-evolution/daily-report"),
                  "settings": get("/api/skill-evolution/settings"),
                  "configure": put("/api/skill-evolution/settings"),
                  "prompts": get("/api/skill-evolution/prompts"),
                  "prompt": get("/api/skill-evolution/prompts/{id}"),
                  "update-prompt": put("/api/skill-evolution/prompts/{id}")},
    "candidate": {"list": get("/api/skill-candidates"), "show": get("/api/skill-candidates/{id}/detail"),
                  "evaluate": post("/api/skill-candidates/{id}/evaluate"),
                  "preview-changes": Action("POST", "/api/skill-candidates/{id}/changes/preview"),
                  "apply-changes": put("/api/skill-candidates/{id}/changes"),
                  "release-preview": get("/api/skill-candidates/release-batch"),
                  "release-evaluate": post("/api/skill-candidates/release-batch"),
                  "publish": post("/api/skill-candidates/{id}/validate"),
                  "reject": post("/api/skill-candidates/{id}/reject")},
    "skill": {"list": get("/api/skills"), "show": get("/api/skills/{id}"),
              "versions": get("/api/skills/{id}/versions"), "import": post("/api/skills/import"),
              "export": post("/api/skills/export"), "rollback": post("/api/skills/{id}/rollback"),
              "transfer-result": get("/api/skills/transfer/jobs/{id}/result")},
    "dataset": {"list": get("/api/datasets"), "show": get("/api/datasets/{id}"),
                "create": post("/api/datasets"), "edit": patch("/api/datasets/{id}"),
                "add-cases": post("/api/datasets/{id}/cases"), "export": get("/api/datasets/{id}/export"),
                "run": post("/api/datasets/{id}/runs")},
    "replay": {"list": get("/api/replays/skill"), "skill-result": get("/api/replays/skill/{id}"),
               "memory-result": get("/api/replays/memory/{id}"), "try-skill": post("/api/replay-lab/runs"),
               "try-result": get("/api/replay-lab/runs/{id}"), "adapter": get("/api/replay-adapter"),
               "bind-adapter": put("/api/replay-adapter"), "settings": get("/api/replay/settings"),
               "configure": put("/api/replay/settings")},
    "memory": {"changes": get("/api/memory/changes"), "runs": get("/api/aggregation/runs"),
               "aggregate": post("/api/aggregation/run"), "dreamcycle": post("/api/memory/maintenance/run"),
               "preview-dreamcycle": get("/api/memory/maintenance/dry-run"),
               "replay": post("/api/memory/changes/{id}/true-replay")},
    "mining": {"skills": get("/api/mining/jobs"), "skill-run": post("/api/mining/jobs"),
               "skill-result": get("/api/mining/jobs/{id}"), "knowledge": get("/api/knowledge-mining/tasks"),
               "knowledge-run": post("/api/knowledge-mining/tasks"),
               "knowledge-result": get("/api/knowledge-mining/tasks/{id}")},
    "jobs": {"active": get("/api/jobs/active"), "history": get("/api/jobs/history"),
             "show": get("/api/jobs/{id}"), "activity": get("/api/jobs/{id}/activity"),
             "cancel": post("/api/jobs/{id}/cancel"), "retry": post("/api/jobs/{id}/retry"),
             "logs": get("/api/operations/task-logs")},
    "workbench": {"statistics": get("/api/workbench/statistics"),
                  "details": get("/api/workbench/statistics/details")},
    "ma": {"list": get("/api/ma/connections"), "show": get("/api/ma/connections/{id}"),
           "add": post("/api/ma/connections"), "update": put("/api/ma/connections/{id}"),
           "resources": get("/api/ma/connections/{id}/resources"),
           "discover": post("/api/ma/connections/{id}/discover"),
           "collect": post("/api/ma/connections/{id}/collect"), "releases": get("/api/ma/connections/{id}/releases"),
           "prompt-workspace": get("/api/ma/connections/{id}/prompt-evolution/workspace"),
           "prompt-suggest": post("/api/ma/connections/{id}/prompt-evolution"),
           "prompt-publish": post("/api/ma/connections/{id}/prompt-evolution/publish")},
    "setup": {"tenants": get("/api/tenants"), "model": get("/api/model-settings"),
              "test-model": post("/api/model-settings/test"), "configure-model": put("/api/model-settings"),
              "members": get("/api/tenants/{id}/members"),
              "datasource": get("/api/datasource"), "bind-datasource": put("/api/datasource"),
              "datasource-schedule": get("/api/datasource/schedule"),
              "configure-datasource-schedule": put("/api/datasource/schedule"),
              "pull-datasource": post("/api/datasource/pull"),
              "credentials": get("/api/client-credentials"),
              "revoke-credential": delete("/api/client-credentials/{id}")},
}


def validate(a):
    action = ACTIONS[a.domain][a.action]
    target = a.id
    invalid_id = target and (target in {".", ".."} or "/" in target or "\\" in target)
    if bool(target) != ("{id}" in action.path) or invalid_id:
        raise ClientError("Provide --id exactly when the command requires a target")
    path = action.path.format(id=quote(target or "", safe=""))
    query = {}
    for param in a.query or []:
        key, has_value, value = param.partition("=")
        if not has_value or not key:
            raise ClientError("Query arguments must use KEY=VALUE")
        query.setdefault(key, []).append(value)
    body = read_json(a.body) if a.body else ({} if action.verb in {"POST", "PUT", "PATCH"} else None)
    if body is not None and (action.verb not in {"POST", "PUT", "PATCH"} or not isinstance(body, dict)):
        raise ClientError("This command requires no body or a JSON object, as documented")
    if (a.domain, a.action) == ("candidate", "publish"):
        if type(body.get("candidate_revision")) is not int or body["candidate_revision"] < 1:
            raise ClientError("Publication requires the reviewed candidate_revision")
        if body.get("mode") not in {"auto", "confirm"}:
            raise ClientError("Choose validation-based mode 'auto' or manual mode 'confirm'")
        if body["mode"] == "confirm" and not str(body.get("confirmation_reason") or "").strip():
            raise ClientError("Manual publication requires a confirmation_reason")
    return action, path, query, body
