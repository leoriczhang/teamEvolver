"""Built-in Replay continuation and evidence prompts."""


# 续跑与已知要求
KNOWN_REQUIREMENTS_HEADER = """

本次任务的已知要求：
"""


SERVICE_RECOVERY = '刚才工具服务暂时不可用。请沿用当前会话和已完成的文件，从被打断的步骤继续原任务，先确认工具是否恢复，再完成之前要求的修订和核验；如果仍不可用，请保留真实错误和当前产物。'


# 反馈与评审重试
FEEDBACK_RETRY = '用自然的用户口吻改写追问，只保留允许提出的工作要求，不引用内部评测术语或编号。'


JUDGE_RETRY = (
    """
上次响应不符合格式。只输出合法 JSON；items 必须恰好覆盖每个原始 checklist ID 一次，不得改写、漏掉或增加 ID。satisfied 和 all_satisfied 必须是布尔值，positive_observations 必须是字符串数组。不要改变判定标准。"""
)


# 模型载荷中的分隔标签
JSON_SCHEMA_HEADER = '\nJSON Schema: '


VISUAL_SHA_HEADER = 'Visual evidence SHA-256: '
