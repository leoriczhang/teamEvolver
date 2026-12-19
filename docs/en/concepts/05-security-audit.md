# Session security audit and redaction

TE enables a two-layer "rules + LLM" security audit by default during Session ingestion: plaintext keys, tokens, passwords, and other credentials are replaced with `[redacted]` before normalization, analysis, and archiving. This is a platform security feature and does not need to be enabled per connection.

## Execution path

1. After the raw Session payload is written to object storage, the Worker calls `teamEvolver/security/sensitive_audit.py:SecurityAuditor` at the start of the `session.normalize` stage.
2. The rule layer first handles common plaintext formats, including private keys, Bearer/Basic credentials, common token prefixes, JWTs, `*_API_KEY`, `api_key`, `password`, Chinese key/password phrases, URL query parameters, and URL credentials. Ordinary code such as `e.key` and `padding_token` is not misclassified.
3. The LLM layer reviews rule-redacted text with the tenant's configured analysis model to catch custom passphrases and credentials in formats rules cannot enumerate. The model returns only exact matched substrings; code verifies each substring exists in the source before replacing it, so the model cannot rewrite the body.
4. The modified raw payload is overwritten through `session_ingestion/payloads.py:SessionPayloads.replace_payload_session`, so split, analyze, trace_analyze, and archive all use the redacted content.
5. The Session's `meta.security_audit` records the audit report: `status` (`rules_only`, `completed`, `partial`, `llm_failed_rules_only`), `rule_findings`, `llm_findings`, `llm_batches`, `llm_errors`, `categories`, `model`, and `audited_at`. Reports contain only counts and categories, never original secret values.

## Boundaries and fallback

- The client `teamEvolver/client/transcripts.py` applies the same rule family during local capture; server-side security audit is the final guard for missed client rules and ingestion sources that bypass the client.
- Base64 attachment fields (`*_b64` / `*_base64`) are kept as encoded data and excluded from text rules and the LLM pass so binary attachments are not corrupted; secrets inside binary attachments should be removed at the source.
- If the model is not configured, times out, or returns unparseable output, rule redaction remains active, the Session is not dropped, and the report is marked `llm_failed_rules_only` or `partial`.
- Both rules and LLMs can produce false positives or false negatives; do not treat a redacted Session as authorization to share credentials or source code externally.
