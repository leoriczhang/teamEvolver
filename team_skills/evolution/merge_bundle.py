"""Materialize an explicit project merge, with byte-level provenance for every input."""
import ast
import hashlib
import json
import posixpath
import re
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from team_skills.candidates.repository import CandidateStateError
from team_skills.evolution.kernel.helpers import parse_skill_content
from team_skills.library.bundle import is_ignored_bundle_rel_path, normalize_bundle_rel_path
from team_skills.library.render import build_skill_md


def describe(path, data):
    result = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    try:
        text = data.decode()
        if "\0" not in text:
            result["text"] = text
    except UnicodeDecodeError:
        pass
    return result


def inventory(selected, bundles):
    blobs, files = {}, {}
    for name in selected:
        if name not in bundles:
            continue
        for path, data in sorted(bundles[name][1].items()):
            if path == "SKILL.md":
                continue
            key = f"{name}/{path}"
            blobs[key] = data
            files[key] = {"id": key, "path": path, **describe(path, data)}
    return blobs, files


def check_output(bundle, *, baseline=None):
    for path, data in bundle.items():
        if baseline is not None and baseline.get(path) == data:
            continue
        try:
            if path.endswith(".py"):
                ast.parse(data, filename=path)
            elif path.endswith(".json"):
                json.loads(data)
            elif path.endswith(".md"):
                for href in re.findall(r"\]\(([^)\n]+)\)", data.decode()):
                    href = href.strip().split(' "', 1)[0].strip("<>")
                    parsed = urlsplit(href)
                    if not parsed.path or parsed.scheme or parsed.netloc or href.startswith("/"):
                        continue
                    link = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(parsed.path)))
                    if link not in bundle and not any(p.startswith(link.rstrip("/") + "/") for p in bundle):
                        if baseline is not None and link not in baseline and (
                            f"]({href})" in baseline.get(path, b"").decode(errors="replace")
                        ):
                            continue
                        raise CandidateStateError(f"{path} 引用了包中不存在的文件：{link}")
        except (SyntaxError, UnicodeError, ValueError) as exc:
            raise CandidateStateError(f"{path} 静态检查失败：{exc}") from exc


def compose_project(target, selected, bundles, written):
    blobs, files = inventory(selected, bundles)
    rows, seen, audit = written.get("file_plan", []), set(), []
    if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
        raise CandidateStateError("file_plan 必须是文件处理清单")
    original = next(bundles[n][1] for n in selected if n in bundles)
    skill = parse_skill_content(target, original["SKILL.md"].decode())
    if not all(isinstance(written.get(k), str) and written[k].strip() for k in ("description", "content")):
        raise CandidateStateError("归并结果缺少触发说明或正文")
    extras = written.get("extra_frontmatter", {})
    if not isinstance(extras, dict) or any(k in extras for k in ("name", "description", "category")):
        raise CandidateStateError("额外 frontmatter 无效")
    if "extra_frontmatter" not in written and any(parse_skill_content(n, bundles[n][1]["SKILL.md"].decode()).get(
            "extra_frontmatter") for n in selected if n in bundles):
        raise CandidateStateError("输入含工具或扩展声明，必须显式整合 extra_frontmatter")
    out = {"SKILL.md": build_skill_md({**skill, "name": target, "extra_frontmatter": extras,
                                       "description": written["description"],
                                       "content": written["content"]}).encode()}
    for row in rows:
        ids, action, reason = row.get("inputs"), row.get("action"), row.get("reason")
        if (not isinstance(ids, list) or not all(isinstance(i, str) and i in blobs for i in ids)
                or len(set(ids)) != len(ids) or seen.intersection(ids) or not isinstance(reason, str)
                or not reason.strip() or action not in ("keep", "drop", "write") or (not ids and action != "write")):
            raise CandidateStateError(f"文件处理记录无效或重复：{ids}")
        seen.update(ids)
        record = {"inputs": [{"id": i, "sha256": files[i]["sha256"]} for i in ids],
                  "action": action, "reason": reason}
        audit.append(record)
        if action == "drop":
            continue
        path = row.get("path")
        if (not isinstance(path, str) or not path or path != normalize_bundle_rel_path(path)
                or path in out or is_ignored_bundle_rel_path(path)):
            raise CandidateStateError(f"输出路径重复或无效：{path}")
        if action == "keep":
            data = blobs[ids[0]]
            if any(blobs[i] != data for i in ids):
                raise CandidateStateError(f"{path} 存在不同输入内容，需改写或分配不同路径")
        elif any("text" not in files[i] for i in ids):
            raise CandidateStateError(f"{path} 不可用生成文本替换二进制资源")
        elif isinstance(row.get("content"), str):
            data = row["content"].encode()
        else:
            base, edits = row.get("base"), row.get("edits")
            if base not in ids or not isinstance(edits, list) or not edits:
                raise CandidateStateError(f"{path} 写入缺少完整正文或精确替换")
            text = files[base]["text"]
            for edit in edits:
                if (not isinstance(edit, dict) or not isinstance(old := edit.get("old"), str) or not old
                        or text.count(old) != 1 or not isinstance(edit.get("new"), str)):
                    raise CandidateStateError(f"{path} 替换未唯一匹配原文；请直接输出该文件完整 content")
                text = text.replace(old, edit["new"], 1)
            data = text.encode()
        out[path] = data
        record.update(path=path, sha256=hashlib.sha256(data).hexdigest())
    if missing := sorted(set(blobs) - seen):
        raise CandidateStateError(f"未处理输入文件：{', '.join(missing)}")
    if any(str(parent) in out for p in out for parent in PurePosixPath(p).parents):
        raise CandidateStateError("文件路径与目录重叠")
    check_output(out)
    return out, audit
