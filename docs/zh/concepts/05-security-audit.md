# Session 安全审核与脱敏

TE 在 Session 入库阶段默认启用「规则 + LLM」双层安全审核：明文密钥、令牌、密码等凭证会在归一化、分析、归档之前被替换为 `[redacted]`。这是平台级安全特性，不需要按连接单独开启。

## 执行链路

1. 原始 Session payload 写入对象存储后，Worker 在 `session.normalize` 阶段先调用 `teamEvolver/security/sensitive_audit.py:SecurityAuditor`。
2. 规则层先处理常见明文格式，包括私钥、Bearer/Basic、常见 token 前缀、JWT、`*_API_KEY`、`api_key`、`password`、中文密钥/密码、URL query 参数与 URL 账号密码等；普通代码里的 `e.key`、`padding_token` 等不会被误判。
3. LLM 层使用租户已配置的分析模型审查规则脱敏后的文本，用于发现规则无法枚举的自定义口令或未知格式凭证。模型只返回命中的精确子串，代码确认子串确实出现在原文中才替换，模型无法改写正文。
4. 被修改的原始 payload 通过 `session_ingestion/payloads.py:SessionPayloads.replace_payload_session` 覆写，后续 split、analyze、trace_analyze、archive 都基于已脱敏内容。
5. Session 的 `meta.security_audit` 记录审核报告：`status`（`rules_only`、`completed`、`partial`、`llm_failed_rules_only`）、`rule_findings`、`llm_findings`、`llm_batches`、`llm_errors`、`categories`、`model`、`audited_at`。报告只记录数量和分类，不包含原始秘密。

## 边界与降级

- 客户端 `teamEvolver/client/transcripts.py` 在本地采集时先做同源规则脱敏；服务端安全审核是最终防线，处理客户端规则遗漏和未走客户端的接入来源。
- `*_b64` / `*_base64` 附件字段按编码数据保留，不参与文本规则和 LLM 审核，避免破坏二进制附件；二进制附件中的原始秘密应在来源侧删除。
- 模型未配置、超时或输出无法解析时，规则脱敏继续生效，Session 不会丢失，报告会标记为 `llm_failed_rules_only` 或 `partial`。
- 规则和 LLM 都可能存在误判或漏判；不要把已脱敏的 Session 当作对外分享凭证或源码的授权依据。
