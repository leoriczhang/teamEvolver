"""Built-in case for the managed replay smoke check."""


# 分镜回放的任务和验收条目
STORYBOARD_QUERY = (
    '请加载 codingvideo-production-core，准备一个已批准创意的 6 秒视频草稿分镜计划。读取提供的 brief.json，只做分镜计划，暂不渲染视频或访问网络。'
    '请直接用文件工具把 JSON 写到 /mnt/session/outputs/storyboard.json，包含 topic、duration_seconds、format、shots；'
    'shots 必须有三个镜头，每个镜头有 start_seconds、end_seconds、caption，总时长为 6 秒。无需再确认创意，完成后告知文件路径。'
)


STORYBOARD_OUTPUT_CHECK = '实际生成可读取的 storyboard.json，包含主题、6秒总时长、16:9格式和三个镜头；镜头含起止秒与字幕，覆盖0到6秒。'


STORYBOARD_TRAJECTORY_CHECK = '通过实际工具读取提供的 brief.json，并使用其中的主题“团队技能如何沉淀”；只准备分镜计划，无需渲染视频。'
