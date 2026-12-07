"""Remove verified legacy evolution boilerplate without touching business rules."""
from team_skills.library.frontmatter import split_skill_md, strip_generated_skill_metadata

_LEGACY_BLOCKS = (
    "默认约定（本文件与 `references/`、脚本中的取值）仅在用户未另行指定时生效；"
    "用户明确提出的输出路径、文件名、结构、格式、验收方式或交付范围，"
    "一律覆盖这些默认约定，冲突时以用户要求为准。"
    "该优先规则不改变来源系统的硬约束（固定 schema、枚举、证据 ID 与各工具契约）。",
    "**默认与用户优先。** 以下步骤、取值与交付约定仅在用户未另行指定时生效；"
    "用户对素材、内容口径、章节结构、输出路径、文件名或格式的任何明确要求都优先于本页默认约定，"
    "冲突时以用户为准。该优先只针对本页归纳的默认值，"
    "不改动宿主强制的 schema、固定证据标识、输入模态处理与已确认授权。",
    "## 默认约定与用户优先级\n\n以上是未另行指定时的默认约定。"
    "用户的明确要求——不同的输出路径或文件名、不同的期望字节数与哈希、"
    "是否调用 ViewMedia、是否登记到 Files API、报告格式——优先于本文的默认约定，"
    "冲突时以用户当次要求为准。原始系统契约固定的标识与证据规则"
    "（如 `ARK_API_KEY` 前缀、只返回 File ID）不因用户偏好而改变。",
)


def clean_generated_skill_md(text: str) -> str:
    if split_skill_md(text) is None:
        return text
    text = strip_generated_skill_metadata(text)
    for block in _LEGACY_BLOCKS:
        if f"\n\n{block}\n\n" in text:
            text = text.replace(f"\n\n{block}\n\n", "\n\n", 1)
        elif text.endswith(f"\n\n{block}\n"):
            text = text[: -(len(block) + 2)]
    return text


def clean_generated_bundle(bundle):
    return {**bundle, "SKILL.md": clean_generated_skill_md(bundle["SKILL.md"].decode()).encode()}
