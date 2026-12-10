"""Memory aggregation, knowledge mining and Skill mining request contracts."""

from .body_schema import ACCOUNT, REV, TEXT, URI, array, flag, mapping, number, obj, text

MEMORY = dict(
    account_id=ACCOUNT,
    user_ids=array("限定参与聚合的用户 ID；省略由租户配置确定。", minItems=1, maxItems=50000, uniqueItems=True),
    kinds=array("要聚合的 Memory 类别；省略使用配置。"),
    target_uri="团队 Memory 输出的资源 URI。",
    mode=text("增量或全量聚合。", enum=["incremental", "full"], default="incremental"),
    last_compile_time={
        "description": "上轮编译时间，ISO 时间或 Unix 秒。",
        "anyOf": [{"type": "string"}, {"type": "number"}],
    },
)
PIPELINE = dict(
    max_rounds=number("最多编译轮数。", minimum=1, maximum=5),
    runtime_timeout_seconds=number("单次运行期限（秒）。", minimum=60, maximum=7200),
)
CONTINUE = obj(
    checkpoint_id="任务当前 pending_checkpoint.id；等待人工输入时提供。",
    answers=mapping("按提问 ID 填写的答案。"),
    unresolved=array("尚未解决的提问。"),
    references=mapping("按提问提供的引用材料。"),
    feedback="本轮补充意见。",
    request_id="人工提交的去重标识。",
)
SOURCE = "来源清单返回的 source_id。"
B64 = "原始文件内容的 Base64 编码，不含 data URL 前缀。"
MEMORY_COUNTS = {
    k: number(v)
    for k, v in {
        "account_user_limit": "单轮盘点的用户上限。",
        "account_user_page_size": "读取账户用户时每页条数。",
        "phase1_concurrency": "复制来源快照的并发数。",
        "merge_fan_in": "每组合并的来源数。",
        "merge_concurrency": "执行合并的并发数。",
        "partition_threshold": "启用分区的用户数阈值。",
        "partition_count": "输出哈希分区数量。",
        "publish_batch_users": "增量发布每批用户数。",
        "run_detail_limit": "运行详情保留数量上限。",
        "compile_runtime_timeout_seconds": "编译期限（秒）。",
    }.items()
}

