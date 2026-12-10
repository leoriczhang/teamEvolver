"""Replay datasets, candidate validation and Memory replay input documentation."""

from .body_schema import (
    CHECK,
    CHECKLIST,
    DATASET,
    DRAFT,
    FILE,
    IDS,
    REV,
    RUNTIME,
    SKILL,
    SOURCE,
    TEXT,
    array,
    field,
    flag,
    mapping,
    number,
    obj,
    text,
)

FILTERS = {
    **obj(search="会话搜索词。", decision="分析结论。", start="起始时间。", end="结束时间。", skill=SKILL),
    "description": "会话筛选条件，与 session_ids 二选一。最多选 500 个归档。",
}
CASE = dict(
    case_id="用例在当前数据集内的 ID。",
    query="按原任务表述填写的输入问题。",
    skill_ids=array("本用例对应的数据集 Skill ID。"),
    checks=array("验收检查项。", CHECK, minItems=1),
    materials=array("回放时需要的输入文件。", obj("path", path="用例内的文件路径。")),
    provenance=mapping("用例的来源与历史基线信息。"),
    replay=mapping("该用例的回放上下文。"),
    metadata=mapping("附加业务信息。"),
)
DOC = dict(
    schema_version=text("固定协议名。", const="team-replay.dataset"),
    dataset_id=DATASET,
    name="数据集显示名称。",
    description="数据集用途说明。",
    skills=array(
        "数据集声明的 Skill；可用名称或版本引用。",
        {
            "anyOf": [
                {"type": "string"},
                obj("skill_id", skill_id=SKILL, revision="固定版本。", content_hash="对应包的哈希。"),
            ]
        },
    ),
    cases=array("测试用例列表。", obj("query checks", **CASE)),
    source=mapping("数据集的来源记录。"),
    metadata=mapping("附加业务信息。"),
    created_at="数据集创建时间。",
    updated_at="数据集更新时间。",
)
DOCUMENT = obj("schema_version cases", **DOC)
FILES = array(
    "与数据集一同上传的附件。",
    obj(
        "path",
        path="用例材料引用的相对路径。",
        content_b64="文件的 Base64 内容。",
        sha256="可选，校验原始内容的 SHA-256。",
        size=number("原始文件字节数。"),
    ),
    maxItems=500,
)
EDIT = dict(
    candidate_files=mapping("按包内路径提交的候选配套文件。"),
    candidate_skill_md=DRAFT,
    expected_sha256="从文件读取结果取得的基线 SHA-256。",
)
EXPECTED = "已审阅的 candidate_revision，取自候选详情；修改后须重新读取。"
METHOD = text(
    "auto 由策略选择；其他值指定候选执行或双分支对照。", enum=["auto", "candidate_execution", "full_ab"], default="auto"
)
ADAPTER = obj("file", file=FILE, revision=number("要绑定的源码版本；省略取可用版本。"))
CODE = obj(
    "file code expected_revision",
    file=FILE,
    code=SOURCE,
    expected_revision=field(["integer", "null"], "已读取的代码版本；新建可传 null。"),
)
MEMORY = dict(
    query="输入给两个回放分支的同一个业务问题。",
    checklist=CHECKLIST,
    runtime={**obj(type="回放运行时类型；默认 configured。"), "description": "执行环境；省略使用已配置环境。"},
)
PROBE = dict(
    subject_id="要比较的 Skill 或 Memory 主体 ID。",
    dataset={**DOCUMENT, "description": "固定测试数据集。"},
    runtime={**obj("type", type="执行适配器类型。"), "description": "回放使用的运行时及配置。"},
    options={**obj(**RUNTIME), "description": "本轮执行限制。"},
)
SKILL_BRANCH = obj("revision payload", revision="不可变版本标识。", payload=mapping("与该版本匹配的不可变 Skill 包。"))
MEM_BRANCH = obj(
    "revision uri content", revision="记忆版本标识。", uri="同一变更的目标 URI。", content="该分支的正文。"
)
BRANCH = {"anyOf": [SKILL_BRANCH, MEM_BRANCH]}
SELECTION = {"oneOf": [{"required": ["filters"]}, {"required": ["session_ids"]}]}
WITH_FILES = obj("schema_version cases", **DOC, files=FILES, expected_revision=REV)

