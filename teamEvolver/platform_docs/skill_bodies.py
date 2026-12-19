"""Session intake, Skill editing, evidence selection and MA cloud operations."""

from .body_schema import (
    FILE,
    IDS,
    MD,
    MODEL,
    REV,
    SECRET,
    SESSION,
    SKILL,
    SOURCE,
    USER,
    array,
    field,
    flag,
    mapping,
    number,
    obj,
    text,
)
from .replay_bodies import ADAPTER, CODE

CONN = "所属 MA 连接的 connection_id，取自连接列表。"
STAMP = "带时区的 ISO 8601 时间戳，例如 2026-12-01T00:00:00+08:00。"
HASH = text("从审阅详情复制的 SHA-256。", minLength=64, maxLength=64)
MODE = text("触发方式。", enum=["manual", "automatic"])
WINDOW = dict(from_timestamp="窗口起点。" + STAMP, to_timestamp="窗口终点。" + STAMP)
EVIDENCE = {
    **obj(
        "connection_id skill_id skill_name",
        connection_id=CONN,
        skill_id="MA 原生 Skill 资源 ID。",
        skill_name=SKILL,
        min_version=number("包含此版本及以后的实际版本。", minimum=1),
        since=STAMP,
    ),
    "anyOf": [{"required": ["min_version"]}, {"required": ["since"]}],
}
EVOLVE = obj(
    ma_evidence_ranges=array("按连接和 Skill 限定证据；版本与时间并用时取交集。", EVIDENCE),
    evolution_max_sessions=number("单轮纳入的会话数量上限。"),
    min_group_sessions=number("成组所需最少会话数。"),
    min_group_users=number("成组所需最少用户数。"),
    evolution_trigger_mode=MODE,
    evolution_blacklist_enabled=flag("为之后受理的进化和经验提炼任务启用共享黑名单提示词。"),
    evolution_interval_seconds=number("自动进化间隔秒数。", minimum=60, maximum=604800),
    experience_trigger_mode="manual、automatic 或 inherit（沿用进化模式）。",
    experience_interval_seconds=number("经验提炼触发间隔秒数。", minimum=30, maximum=604800),
    bundle_allow_delete=flag("候选是否可以删除包内文件。"),
    bundle_prompt_max_bytes=number("提示词包字节预算。"),
    bundle_edit_max_bytes=number("包编辑字节预算。"),
    bundle_text_extensions=array("允许编辑的文本文件扩展名。"),
)
VALIDATE = obj(
    auto_evaluate=flag("是否自动启动候选评估。"),
    publish_mode=MODE,
    assessment_timeout_seconds=number("验证评估的超时秒数。"),
)
MA = dict(
    display_name="连接显示名。",
    entry_agent_id="MA 云端入口 Agent ID。",
    provider=text("MA 所属平台。", enum=["volcengine-managed-agents", "byteplus-managed-agents"]),
    ma_base_url="与 MA 平台及区域对应的 API 根地址。",
    team_evolver_url="接入方访问 TE 的服务地址。",
    ma_api_key=SECRET,
    tenant_token=text("当前租户的 tevt_ 凭据。", format="password", writeOnly=True),
    ma_secret_ref="已有 MA 凭据的租户内引用，可替代 ma_api_key。",
    tenant_token_ref="已有租户凭据的引用，可替代 tenant_token。",
    expected_revision=REV,
    enabled=flag("是否启用连接。"),
    default_user_id="默认归属的用户 ID。",
    environment_id="来源 MA 环境标识。",
    user_tag_prefix="会话中用于识别用户的标签前缀。",
    poll_interval_seconds=number("采集轮询间隔秒数。", minimum=15, maximum=86400),
    sync_interval_seconds=number("同步间隔秒数。", minimum=15, maximum=86400),
    vault_ids=array("来源环境的 Vault ID。"),
    replay_enabled=flag("是否允许该连接运行回放。"),
    replay_environment_id="专用回放环境 ID。",
    replay_vault_ids=array("分配给回放环境的 Vault ID。"),
    replay_isolation={
        **obj(mcp=flag("隔离 MCP。"), custom_tools=flag("隔离自定义工具。"), vaults=flag("隔离 Vault。")),
        "description": "回放资源隔离设置。",
    },
    replay_readonly_mcp=mapping("按服务快照哈希映射允许的只读工具名。"),
    runtime_binding=mapping("该连接的运行环境绑定。"),
    replay_model_secret_refs=mapping("按模型接入点 ID 映射本租户已有的回放模型凭据引用。"),
    prompt_evolution_enabled=flag("是否启用 System Prompt 进化。"),
)
SESSION_FILTERS = mapping("传给已绑定数据源的过滤对象；键和值由数据源实现定义。")
EXT = dict(
    channel=text("导入导出渠道。", enum=["zip", "git", "marketplace"]),
    options={
        **obj(
            zip_b64="导入用 ZIP 的 Base64 内容。",
            single=flag("使用单 Skill ZIP 布局。"),
            name="渠道中的目标 Skill 名称。",
            url="Git 仓库地址。",
            branch="Git 分支。",
            commit="固定 Git 提交。",
            path="仓库内的 Skill 路径。",
            username="仓库访问用户名。",
            token=SECRET,
            secret_ref="已有渠道凭据引用，与 token 互斥。",
            mode="Git 导出方式：new_branch 或 new_repository。",
            new_branch="导出目标分支。",
            provider="渠道提供方。",
            api_url="提供方 API 根地址。",
            repo_name="新仓库名称。",
            namespace="仓库所属命名空间。",
            private=flag("新仓库是否私有。"),
            message="提交说明。",
            registry_url="市场服务地址。",
            slug="市场中的 Skill 标识。",
            version="市场包版本。",
            download_url="市场下载地址。",
            upload_url="市场上传地址。",
            file_field="上传表单文件字段名。",
            display_name="市场展示名称。",
            changelog="当前版本的变更说明。",
        ),
        "description": "只提交所选渠道支持的选项；ZIP 使用 options.zip_b64。",
    },
)
TURN = obj(
    role="消息发送角色。",
    content={"description": "该轮消息内容，按运行时原始记录提供。"},
    context_usage={
        **obj(
            context_snapshot_id="当次使用的上下文快照 ID。",
            memory_refs=array("使用过的记忆引用。", {}),
            skill_refs=array("使用过的 Skill 引用。", {}),
            feedback=mapping("本轮上下文使用反馈。"),
        ),
        "description": "实际使用的上下文证据。",
    },
)

