"""Preview a range; optionally persist the explicitly confirmed scope without triggering evolution."""

import argparse
import json
from datetime import datetime, timedelta
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from connect_managed_agent import Console


def preview(console, connection, skill, since, recent_versions):
    if since.utcoffset() is None or recent_versions < 1:
        raise ValueError("需要带时区的起点和正整数版本数")
    history = console.request("GET", f"/api/skills/{quote(skill, safe='')}/versions?"
                              + urlencode({"connection_id": connection}))
    versions = sorted(set(map(int, history["versions"])), reverse=True)[:recent_versions]
    if not versions or not history.get("skill_id"):
        raise ValueError("未找到可核对的 Skill 版本")
    floor = min(versions)
    offset, seen, eligible = 0, set(), []
    while True:
        page = console.request("GET", "/api/sessions/page?" + urlencode({
            "decision": "valuable", "start": since.isoformat(), "limit": 100, "offset": offset,
        }))
        for row in page["sessions"]:
            if (row.get("meta") or {}).get("ma_connection_id") != connection or row["session_id"] in seen:
                continue
            seen.add(row["session_id"])
            if any(ref.get("skill_id") == history["skill_id"] and str(ref.get("version")).isascii()
                   and str(ref.get("version")).isdigit() and int(ref["version"]) >= floor
                   for ref in row.get("used_skill_versions") or []):
                eligible.append(row["session_id"])
        if not page["has_more"]:
            break
        if not page["sessions"]:
            raise ValueError("会话分页未推进")
        offset += len(page["sessions"])
    return {"connection": connection, "skill": skill, "skill_id": history["skill_id"],
            "versions": versions, "since": since.isoformat(),
            "valuable_in_period": len(seen), "matching": len(eligible), "matching_session_ids": eligible}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("tenant", "connection", "skill"):
        parser.add_argument("--" + arg, required=True)
    parser.add_argument("--url", default="http://127.0.0.1:52010")
    parser.add_argument("--recent-versions", type=int, default=5)
    parser.add_argument("--since", help="业务时间起点（ISO 8601，含时区）；默认北京时间七天前零点")
    parser.add_argument("--confirm", nargs=2, metavar=("SKILL_ID", "MIN_VERSION"),
                        help="保存已预览并确认的原生 Skill ID、版本下限；须显式传回同一 --since")
    args = parser.parse_args()
    if args.confirm and not args.since:
        parser.error("--confirm requires the confirmed --since timestamp")
    since = (datetime.fromisoformat(args.since) if args.since else
             (datetime.now(ZoneInfo("Asia/Shanghai")) - timedelta(days=7)).replace(
                 hour=0, minute=0, second=0, microsecond=0))
    console = Console(args.url)
    try:
        console.login()
        console.tenant = args.tenant
        result = preview(console, args.connection, args.skill, since, args.recent_versions)
        if args.confirm:
            if args.confirm != [result["skill_id"], str(min(result["versions"]))]:
                parser.error("版本范围或 Skill 身份已变化，请重新预览并确认")
            url = "/api/skill-evolution/settings"
            settings = console.request("GET", url)
            existing = settings["evolve"]["ma_evidence_ranges"]
            rule = {"connection_id": args.connection, "skill_id": result["skill_id"], "skill_name": args.skill,
                    "min_version": min(result["versions"]), "since": since.isoformat()}
            key = args.connection, result["skill_id"]
            rules = [r for r in existing if (r["connection_id"], r["skill_id"]) != key] + [rule]
            saved = console.request("PUT", url, json={"revision": settings["revision"],
                                                     "evolve": {"ma_evidence_ranges": rules}})
            result["saved_revision"] = saved["revision"]
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        console.client.close()