BODIES = {
    "PUT /api/replay-adapter": ADAPTER,
    "PUT /api/replay-adapter/code": CODE,
    "POST /api/replay-adapter/code/test": obj(
        "file code context query",
        file=FILE,
        code=SOURCE,
        query="本次测试输入，1–32000 字符。",
        context={
            **obj(
                "runtime_type",
                runtime_type="必填运行时类型。",
                skill=mapping("测试 Skill。"),
                materials=array("输入材料。", {}),
                context_snapshot=mapping("上下文快照。"),
                timeout_seconds=number("测试超时，默认 30 秒。", minimum=1, maximum=120),
            ),
            "description": "测试运行上下文。",
        },
    ),
    "PUT /api/replay/settings": obj(
        "expected_revision config",
        expected_revision=REV,
        config={**obj(**RUNTIME), "description": "回放并发、超时和交互限制。"},
    ),
    "POST /api/replays/{domain}": obj(
        "subject_id dataset runtime baseline candidate",
        **PROBE,
        baseline={**BRANCH, "description": "基线分支；domain 决定使用哪种结构。"},
        candidate={**BRANCH, "description": "候选分支；Memory 须和基线使用同一 URI。"},
    ),
    "POST /api/datasets": {
        "oneOf": [
            WITH_FILES,
            {
                **obj("name", name="数据集名称。", description="用途说明。", session_ids=IDS, filters=FILTERS),
                **SELECTION,
            },
        ]
    },
    "PATCH /api/datasets/{dataset_id}": obj(
        **{k: DOC[k] for k in ("name", "description", "skills", "cases")}, expected_revision=REV
    ),
    "POST /api/datasets/{dataset_id}/cases": {
        **obj(session_ids=IDS, filters=FILTERS, expected_revision=REV),
        **SELECTION,
    },
    "PATCH /api/datasets/{dataset_id}/cases/{case_id}": obj(**CASE, expected_revision=REV),
    "DELETE /api/datasets/{dataset_id}/cases/{case_id}": obj(expected_revision=REV),
    "POST /api/datasets/{dataset_id}/runs": obj(**RUNTIME),
    "POST /api/replay-lab/datasets/synthesize": obj("skill_id", skill_id=SKILL, session_ids=IDS),
    "POST /api/replay-lab/datasets": WITH_FILES,
    "PUT /api/replay-lab/workspace/{name}/file": obj(
        "path content expected_sha256", path="Skill 包内路径。", content=TEXT, expected_sha256=EDIT["expected_sha256"]
    ),
    "POST /api/replay-lab/skills/{name}/save": obj(
        "candidate_skill_md expected_sha256", **EDIT, delete_files=array("需要从候选包删除的文件路径。")
    ),
    "POST /api/replay-lab/runs": obj(
        "skill_id dataset_id candidate_skill_md",
        skill_id=SKILL,
        dataset_id=DATASET,
        candidate_skill_md=DRAFT,
        candidate_files=EDIT["candidate_files"],
        expected_version=number("核对已读取的版本。"),
        expected_tree_sha256="核对已读取的包树哈希。",
        **{k: RUNTIME[k] for k in ("timeout_seconds", "max_interactions")},
    ),
    "PATCH /api/skill-candidates/{candidate_id}/feedback": obj("reviewed", reviewed=flag("是否标记为已审阅。")),
    "PUT /api/skill-candidates/{candidate_id}/content": obj(
        name="已有 Skill 的名称，不支持改名。",
        description="更新后的用途说明。",
        category="更新后的分类。",
        content="更新后的 Markdown 正文。",
        candidate_revision=number(EXPECTED),
    ),
    "POST /api/skill-candidates/{candidate_id}/evaluate": obj(validation_method=METHOD),
    "POST /api/skill-candidates/{candidate_id}/validate": obj(
        mode="auto 按评估结论处理；confirm 为人工确认。",
        candidate_revision=number(EXPECTED),
        validation_method=METHOD,
        confirmation_reason="人工确认理由，最多 2000 字。",
    ),
    "POST /api/memory/changes/{change_id}/true-replay": obj("query checklist", **MEMORY),
    "POST /api/openviking/memory/true-replay": obj(
        "query checklist",
        **MEMORY,
        memory_path="被比较的 Memory 路径。",
        before_content="基线分支的 Memory 正文。",
        after_content="候选分支的 Memory 正文。",
    ),
}
