"""Rule + LLM redaction for stored and incoming Session text.

The deterministic pass removes known credential formats before any model call.
The LLM pass then identifies literal secrets that rules cannot enumerate and
returns exact substrings; code verifies and replaces them in place. Secret values
are never logged, returned in reports, or sent to the model when already caught
by rules.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from teamEvolver.prompts.security.audit import SECURITY_AUDIT_SYSTEM_PROMPT

logger = logging.getLogger(__name__)

REDACTED = "[redacted]"
_LLM_CHUNK_CHARS = 6000
_LLM_BATCH_CHARS = 12000
_LLM_CONCURRENCY = 4

_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|\Z)"
)
_SECRET_VALUE = r'''(?:"[^"\s\n]*"|'[^'\s\n]*'|`[^`\s\n]*`|[^\s,;，；&}()\[\]{}"'`\\<>]+)'''
_SECRET_NAME = (
    r"(?<![A-Za-z0-9])"
    r"(?:api[_-]?key|access[_-]?key|secret[_-]?key|private[_-]?key|tenant[_-]?key|te[_-]?key|"
    r"client[_-]?secret|api[_-]?secret|api[_-]?token|access[_-]?token|refresh[_-]?token|auth[_-]?token|"
    r"bearer[_-]?token|session[_-]?token|id[_-]?token|client[_-]?token|oauth[_-]?token|personal[_-]?token|"
    r"password|passwd|credential|authorization)"
    r"(?![A-Za-z0-9_])"
)
_BARE_SECRET_NAME = r"(?<![A-Za-z0-9_.])(?:token|secret)(?![A-Za-z0-9_])"
_KEY_NAME = (
    r"(?<![A-Za-z0-9])(?:(?:my|your|the|tenant|api|access|secret|app|auth|signing|master|encryption|租户|我的)\s*key|"
    r"(?:te|tenant|my|app|auth|signing|master|encryption|租户)[_-]key)(?![A-Za-z0-9_])"
)

_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("private_key", _PRIVATE_KEY, "whole"),
    ("bearer_token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_./+=-]+"), "whole"),
    ("basic_auth", re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{10,}\b"), "whole"),
    (
        "known_secret_prefix",
        re.compile(
            r"(?<![A-Za-z0-9_/\\+=-])(?:(?:tevc_|tevt_)[A-Za-z0-9_-]{8,}|"
            r"(?:sk-(?:ant-)?|gh[pousr]_|github_pat_|xox[baprs]-|AKIA|ASIA|AIza|glpat-|hf_|pypi-|dop_v1_|shpat_)"
            r"[A-Za-z0-9-]{8,}|npm_[A-Za-z0-9]{20,})(?![A-Za-z0-9_/\\+=-]|\.[A-Za-z0-9])"
        ),
        "whole",
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "whole",
    ),
    (
        "secret_assignment",
        re.compile(
            r'''(?i)(["']?''' + _SECRET_NAME
            + r'''["']?[ \t]*(?:[:=：]|是|为)(?![=>])[ \t]*)('''
            + _SECRET_VALUE + r''')'''
        ),
        "validated",
    ),
    (
        "key_assignment",
        re.compile(
            r'''(?i)(["']?''' + _KEY_NAME
            + r'''["']?[ \t]*(?:[:=：]|是|为)(?![=>])[ \t]*)('''
            + _SECRET_VALUE + r''')'''
        ),
        "validated",
    ),
    (
        "bare_secret_assignment",
        re.compile(
            r'''(?i)(["']?''' + _BARE_SECRET_NAME + r'''["']?[ \t]*(?:是|为)[ \t]*)(''' + _SECRET_VALUE + r''')'''
        ),
        "validated",
    ),
    (
        "chinese_secret",
        re.compile(
            r'''(?i)((?:API[ \t]*)?(?:密钥|秘钥|令牌|密码|口令|凭证|授权码)["']?'''
            + r'''[ \t]*(?:[:=：]|是|为)(?![=>])[ \t]*)('''
            + _SECRET_VALUE + r''')'''
        ),
        "validated",
    ),
    (
        "url_query_secret",
        re.compile(
            r'''(?i)([?&](?:token|secret|api_key|apikey|api-key|access_token|refresh_token|key|password|signature|sig)=)([^&\s#"']+)'''
        ),
        "validated_url",
    ),
    ("url_credentials", re.compile(r"(?<=://)[^/\s]+:[^/\s]+@"), "url"),
)

_SKIP_FIELDS = {
    "schema_version",
    "protocol_version",
    "session_id",
    "timestamp",
    "business_time",
    "ingested_at",
    "created_at",
    "updated_at",
    "turn_num",
    "tool_call_id",
    "client_source_id",
    "source_session_id",
    "formal_session_id",
    "agent_id",
    "skill_id",
    "version",
    "sha256",
    "content_hash",
    "payload_hash",
    "object_ref",
    "trace_id",
}


_PLACEHOLDER_VALUES = {
    "example", "demo", "test", "placeholder", "redacted", "none", "null", "true", "false",
    "undefined", "bearer", "basic", "token", "secret", "password", "api_key", "apikey",
    "raise", "return", "pass", "break", "continue", "import", "from", "class", "def",
    "async", "await", "yield", "lambda", "self", "this", "str", "int", "float", "bool",
    "bytes", "dict", "list", "set", "tuple", "any", "object", "optional", "string", "number",
    "unknown", "unset", "empty",
}


def _sensitive_value(raw: str, *, allow_word: bool = False) -> bool:
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'`":
        value = value[1:-1]
    if not value or value == REDACTED or value.startswith("[omitted"):
        return False
    if value.startswith("<") and value.endswith(">"):
        return False
    if value.lower() in _PLACEHOLDER_VALUES:
        return False
    if len(value) < 3 or any(ch.isspace() for ch in value):
        return False
    if any(ch in value for ch in "()[]{},\"'`\\<>"):
        return False
    if not allow_word and value.isalpha():
        return False
    if value.startswith("$") or value.startswith("os.") or value.startswith("env."):
        return False
    if "::" in value:
        return False
    return True


def _replace(pattern: re.Pattern[str], mode: str, value: str) -> tuple[str, int]:
    pieces: list[str] = []
    last = 0
    replaced = 0
    for match in pattern.finditer(value):
        if mode == "keep_group":
            replacement = (match.group(1) if pattern.groups else "") + REDACTED
        elif mode in {"validated", "validated_url"}:
            allow_word = mode == "validated_url"
            if match.lastindex and match.lastindex >= 2 and not _sensitive_value(
                match.group(2), allow_word=allow_word
            ):
                continue
            replacement = (match.group(1) if pattern.groups else "") + REDACTED
        elif mode == "url":
            replacement = REDACTED + "@"
        else:
            replacement = REDACTED
        if replacement == match.group(0):
            continue
        pieces.append(value[last:match.start()])
        pieces.append(replacement)
        last = match.end()
        replaced += 1
    if not replaced:
        return value, 0
    pieces.append(value[last:])
    return "".join(pieces), replaced


_RULE_NEEDLES: dict[str, tuple[str, ...]] = {
    "private_key": ("-----begin",),
    "bearer_token": ("bearer",),
    "basic_auth": ("basic",),
    "known_secret_prefix": (
        "tevc_", "tevt_", "sk-", "ghp_", "gho_", "ghu_", "ghs_", "ghr_",
        "github_pat_", "xoxb-", "xoxa-", "xoxp-", "xoxr-", "xoxs-", "akia",
        "asia", "aiza", "glpat-", "hf_", "npm_", "pypi-", "dop_v1_", "shpat_",
    ),
    "jwt": ("eyj",),
    "secret_assignment": (
        "api_key", "api-key", "apikey", "access_key", "access-key", "accesskey",
        "secret_key", "secret-key", "secretkey", "private_key", "private-key",
        "privatekey", "tenant_key", "tenant-key", "tenantkey", "te_key", "te-key",
        "tekey", "client_secret", "client-secret", "clientsecret", "api_secret",
        "api-secret", "apisecret", "api_token", "api-token", "apitoken",
        "access_token", "access-token", "accesstoken", "refresh_token",
        "refresh-token", "refreshtoken", "auth_token", "auth-token", "authtoken",
        "bearer_token", "bearer-token", "bearertoken", "session_token",
        "session-token", "sessiontoken", "id_token", "id-token", "idtoken",
        "client_token", "client-token", "clienttoken", "oauth_token", "oauth-token",
        "oauthtoken", "personal_token", "personal-token", "personaltoken",
        "password", "passwd", "credential", "authorization",
    ),
    "key_assignment": (
        "my key", "your key", "the key", "tenant key", "api key", "access key",
        "secret key", "租户 key", "我的 key", "我的key", "租户key", "_key", "-key",
    ),
    "bare_secret_assignment": ("token", "secret"),
    "chinese_secret": ("密钥", "秘钥", "令牌", "密码", "口令", "凭证", "授权码"),
    "url_query_secret": (
        "?token=", "&token=", "?secret=", "&secret=", "?api_key=", "&api_key=",
        "?apikey=", "&apikey=", "?api-key=", "&api-key=", "?access_token=",
        "&access_token=", "?refresh_token=", "&refresh_token=", "?key=", "&key=",
        "?password=", "&password=", "?signature=", "&signature=", "?sig=", "&sig=",
    ),
    "url_credentials": ("://",),
}


def redact_text(value: str) -> tuple[str, Counter[str]]:
    """Apply deterministic secret rules and return redacted text + category counts."""
    counts: Counter[str] = Counter()
    if not isinstance(value, str) or not value:
        return value, counts
    lower = value.lower()
    for category, pattern, mode in _RULES:
        if not any(needle in lower for needle in _RULE_NEEDLES[category]):
            continue
        value, replaced = _replace(pattern, mode, value)
        if replaced:
            counts[category] += replaced
    return value, counts


def _is_encoded_field(key: Any) -> bool:
    lowered = str(key).lower()
    return lowered.endswith(("_b64", "_base64"))


def rule_redact_value(value: Any) -> tuple[Any, Counter[str]]:
    """Recursively redact string leaves with deterministic rules only.

    Unchanged containers are reused instead of deep-copying multi-megabyte
    Session documents; only branches that actually change are rebuilt.
    """
    counts: Counter[str] = Counter()
    cache: dict[str, tuple[str, Counter[str], bool]] = {}

    def walk(item: Any) -> Any:
        if isinstance(item, str):
            cached = cache.get(item)
            if cached is None:
                redacted, found = redact_text(item)
                cached = (redacted, found, redacted != item)
                cache[item] = cached
            redacted, found, changed = cached
            if found:
                counts.update(found)
            return redacted if changed else item
        if isinstance(item, list):
            updated_list = None
            for index, entry in enumerate(item):
                updated = walk(entry)
                if updated is not entry:
                    if updated_list is None:
                        updated_list = list(item)
                    updated_list[index] = updated
            return item if updated_list is None else updated_list
        if isinstance(item, dict):
            updated_dict = None
            for key, entry in item.items():
                if _is_encoded_field(key):
                    continue
                updated = walk(entry)
                if updated is not entry:
                    if updated_dict is None:
                        updated_dict = dict(item)
                    updated_dict[key] = updated
            return item if updated_dict is None else updated_dict
        return item

    redacted = walk(value)
    return redacted, counts


@dataclass
class AuditReport:
    version: int = 1
    status: str = "rules_only"
    rule_findings: int = 0
    llm_findings: int = 0
    llm_batches: int = 0
    llm_errors: int = 0
    categories: dict[str, int] = field(default_factory=dict)
    model: str = ""
    audited_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "status": self.status,
            "rule_findings": self.rule_findings,
            "llm_findings": self.llm_findings,
            "llm_batches": self.llm_batches,
            "llm_errors": self.llm_errors,
            "categories": dict(self.categories),
            "model": self.model,
            "audited_at": self.audited_at,
        }


class SecurityAuditError(RuntimeError):
    """Raised when an LLM audit response cannot be trusted."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _split_chunks(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + limit)
        if end < len(text):
            newline = text.rfind("\n", start + limit // 2, end)
            if newline > start:
                end = newline + 1
        chunks.append(text[start:end])
        start = end
    return chunks


def _parse_findings(raw: str) -> list[tuple[str, str]]:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    try:
        document = json.loads(text)
    except ValueError:
        left, right = text.find("{"), text.rfind("}")
        if left < 0 or right <= left:
            raise SecurityAuditError("security audit response is not JSON")
        try:
            document = json.loads(text[left:right + 1])
        except ValueError as exc:
            raise SecurityAuditError("security audit response is not valid JSON") from exc
    if not isinstance(document, dict) or not isinstance(document.get("findings"), list):
        raise SecurityAuditError("security audit response must contain a findings list")
    findings: list[tuple[str, str]] = []
    for item in document["findings"]:
        if not isinstance(item, dict):
            raise SecurityAuditError("security audit finding must be an object")
        ident, secret = item.get("id"), item.get("text")
        if isinstance(ident, str) and isinstance(secret, str) and secret:
            findings.append((ident, secret))
    return findings


class SecurityAuditor:
    """Combine deterministic rules with an optional background LLM audit."""

    def __init__(
        self,
        llm_client: Any = None,
        *,
        chunk_chars: int = _LLM_CHUNK_CHARS,
        batch_chars: int = _LLM_BATCH_CHARS,
        concurrency: int = _LLM_CONCURRENCY,
    ) -> None:
        self.llm_client = llm_client
        self.chunk_chars = max(500, int(chunk_chars))
        self.batch_chars = max(self.chunk_chars, int(batch_chars))
        self.concurrency = max(1, int(concurrency))

    def _collect_leaves(self, value: Any) -> list[tuple[tuple[Any, ...], str]]:
        leaves: list[tuple[tuple[Any, ...], str]] = []

        def walk(item: Any, path: tuple[Any, ...]) -> None:
            if isinstance(item, str):
                key = path[-1] if path else None
                if key in _SKIP_FIELDS or not item.strip():
                    return
                leaves.append((path, item))
            elif isinstance(item, list):
                for index, entry in enumerate(item):
                    walk(entry, (*path, index))
            elif isinstance(item, dict):
                for key, entry in item.items():
                    if _is_encoded_field(key):
                        continue
                    walk(entry, (*path, key))

        walk(value, ())
        return leaves

    @staticmethod
    def _set_path(root: Any, path: tuple[Any, ...], value: str) -> None:
        target = root
        for part in path[:-1]:
            target = target[part]
        if path:
            target[path[-1]] = value

    async def _ask(self, client: Any, chunks: list[dict[str, str]]) -> list[tuple[str, str]]:
        messages = [
            {"role": "system", "content": SECURITY_AUDIT_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps({"chunks": chunks}, ensure_ascii=False)},
        ]
        answer = await client.chat(messages, temperature=0)
        return _parse_findings(answer)

    async def _llm_redact_leaves(
        self, document: Any, leaves: list[tuple[tuple[Any, ...], str]], report: AuditReport,
    ) -> None:
        if self.llm_client is None or not leaves:
            return
        unique: list[str] = []
        seen: set[str] = set()
        for _, text in leaves:
            if text not in seen:
                seen.add(text)
                unique.append(text)
        chunks: list[tuple[int, int, dict[str, str]]] = []
        for text_index, text in enumerate(unique):
            for chunk_index, part in enumerate(_split_chunks(text, self.chunk_chars)):
                chunks.append((text_index, chunk_index, {
                    "id": f"{text_index}-{chunk_index}", "text": part,
                }))
        # Pack small chunks into batches; a single large chunk stays alone.
        batches: list[list[tuple[int, int, dict[str, str]]]] = []
        current: list[tuple[int, int, dict[str, str]]] = []
        size = 0
        for item in chunks:
            length = len(item[2]["text"])
            if current and size + length > self.batch_chars:
                batches.append(current)
                current, size = [], 0
            current.append(item)
            size += length
        if current:
            batches.append(current)

        replacements: dict[tuple[int, int], str] = {}
        semaphore = asyncio.Semaphore(self.concurrency)

        async def run(batch: list[tuple[int, int, dict[str, str]]]) -> None:
            payload = [item[2] for item in batch]
            ids = {item[2]["id"]: (item[0], item[1]) for item in batch}
            async with semaphore:
                try:
                    findings = await self._ask(self.llm_client, payload)
                except Exception as exc:  # noqa: BLE001 - model outages degrade to rules
                    report.llm_errors += 1
                    logger.warning("security audit LLM batch failed (%s)", type(exc).__name__)
                    return
            report.llm_batches += 1
            by_id = {item[2]["id"]: item[2]["text"] for item in batch}
            for ident, secret in findings:
                if ident not in by_id:
                    continue
                if secret == REDACTED or REDACTED in secret or self._looks_like_placeholder(secret):
                    continue
                source = by_id[ident]
                if secret not in source:
                    continue
                key = ids[ident]
                current_text = replacements.get(key, source)
                if secret in current_text:
                    replacements[key] = current_text.replace(secret, REDACTED)
                    report.llm_findings += 1
                    report.categories["llm_sensitive"] = report.categories.get("llm_sensitive", 0) + 1

        await asyncio.gather(*(run(batch) for batch in batches))

        if replacements:
            updated_by_text: dict[str, str] = {}
            for text_index, text in enumerate(unique):
                if not any(key[0] == text_index for key in replacements):
                    continue
                original_parts = _split_chunks(text, self.chunk_chars)
                updated = "".join(
                    replacements.get((text_index, chunk_index), part)
                    for chunk_index, part in enumerate(original_parts)
                )
                if updated != text:
                    updated_by_text[text] = updated
            if updated_by_text:
                for path, original in leaves:
                    updated = updated_by_text.get(original)
                    if updated is not None:
                        self._set_path(document, path, updated)

    @staticmethod
    def _looks_like_placeholder(secret: str) -> bool:
        token = secret.strip().strip("\"'`")
        if not token:
            return True
        lowered = token.lower()
        if lowered in {"example", "demo", "test", "placeholder", "redacted", "none", "null"}:
            return True
        if len(set(token)) <= 2:
            return True
        return False

    async def audit_value(self, value: Any) -> tuple[Any, AuditReport]:
        redacted, rule_counts = rule_redact_value(value)
        report = AuditReport(
            rule_findings=sum(rule_counts.values()),
            categories=dict(rule_counts),
            audited_at=_utc_now(),
            model=str(getattr(self.llm_client, "model", "") or ""),
        )
        if self.llm_client is None:
            report.status = "rules_only"
            return redacted, report
        if redacted is value:
            redacted = copy.deepcopy(redacted)
        leaves = self._collect_leaves(redacted)
        await self._llm_redact_leaves(redacted, leaves, report)
        if report.llm_errors and report.llm_batches:
            report.status = "partial"
        elif report.llm_errors:
            report.status = "llm_failed_rules_only"
        else:
            report.status = "completed"
        return redacted, report

    async def audit_session(self, session: Any) -> tuple[Any, AuditReport]:
        return await self.audit_value(session)


__all__ = [
    "AuditReport",
    "REDACTED",
    "SecurityAuditError",
    "SecurityAuditor",
    "redact_text",
    "rule_redact_value",
]