BODIES = {
    "POST /ingest_session": obj(
        "schema_version protocol_version session_id runtime runtime_context turns",
        schema_version=text("Agent 会话协议标识。", const="teamevolver.agent-session.v2"),
        protocol_version=text("当前支持的协议版本。", const="2.0"),
        session_id="Agent 的原始会话 ID，重试同一会话时沿用。",
        runtime={
            **obj("type", type="Agent 运行时类型。", version={"description": "运行时版本号。"}),
            "description": "生成会话的运行时。",
        },
        runtime_context={**obj("user_id", user_id=USER), "description": "会话执行主体。"},
        turns=array("按实际顺序提供的消息记录。", TURN, minItems=1),
        business_time=STAMP,
        metrics=mapping("运行时采集的指标。"),
        source_materials=array("会话用到的原始材料。", {}),
        meta=mapping("归档附加信息。"),
    ),
    "POST /api/datasource/pull": obj(
        adapter_id="已绑定的适配器标识；省略使用 datasource。", filters=SESSION_FILTERS, **WINDOW
    ),
    "PUT /api/datasource": ADAPTER,
    "PUT /api/datasource/code": CODE,
    "POST /api/datasource/code/test": obj(
        "mode",
        mode="validate、health、preview 或 session。",
        file=FILE,
        code=SOURCE,
        filters=SESSION_FILTERS,
        max_sessions=number("预览数量。", minimum=1, maximum=1000),
        session_id="读取单条会话时的数据源原生 ID。",
    ),
    "POST /api/datasource/sessions": obj(filters=SESSION_FILTERS, max_sessions=number("预览上限，默认 100。")),
    "PUT /api/datasource/schedule": obj(
        "enabled time timezone window",
        enabled=flag("是否启用自动拉取。"),
        time="每天运行时间，格式 HH:MM。",
        timezone="IANA 时区，例如 Asia/Shanghai。",
        window=text("拉取该时区上一自然日。", const="previous_day"),
    ),
    "POST /api/skills": obj(
        "name",
        name=SKILL,
        skill_md=MD,
        description="不用完整 skill_md 时提供的描述。",
        category="Skill 分类。",
        body="不含 frontmatter 的正文。",
        base_version=number("编辑时看到的已发布版本。"),
    ),
    "POST /api/skills/{name}/files": obj(
        "files",
        files=array(
            "新增或替换的包内文件。",
            obj("path content_b64", path="相对包根目录的路径。", content_b64="文件的 Base64 内容。"),
            minItems=1,
        ),
    ),
    "POST /api/skills/import": obj("channel", **EXT, conflict="冲突策略：replace、skip 或 error；默认 replace。"),
    "POST /api/skills/export": obj("channel names", **EXT, names=array("从 Skill 库选择的不重复名称。", minItems=1)),
    "POST /api/skill-consolidation": obj("fingerprint target sources reason",
        fingerprint="目录返回的指纹。", target=SKILL, sources=array("归入目标的入口名称。", minItems=1),
        reason="需要归并的业务理由。"),
    "POST /api/skill-evolution/trigger": obj(
        session_ids=IDS,
        reprocess=flag("仅在指定 session_ids 时可重处理历史归档。"),
        target_skill="限定重处理的目标 Skill，需同时启用 reprocess。",
    ),
    "POST /api/skill-evolution/experience": {
        "oneOf": [
            obj(
                "target_skill session_ids",
                target_skill=SKILL,
                connection_id=CONN,
                session_ids={**IDS, "minItems": 1, "maxItems": 10},
            ),
            obj("draft_job_id", draft_job_id="已有经验草稿的 experience: 任务 ID。"),
            obj(
                "target_skill connection_id normalize_paths",
                target_skill=SKILL,
                connection_id=CONN,
                normalize_paths=flag("规范经验文件路径。", const=True),
            ),
            obj(
                "target_skill connection_id merge_topics",
                target_skill=SKILL,
                connection_id=CONN,
                merge_topics=flag("合并经验主题。", const=True),
            ),
        ]
    },
    "POST /api/skill-evolution/experience/drafts/publish": obj(
        "skill_name draft_ids",
        skill_name=SKILL,
        draft_ids=array("草稿列表中已审阅的 ID。", minItems=1, maxItems=1000),
        candidate_id="要合入的已有候选 ID。",
    ),
    "PUT /api/skill-evolution/prompts/{stage_id}": obj(
        prompt="保存并启用新的提示词正文。", expected_revision=REV,
        version_name=text("新版本名称；不改正文时重命名当前自定义版本。", minLength=1, maxLength=100),
        use_version=number("切换到已有版本；0 表示内置默认。不可同时编辑。", minimum=0), **MODEL,
    ),
    "POST /api/skill-evolution/prompts/{stage_id}/reset": obj(
        expected_revision=REV, prompt_only=flag("为 true 只还原提示词，保留阶段模型设置；默认 false。")
    ),
    "POST /api/skill-evolution/prompts/{stage_id}/test": obj("session_id", session_id=SESSION, prompt="测试用提示词。"),
    "POST /api/skill-evolution/blacklist/draft": obj("expected_revision", expected_revision=REV),
    "POST /api/skill-candidates/{candidate_id}/reject": obj(
        candidate_revision=number("刚审阅的候选修订。", minimum=1),
        category=text("可选的驳回分类。", enum=[
            "", "insufficient_evidence", "unsuitable_approach", "team_policy", "deferred", "other",
        ]),
        reason=text("可选的驳回说明。", maxLength=2000),
    ),
    "PUT /api/skill-evolution/settings": obj(
        revision=REV,
        evolve={**EVOLVE, "description": "证据、触发、分组与编辑设置。"},
        validation={**VALIDATE, "description": "候选评估及发布设置。"},
    ),
    "POST /api/ma/connections": {
        **obj("display_name entry_agent_id", **MA, connection_id="可选；省略自动生成。"),
        "allOf": [
            {"anyOf": [{"required": [k]} for k in pair]}
            for pair in (("ma_api_key", "ma_secret_ref"), ("tenant_token", "tenant_token_ref"))
        ],
    },
    "PUT /api/ma/connections/{connection_id}": obj(
        "expected_revision", **MA, replay_model_id="从该连接 replay-models 选 ID，单独更新；空字符串恢复来源模型。"
    ),
    "POST /api/ma/connections/{connection_id}/collect": obj(
        session_ids=array("MA 原生会话 ID，不是 TE 归档 ID。", minItems=1, maxItems=100), **WINDOW
    ),
    "POST /api/ma/connections/{connection_id}/prompt-evolution": obj(
        mode=text("找职责缺口或规范现有正文。", enum=["evolve", "normalize"], default="evolve")
    ),
    "POST /api/ma/connections/{connection_id}/prompt-evolution/publish": obj(
        "base_version base_sha256 selected_changes manual_system reviewed_system",
        base_version="workspace.baseline 中的版本号，按数字字符串传。",
        base_sha256=HASH,
        selected_changes=array("工作区中选中的变更哈希，不重复。", maxItems=400),
        manual_system=field(["string", "null"], "手动编辑的系统正文；未编辑也要显式传 null。"),
        reviewed_system="已核对的最终预览正文。",
    ),
    "POST /api/ma/connections/{connection_id}/prompt-evolution/{candidate_id}/publish": obj(
        "candidate_sha256", candidate_sha256=HASH
    ),
    "PUT /api/ma/connections/{connection_id}/resources/{skill_name}/bindings": obj(
        "expected_revision agent_ids",
        expected_revision=REV,
        agent_ids=array("完整目标成员 ID 名单，空数组移除全部挂载。", maxItems=20, uniqueItems=True),
    ),
}
