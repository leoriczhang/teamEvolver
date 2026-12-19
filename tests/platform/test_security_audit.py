import asyncio
import json

from teamEvolver.security.sensitive_audit import SecurityAuditor, redact_text


class FakeLLM:
    model = "fake-security-auditor"

    def __init__(self, *, fail=False):
        self.fail = fail
        self.calls = 0

    async def chat(self, messages, **kwargs):
        self.calls += 1
        if self.fail:
            raise RuntimeError("model unavailable")
        payload = json.loads(messages[1]["content"])
        findings = []
        for chunk in payload["chunks"]:
            text = chunk["text"]
            if "BLUE-MOON-7741" in text:
                findings.append({"id": chunk["id"], "text": "BLUE-MOON-7741"})
            if "fake-finding-without-source" in text:  # never present; model hallucination
                findings.append({"id": chunk["id"], "text": "not-in-source"})
        return json.dumps({"findings": findings})


def test_rule_redaction_handles_keys_without_corrupting_normal_code():
    text = (
        "if (e.key === 'ArrowLeft') return;\n"
        "background_token: 0.5; padding_token = 12; const x = { key: 'ArrowLeft' };\n"
        "我的key是9f8e7d6c5b4a\n"
        "TEST_API_KEY=abcd5678 ARK_API_KEY=\"ark-value-987654321\"\n"
        "Authorization: Bearer abcdef1234567890\n"
        "OPENAI_API_KEY='sk-abcdefghijklmnop'\n"
        "postgres://user:pass@db.example/app?api_key=querysecret\n"
    )
    redacted, counts = redact_text(text)
    for secret in (
        "9f8e7d6c5b4a", "abcd5678", "ark-value-987654321", "abcdef1234567890",
        "sk-abcdefghijklmnop", "user:pass", "querysecret",
    ):
        assert secret not in redacted
    assert "[redacted]" in redacted
    assert "if (e.key === 'ArrowLeft') return;" in redacted
    assert "background_token: 0.5" in redacted
    assert "padding_token = 12" in redacted
    assert "const x = { key: 'ArrowLeft' }" in redacted
    assert sum(counts.values()) >= 7


def test_llm_audit_redacts_unknown_literal_and_ignores_hallucinations():
    auditor = SecurityAuditor(llm_client=FakeLLM())
    session = {
        "session_id": "s-1",
        "turns": [{
            "prompt_text": "暗码是 BLUE-MOON-7741，别发给别人；另外 API_KEY=rule-known123",
            "response_text": "收到，我不会外传。",
        }],
    }
    redacted, report = asyncio.run(auditor.audit_session(session))
    prompt = redacted["turns"][0]["prompt_text"]
    assert "BLUE-MOON-7741" not in prompt
    assert "rule-known123" not in prompt
    assert prompt.count("[redacted]") >= 2
    assert "fake-finding-without-source" not in json.dumps(redacted)
    assert report.status == "completed"
    assert report.rule_findings >= 1 and report.llm_findings == 1
    assert "BLUE-MOON-7741" not in json.dumps(report.as_dict())


def test_llm_failure_keeps_rule_redaction_and_records_partial_failure():
    auditor = SecurityAuditor(llm_client=FakeLLM(fail=True))
    redacted, report = asyncio.run(auditor.audit_value({
        "prompt_text": "TE_KEY=tevt_secret1234567890 and visited BLUE-MOON-7741",
    }))
    assert "tevt_secret1234567890" not in redacted["prompt_text"]
    assert "BLUE-MOON-7741" in redacted["prompt_text"]  # rules cannot catch this one
    assert report.status == "llm_failed_rules_only"
    assert report.llm_errors >= 1 and report.rule_findings >= 1


def test_rules_only_mode_reports_no_llm_calls():
    redacted, report = asyncio.run(SecurityAuditor().audit_value({
        "prompt_text": "password=hunter2",
    }))
    assert redacted["prompt_text"] == "password=[redacted]"
    assert report.status == "rules_only" and report.llm_findings == 0


def test_redaction_is_idempotent_and_llm_deduplicates_repeated_text():
    text = "OPENAI_API_KEY='sk-abcdefghijklmnop' and 我的key是9f8e7d6c5b4a"
    once, first = redact_text(text)
    twice, second = redact_text(once)
    assert twice == once and sum(first.values()) >= 2 and sum(second.values()) == 0

    llm = FakeLLM()
    auditor = SecurityAuditor(llm_client=llm)
    redacted, report = asyncio.run(auditor.audit_value({
        "messages": [
            {"content": "暗码是 BLUE-MOON-7741"},
            {"content": "暗码是 BLUE-MOON-7741"},
        ],
    }))
    assert "BLUE-MOON-7741" not in json.dumps(redacted)
    assert redacted["messages"][0]["content"] == redacted["messages"][1]["content"]
    assert report.llm_findings == 1
    assert llm.calls == 1  # one unique leaf, not two copies


def test_rules_keep_code_config_and_prose_unchanged():
    text = (
        "export NPM_CONFIG_REGISTRY=https://registry.npmmirror.com\n"
        "tts_key = os.environ.get(\"TTS_API_KEY\", \"\")\n"
        "headers = {\"Authorization\": \"Bearer \" + key}\n"
        "请求令牌：`GET user:42`\n"
        "result_key = \"native_speech_result\"; sort_key = \"name\"\n"
        "api_key = os.environ.get(\"OV_API_KEY\")\n"
        "api_key = None\n"
        "api_key: str\n"
        "if not api_key:\n        raise ValueError(\"missing key\")\n"
        "TTS_API_KEY=<set> ARK_API_KEY=<unset>\n"
        "base64-ish: ihAHcx+AKIAAAMBNAgVCSOIxkdWzAjuCbdzzVWYye3Sm8p9+tail\n"
        "Mapterhorn Terrain by Mapterhorn, free, no API key: free elevation tiles in Terrarium format\n"
    )
    redacted, counts = redact_text(text)
    assert redacted == text
    assert sum(counts.values()) == 0
    from teamEvolver.security.sensitive_audit import rule_redact_value

    fixed, field_counts = rule_redact_value({"content_b64": "prefix+AKIAAAMBNAgVCSOIxkdWzAjuCbdzz+tail"})
    assert fixed["content_b64"] == "prefix+AKIAAAMBNAgVCSOIxkdWzAjuCbdzz+tail"
    assert sum(field_counts.values()) == 0


def test_rule_redaction_catches_unknown_chinese_passphrase_and_json_escaped_secret():
    redacted, counts = redact_text(
        "我的访问口令是 BLUE-MOON-7741；"
        'payload = {"api_key": "real-secret-9876"}'
    )
    assert "BLUE-MOON-7741" not in redacted
    assert "real-secret-9876" not in redacted
    assert counts["chinese_secret"] == 1
    assert counts["secret_assignment"] == 1
