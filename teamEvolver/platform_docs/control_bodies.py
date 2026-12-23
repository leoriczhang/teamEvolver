"""Requests for identity, platform configuration, workspace and Agent context."""

from .body_schema import ACCOUNT, MODEL, REV, SECRET, TEXT, URI, USER, array, field, flag, mapping, number, obj

PROFILE = dict(display_name="在控制台显示的名称。", email="账号联系邮箱。", password=SECRET)
AUTH = dict(username="登录账号；也可使用 id 字段。", id="username 的兼容写法。", password=SECRET)
IDENTITIES = mapping("键为 Agent 运行时类型，值为对应的外部用户名。", additionalProperties={"type": "string"})
SPACE = {**obj(viking_user="该空间对应的 OpenViking 用户名。"), "description": "用户空间的绑定信息。"}
ACCOUNT_SCOPE = dict(user_id=USER, scope="工作区配置中可见的空间。", uri=URI)
MODEL_SETTINGS = obj(
    **MODEL,
    revision=REV,
    tenant_id="读取响应中的租户标识；租户选择使用请求头。",
    scope="读取响应中的配置范围。",
    api_key_present=flag("读取响应中的凭证存在标记。"),
)
TRACE = dict(host="Langfuse 服务地址。", public_key="项目公开标识。", secret_key=SECRET)
CONTEXT = "由上下文 sessions/start 返回的 context_session_id。"
REF = "resolve 或 remember 返回的上下文引用，不能用 URI 代替。"
CAPACITY = {
    k: field(["integer", "null"], hint + "；正整数，null 表示清除限制。", minimum=1)
    for k, hint in {
        "collection_concurrency": "同时采集数",
        "ingestion_concurrency": "同时入库数",
        "analysis_concurrency": "同时分析会话数",
        "evolution_concurrency": "并行进化任务数",
        "experience_concurrency": "并行经验任务数",
        "replay_concurrency": "并行回放任务数",
        "background_concurrency": "其他后台任务并发数",
        "llm_max_concurrency": "模型请求并发数",
        "llm_queue_capacity": "模型请求队列容量",
        "llm_request_timeout_seconds": "模型调用超时秒数",
        "llm_rpm": "当前 Worker 中按模型、端点与凭据分别执行的每分钟请求预算",
        "llm_tpm": "当前 Worker 中按模型、端点与凭据分别执行的每分钟估算 Token 预算",
        "evolution_parallel_groups": "一次进化内并行分组数",
        "evolution_stage_timeout_seconds": "进化阶段超时秒数",
    }.items()
}

