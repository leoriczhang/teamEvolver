# TeamEvolver 提示词目录

本目录是 TeamEvolver 仓库内维护内置提示词的唯一位置。**提示词正文写在按业务归档的 Python 模板中**，正文用 Markdown 的标题、强调和列表组织。Prompt Studio 的运行时覆盖和归档的用户原话由各自的数据链路管理。

| 分类 | 从这里开始看 |
| --- | --- |
| 经验 | [日常提炼与索引](experience/distillation.py) · [历史维护与专项脚本](experience/maintenance.py) |
| Skill | [进化](skills/evolution.py) · [规划 Agent](skills/agent.py) · [方法论](skills/methodology.py) · [源码修复](skills/failure_repair.py) |
| 会话 | [会话与 Trace 分析、话题切分](sessions/analysis.py) |
| 回放 | [数据集、评审与反馈](replay/templates.py) · [续跑与重试](replay/continuations.py) |
| 挖掘 | [共用规则](mining/common.py) · [工作流](mining/workflow.py) · [原生编译](mining/native.py) · [版本化 Skill 包](mining/compiler_skills/) |
| 记忆 | [聚合与维护](memory/templates.py) |
| 共用 | [证据整理](shared/evidence.py) · [状态机](shared/state_machines.py) |

## 写法

- **完整提示词**：一级标题说明任务；二级标题划分目标、输入、步骤和输出；三级标题写某一部分的子规则。并列要求用列表，按顺序执行的动作用编号。
- **关键约束**：用加粗标出必须执行的动作，用反引号标记字段名、枚举值和工具名。短通知保持简短，直接说明下一步。
- 共用规则定义一次，通过 Python 常量复用。占位符、输出字段以及版本化协议保持与调用方和测试一致。
- 带版本或按原文校验的编译提示词，可以整理源码里的分组与换行，但要保持传给模型的文本一致。原生包中的 `SKILL.md` 和参考文件保留原格式。
