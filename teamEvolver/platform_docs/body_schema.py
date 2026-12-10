"""Build documentation-only JSON Schemas for routes that validate their own JSON."""


def field(kind, description, **constraints):
    return {"type": kind, "description": description, **constraints}


def text(description, **kw):
    return field("string", description, **kw)


def number(description, **kw):
    return field("integer", description, **kw)


def flag(description, **kw):
    return field("boolean", description, **kw)


def mapping(description, **kw):
    return field("object", description, **kw)


def array(description, items=None, **kw):
    return field("array", description, items={"type": "string"} if items is None else items, **kw)


def obj(required="", **fields):
    properties = {k: text(v) if isinstance(v, str) else v for k, v in fields.items()}
    keys = required.split()
    if not set(keys) <= properties.keys():
        raise ValueError(f"Unknown required properties: {set(keys) - properties.keys()}")
    return {"type": "object", "properties": properties, **({"required": keys} if keys else {})}


REV = number("读取当前资源时返回的 revision，用于检测并发修改；冲突后重新读取。")
USER = "当前操作所属用户的 ID，不是显示名称。"
ACCOUNT = "OpenViking 账户 ID；须与当前租户绑定的账户一致。"
URI = "从当前范围的资源目录取得的 viking:// URI。"
SECRET = text("本次配置使用的凭据。仅在设置或更换时传入。", format="password", writeOnly=True)
TEXT = "要保存的文本正文。"
FILE = "适配器的文件名，取自对应适配器列表。"
SOURCE = "适配器的 UTF-8 源码，与 file 对应。"
IDS = array("TE 归档 ID 列表，取自 /api/sessions/page。不要传 MA 原生 ID。")
SESSION = "TE 归档 ID，取自 /api/sessions/page。"
CONFIG = "要保存的配置值。"
SKILL = "目标 Skill 名称，取自当前工作区或 Skill 库。"
DATASET = "测试数据集 ID，取自 /api/datasets。"
MD = "完整 SKILL.md，含名称和描述等 frontmatter 及正文。"
DRAFT = "待试跑或保存的完整候选 SKILL.md。"
MODEL = dict(
    model="分析模型 ID 或推理接入点。",
    base_url="模型服务的 API 基础地址。",
    temperature=field("number", "采样温度。"),
    max_tokens=number("单次输出的 token 上限。"),
    api_key=SECRET,
    clear_api_key=flag("为 true 时清除现有凭据。"),
)
RUNTIME = dict(
    concurrency=number("允许并发的回放数；0 不设上限。", minimum=0),
    timeout_seconds=number("执行超时秒数；0 不设上限。", minimum=0),
    max_interactions=number("允许的交互次数；0 不设上限。", minimum=0),
)
CHECK = obj(
    "id kind text",
    id="用例内唯一检查项 ID。",
    kind=text("检查输出或执行轨迹。", enum=["output", "trajectory"]),
    text="可判定的具体检查要求。",
    evidence_mode="证据形式，例如 text 或 artifact。",
    polarity="负向要求可用 must_not。",
)
CHECKLIST = {
    "description": "验收清单；可用逐行文本、字符串数组，或包含 id、kind、text 的检查项数组。",
    "anyOf": [
        {"type": "string", "minLength": 1},
        array("至少一项", {"anyOf": [{"type": "string"}, CHECK]}, minItems=1),
    ],
}