BODIES = {
    "POST /api/client-credentials": obj(
        "label token_hash", label="用于识别本机或工作环境的名称。",
        token_hash=field("string", "客户端生成的高熵 Token 对应的 SHA-256 十六进制摘要。", pattern="^[a-f0-9]{64}$"),
        days=field(
            ["integer", "null"], "有效期天数；省略默认 90 天，null 表示长期有效，直到撤销。", minimum=1, maximum=90
        ),
    ),
    "POST /api/auth/bootstrap": obj(**AUTH, display_name="首位管理员显示名称。", email="管理员邮箱。"),
    "POST /api/auth/login": {**obj("password", **AUTH), "anyOf": [{"required": ["username"]}, {"required": ["id"]}]},
    "POST /api/auth/register": {
        **obj("password", **AUTH, display_name="新账号显示名称。", email="新账号联系邮箱。"),
        "anyOf": [{"required": ["username"]}, {"required": ["id"]}],
    },
    "POST /api/users": obj(
        id=USER,
        user_id=USER,
        name="可作为账号标识的名称。",
        **PROFILE,
        role="此入口仅接受 user；权限通过成员或平台访问接口管理。",
        personal_space=SPACE,
        team_space=SPACE,
        agent_identities=IDENTITIES,
        agent_subjects=array("绑定到账号的 Agent 主体。", {}),
    ),
    "PUT /api/users/{user_id}/profile": obj(**PROFILE, personal_space=SPACE, agent_identities=IDENTITIES),
    "POST /api/users/{user_id}/skills": obj(
        "name",
        name="所保存的 Skill 名称。",
        space="默认 personal。",
        skill_md="完整 SKILL.md；省略时按描述、类别和正文组装。",
        description="Skill 用途。",
        category="Skill 分类。",
        body=TEXT,
    ),
    "POST /api/users/{user_id}/share": obj(
        direction="personal_to_team 或 team_to_personal。",
        skill_names=array("要复制的 Skill 名称。"),
        skills=array("skill_names 的别名。"),
    ),
    "POST /api/openviking-accounts/{account}/import-users": obj(
        user_ids=array("要导入的账户用户 ID。"), users=array("user_ids 的别名。")
    ),
    "POST /api/users/{user_id}/publish-requests": {
        **obj(
            skill_names=array("申请发布的个人 Skill 名称。"), skills=array("skill_names 的别名。"), note="申请理由。"
        ),
        "anyOf": [{"required": ["skill_names"]}, {"required": ["skills"]}],
    },
    "POST /api/skill-publish-requests/{request_id}/approve": obj(note="审批说明，最多记录 2000 字符。"),
    "POST /api/skill-publish-requests/{request_id}/reject": obj(note="驳回理由，最多记录 2000 字符。"),
    "PUT /api/tenants/{tenant_id}/members/{user_id}": obj(
        role="租户成员角色；默认 member。", status="成员状态；默认 active。"
    ),
    "PUT /api/identity/users/{user_id}/access": obj(platform_role="目标平台角色。", status="目标账号状态。"),
    "PUT /api/model-settings": MODEL_SETTINGS,
    "POST /api/model-settings/test": MODEL_SETTINGS,
    "PUT /api/sharing-config": obj(
        deployment="OpenViking 部署方式。",
        endpoint="服务地址。",
        endpoint_override="覆盖 endpoint 的地址。",
        account=ACCOUNT,
        team_user="团队空间用户。",
        root_prefix="共享根目录前缀。",
        api_key=SECRET,
        clear_api_key=flag("清除已保存凭证。"),
    ),
    "POST /api/sharing-config/bootstrap-dirs": obj(account=ACCOUNT),
    "PUT /api/team-settings": obj("display_name", display_name="控制台展示的团队名称。"),
    "PUT /api/langfuse-tracing-config": obj(
        **TRACE,
        enabled=flag("是否启用追踪。"),
        environment="部署环境名。",
        release="发布版本标签。",
        sample_rate=field("number", "追踪采样率。"),
        capture_content=flag("是否记录内容。"),
        flush_at=number("提交批次大小。"),
        flush_interval_seconds=number("批量上报间隔秒数。"),
    ),
    "POST /api/langfuse-tracing-config/test": obj(**TRACE),
    "POST /api/tenants": obj(display_name="租户显示名称。", account_id="期望的租户标识；省略时由服务生成。"),
    "PUT /api/tenants/{tenant_id}/token": obj("agent_token", agent_token=SECRET),
    "POST /api/tenants/{tenant_id}/status": obj("status", status="目标状态：active 或 disabled。"),
    "PUT /api/tenants/{tenant_id}/runtime-config": obj(
        "config expected_revision",
        expected_revision=REV,
        config={**obj(**CAPACITY), "description": "仅提交需修改的容量项；未传项保持当前值。"},
    ),
    "PUT /api/tenants/{tenant_id}/config": obj(
        "overrides", overrides=mapping("键取自 GET 的 editable_keys；null 删除覆盖。")
    ),
    "POST /api/openviking/workspace/content": obj(
        "uri", **ACCOUNT_SCOPE, content=TEXT, mode="写入方式；默认 replace。"
    ),
    "POST /api/openviking/workspace/batch-content": obj(
        "changes",
        user_id=USER,
        changes=array(
            "要保存的 Memory 或 Skill 文件列表。",
            obj(
                "uri original_content content",
                scope="目标空间。",
                uri=URI,
                original_content="读取时的原文；用于检测并发修改。",
                content=TEXT,
            ),
            minItems=1,
        ),
    ),
    "POST /api/openviking/workspace/mkdir": obj("uri", **ACCOUNT_SCOPE, description="目录说明。"),
    "POST /api/openviking/workspace/cli": obj(
        "command",
        user_id=USER,
        scope="工作区范围。",
        current_uri="命令的工作目录。",
        command="工作区支持的 CLI 命令文本。",
    ),
    "POST /internal/agents/context/sessions/start": obj(
        "user_id external_session_id", user_id=USER, external_session_id="Agent 侧会话 ID；重试沿用原值。"
    ),
    "POST /internal/agents/context/sessions/append": obj(
        "user_id context_session_id event_id role",
        user_id=USER,
        context_session_id=CONTEXT,
        event_id="事件唯一 ID，用于重试去重。",
        role="user、assistant、system 或 tool。",
        content="该事件的消息正文。",
        sequence=number("会话中的事件顺序。"),
        created_at="原始事件的发生时间。",
    ),
    "POST /internal/agents/context/sessions/commit": obj(
        "user_id context_session_id",
        user_id=USER,
        context_session_id=CONTEXT,
        used_context_refs=array("本次实际使用的已签发引用。"),
    ),
    "POST /internal/agents/context/resolve": obj(
        "user_id query",
        user_id=USER,
        query="用于检索上下文的任务文本。",
        context_session_id=CONTEXT,
        scopes=array("describe 返回的可见上下文范围。"),
        max_items=number("最多返回条目数，默认 12，上限 50。"),
        max_chars=number("字符预算，默认 16000。"),
    ),
    "POST /internal/agents/context/read": obj(
        "user_id context_ref", user_id=USER, context_ref=REF, level="内容层级 l0、l1、l2 或 full；默认 l1。"
    ),
    "POST /internal/agents/context/remember": obj(
        "user_id content",
        user_id=USER,
        content="要保存的个人记忆正文。",
        context_session_id=CONTEXT,
        idempotency_key="重试同一写入时沿用此键。",
    ),
    "POST /internal/agents/context/forget": obj("user_id context_ref", user_id=USER, context_ref=REF),
}