BODIES = {
    "POST /api/aggregation/run": obj(**MEMORY, pipeline="aggregation、maintenance 或 both；默认 both。"),
    "POST /api/memory/maintenance/run": obj(**MEMORY),
    "POST /api/aggregation/settings": obj(
        "expected_revision",
        expected_revision=REV,
        maintenance_trigger_mode="维护触发方式：manual 或 automatic。",
        enabled=flag("是否启用聚合。"),
        maintenance_interval_seconds=number("自动维护周期（秒）。", minimum=300, maximum=2592000),
        shared_knowledge_prefix="共享知识输出前缀。",
        okf_skill_uri="聚合阶段使用的 Skill URI。",
        maintenance_skill_uri="维护阶段使用的 Skill URI。",
        staging_dir="快照暂存目录名。",
        kinds=MEMORY["kinds"],
        preserve_manual_edits=flag("合并时保留人工编辑过的内容。"),
        incremental_publish=flag("按批次增量发布。"),
        state_dir="模块状态目录配置项。",
        **MEMORY_COUNTS,
    ),
    "PUT /api/aggregation/okf-skill": obj("body", body="含 frontmatter 的完整 SKILL.md，名称须与该阶段 URI 匹配。"),
    "POST /api/knowledge-mining/tasks": obj(
        account=ACCOUNT,
        source_uri="已配置的来源 URI。",
        target_uri="已配置的 Wiki 目标 URI。",
        skill_uri="配置的编译 Skill URI。",
        instruction="本轮附加编译要求。",
        last_compile_time="增量编译水位时间。省略使用上次成功记录。",
    ),
    "POST /api/knowledge-mining/upload": obj(
        "files",
        account=ACCOUNT,
        kind="source 或 wiki，默认 source。",
        directory_uri="该范围内的目标目录。",
        target_uri="directory_uri 的兼容写法。",
        files=array(
            "要上传的资料。",
            {
                **obj(path="相对目录的路径。", name="path 的兼容写法。", content_b64=B64, content_base64=B64),
                "allOf": [
                    {"anyOf": [{"required": [k]} for k in pair]}
                    for pair in (("path", "name"), ("content_b64", "content_base64"))
                ],
            },
            minItems=1,
            maxItems=200,
        ),
    ),
    "POST /api/knowledge-mining/graph": obj(account=ACCOUNT),
    "POST /api/knowledge-mining/tasks/{identifier}/cancel": obj(account=ACCOUNT),
    "POST /api/knowledge-mining/content": obj(
        "uri content", account=ACCOUNT, kind="source 或 wiki。", uri=URI, content=TEXT
    ),
    "POST /api/mining/settings": obj(
        "expected_revision",
        expected_revision=REV,
        pipeline={**obj(**PIPELINE), "description": "任务默认运行限制。"},
        prompts=array(
            "要覆盖的编译提示词。", obj("id prompt", id="当前为 ov_compile。", prompt="编译 Skill 的完整正文。")
        ),
    ),
    "POST /api/mining/prompts/{stage_id}/reset": obj("expected_revision", expected_revision=REV),
    "POST /api/mining/jobs": obj(
        "input_dir",
        input_dir="已登记且带 Skill 知识源标签的目录 URI。",
        source_id=SOURCE,
        account=ACCOUNT,
        name="挖掘任务显示名。",
        **PIPELINE,
        human_checkpoints=flag("是否等待人工补证。", default=True),
        mining_mode="挖掘模式，默认 auto。",
        mining_direction="需要重点挖掘的方向。",
        target_skill_count=number("目标 Skill 数。"),
    ),
    "POST /api/mining/jobs/{job_id}/resume": {
        "oneOf": [
            {"type": "object", "maxProperties": 0, "description": "普通恢复不传字段。"},
            obj(
                "action request_id expected_task_id budget_seconds",
                action=text("重试并调整预算。", const="retry_with_new_budget"),
                request_id="本次授权的唯一标识。",
                expected_task_id="当前失败的 Compile Task ID。",
                budget_seconds=number("本次重试的新执行期限（秒）。"),
            ),
        ]
    },
    "POST /api/mining/jobs/{job_id}/supplements": obj(
        "checkpoint_id files",
        checkpoint_id="正在等待的补证节点 ID。",
        files=array(
            "单次补充 1–10 个文件。",
            obj("name content_base64", name="不含目录的文件名。", content_base64=B64),
            minItems=1,
            maxItems=10,
        ),
    ),
    "POST /api/mining/jobs/{job_id}/continue": CONTINUE,
    "POST /api/mining/jobs/{job_id}/finish": CONTINUE,
    "POST /api/mining/artifacts/content": obj("path content", path="从任务详情复制的产物路径。", content=TEXT),
    "POST /api/mined-jobs/{job_id}/skills/{skill_name}/submit": obj(artifact_path="任务内已审阅的 Skill 产物路径。"),
    "POST /api/mining/ov-sources": obj("uri", account=ACCOUNT, uri=URI, name="来源显示名。", tags=array("来源标签。")),
    "PATCH /api/mining/ov-sources/{source_id}": obj(
        account=ACCOUNT, name="新的来源显示名。", tags=array("更新后的来源标签。")
    ),
    "POST /api/mining/ov-source-content": obj(
        "source_id uri content original_content",
        account=ACCOUNT,
        source_id=SOURCE,
        uri=URI,
        content=TEXT,
        original_content="上次读取的原文，用于检测并发修改。",
    ),
    "POST /api/mining/ov-source-upload": obj(
        "source_id files",
        account=ACCOUNT,
        source_id=SOURCE,
        parent_uri="来源内的目标目录；省略使用来源根目录。",
        files=array(
            "本次上传的文件。",
            {
                **obj("content_b64", name="文件名。", relative_path="相对目标目录的文件路径。", content_b64=B64),
                "anyOf": [{"required": ["relative_path"]}, {"required": ["name"]}],
            },
            minItems=1,
            maxItems=50,
        ),
    ),
    "DELETE /api/mining/ov-entry": obj("source_id uri", account=ACCOUNT, source_id=SOURCE, uri=URI),
}
