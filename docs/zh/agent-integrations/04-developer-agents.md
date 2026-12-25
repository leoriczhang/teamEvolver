# 接入日常开发 Agent

在 Agent 实际运行的机器上使用 `te` 和 `te-connect` Skill。TE 的 API、Worker 和 PostgreSQL 只在中心实例运行，不需要改 Agent 源码、业务仓库或另外安装 TE 服务。

## 1. 准备中心 TE

1. 部署同一版本的 API 与 Worker，先应用 Schema 再升级两种角色。用可达的 HTTPS 地址；如果服务只监听 HTTP，可以用 SSH 端口转发后连接 `http://127.0.0.1:52010`，不能通过明文 HTTP 跨机发送凭证或 Session。
2. 选一个试点租户，给你的控制台账号开通成员权限，并确认该租户有 Account ID、分析模型的实际调用测试已成功。个人试点可在「进化设置 → 运行策略」把不同用户门槛设为 1，保留至少两条独立 Session；同一人跨机器或跨框架仍是一个用户。已有 MA 证据范围的租户建议先使用独立试点租户，不改变 MA 策略。
3. 开启自动 Skill 进化，保持发布模式为手动。是否自动验证独立设置；普通 Agent 需要单独绑定 [Replay Adapter](../api/03-replay-branch.md) 才能执行真实回放。不要把无回放记录当成验证通过。

## 2. 安装并引导式配置 Skill

**普通成员**：选择所属租户，打开「工作台 → 我的 Agent」，下载本页的 `te-connect` 并生成个人 Key。在本机配置向导中填入页面显示的 TE 地址、租户 ID、Agent 用户 ID 和个人 Key，选择 Runtime 后保存。回到「我的 Agent」刷新列表，核对机器和 Runtime。个人 Key 仅授权本人在当前租户接入，默认 90 天，也可在生成时选择「长期有效」。两种 Key 都能在同页单独撤销。下文「接入中心」的租户 Key 路径供管理员使用。

优先使用 `te-connect.zip`，其中包含 Skill 和同版本的客户端，不需要另装 CLI、配置 PATH 或安装 TE 服务端依赖。接入机需有 Python 3.10+。离线发布包 `app.tar` 包含该 ZIP，也可以在 TE 仓库构建：

```bash
python3 scripts/te_client_zipapp.py te.pyz --skill-zip te-connect.zip
```

同一台机器可接入多个 TE 实例或租户。在本机配置窗口选择「新增连接」，或运行
`te --profile NAME configure`。每个连接独立保存地址、租户和 Key。自动上报优先使用最具体的项目范围；
同等范围命中多个连接时暂停上报。用 `te connections --project /绝对项目路径 --runtime trae`
查看实际目标。多个连接可以共用工具的 Skills 目录。同名 Skill 会分别安装，后安装的一份会显示带连接名的本地名称，例如 `workflow-my-team`。

在运行 Codex 的机器上解压 ZIP，得到 `~/.agents/skills/te-connect/SKILL.md`；Claude Code 可使用 `~/.claude/skills/`，Trae 使用 `~/.trae-cn/skills/te-connect/SKILL.md`（`TRAE_SKILLS_DIR` 可覆盖目录）。如果已安装过 `te-connect`，更新原来的安装位置。

- **WorkBuddy**：在桌面端「[专家·技能·连接器 → 技能 → 添加技能 → 上传技能](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market)」导入 ZIP，或将解压后的 `te-connect` 放入代码项目的 `.codebuddy/skills/`。TE 的用户级安装和同步目录默认为 `~/.codebuddy/skills`。会话由本地会话 JSONL 自动采集（`~/.workbuddy/projects`、`~/.workbuddy-ai/projects`、`~/.codebuddy/projects`），无需 Skill 上报；可用 `te capture source-root --runtime workbuddy DIR` 覆盖默认根目录。
- **豆包工作**：在「[插件·技能·伙伴 → 技能 → 添加 → 上传技能](https://www.doubao.com/work/docs/zh-cn/articles/081010973544-skills)」导入解压后的整个 `te-connect` 文件夹，选择「本地电脑」，在新任务里用 `/` 或 `@` 调用。团队 Skill 同步目录可留空；同步到普通本地目录后，需要在客户端手动导入团队 Skill。会话由本机 LarkShell workspace 下的 `.sessions` 轨迹自动采集（工具调用与 used/injected skills 自动补齐），无需 Skill 上报；项目级授权需覆盖 `~/.doubao/lark-chats`（或使用全局范围），可用 `te capture source-root --runtime doubao-work DIR` 覆盖默认根目录。

**管理员分发**：在当前租户的「设置 → 接入中心 → Runtime 主动上报 → 链接智能体」点「下载租户接入包」，发给成员。包里已带入 TE 地址、租户名称和 ID、现有租户 Key、以及部署已配置的证书指纹。「查看 Agent 接入信息」仍提供手工复制方式。成员安装收到的包后，新开 Agent 会话说：

> 安装并配置 TE Skill。

Skill 会运行自带客户端的 `configure` 命令，打开本机配置窗口。使用租户接入包时，已有账号的成员选「使用已有账号」，输入原来的 Agent 用户 ID 和密码。没有账号的成员选「注册新账号」，填写未被占用的 ID，设置并确认自己的密码（8 到 128 个字符）。没有系统初始密码。换电脑时，打开同一团队的接入包，用这组账号和密码接入；旧账号没设过密码，请管理员在原账号上设置。首次配置默认勾选 Trae、Codex、豆包工作，保存后自动上报本机所有项目的新会话和脱敏后的工具内容、自动同步已发布的团队 Skill，并允许符合条件的新会话参与自进化。系统从运行向导的电脑识别本地目录；有特殊需求可在「可选设置」调整：

- Agent Runtime：支持多选，见下方各运行时的接入方式。只有所选范围内的新会话可自动上报；
- 会话上报方式：关闭自动上报（仍可手动上报）/ 仅手动上报 / 自动上报新会话；选自动上报时再选「当前项目」或「本机所有项目」；
- 团队 Skill 同步：关闭 / 按需手动同步 / 自动同步已发布的团队 Skill；
- 团队 Skill 自进化：不参与 / 参与（仅当前项目会话作为进化证据）/ 参与（本机所有项目会话作为进化证据）。

窗口提交时会校验地址、证书、租户、用户 ID 和 Key。注册和验证密码都使用接入包预填的地址，内网部署可使用 HTTP；客户端不保存密码。注册时遇到已占用的 ID 会提示使用已有账号或换一个 ID。已有 TE 账号也可用个人 Key 接入。Key 不回显、不写入页面状态、Skill 或业务仓库。保存时在已知的 Skills 目录安装或更新 `te-connect`，豆包工作通过客户端导入。偏好终端或无浏览器环境可运行 `configure --terminal` 使用交互式问答；重新运行 `configure` 或 `te ui` 可管理已保存的配置。不同租户或独立连接使用不同的 `--profile`（放在子命令前）。配置完成后可运行 `te status` 查看已启用的能力、Runtime、作用范围与 `skill_reporting`（不输出密钥）。

开源包不预填任何部署信息。客户端只用 HTTP 查公开接入提示（`GET /api/agent-connect`），不在该连接上发密码、Key 或 Session。TE 在同一主机公布 HTTPS 时，客户端会自动探测。受信 HTTPS 不需要证书文件或指纹。对于内网 IP 上的自签证书，管理员可为受信网络启用首次人工确认；用户只在终端确认一次，不必把证书或指纹发给 Agent。更严格的环境请用管理员通过可信渠道提供的 `--fingerprint` 或公开 CA PEM（`--certificate`），在运行 `configure` 时传入。客户端不会自动信任变更后的证书。若没有可用 HTTPS，请管理员按[部署指南](../guides/02-deployment.md#为-agent-提供-https-入口)开启并公布入口；也可用已建立的本机 SSH 隧道。

配置后，同一机器的项目共用连接；自动上报只在配置窗口选择 `auto` 并确认的范围内生效，不补传历史。若 Codex 提示 Hook 待审阅，在 Codex CLI 的 `/hooks` 中审阅并信任 TE 的 `Stop` Hook，再开新会话。若重启后采集进程停止，可以请 Agent 再执行一次 `configure` 或 `te ui` 重新打开配置窗口；不会安装开机服务。租户的「自动 Skill 进化」是独立设置，由管理员在「进化设置 → 运行策略」中开启，不会随接入或上报自动打开。原有显式命令 `setup --url ... --tenant ...` 与 `capture enable ...` 仍可用于脚本或单项目授权。下文的 `te` 可替换为 `python3 /绝对路径/te.pyz`。

中心只替换 `te-connect.zip` 时，下载入口会提供新版。要让已安装的客户端自动更新，管理员还需[发布签名版本并接入更新渠道](../guides/07-client-updates.md)。接入后，采集进程或 Agent 执行 `te status` 时会定期后台检查；已校验版本会在下次启动时生效，运行中的采集进程会完成当前轮再切换。旧版首次升级需手动替换 `te-connect.zip` 内的文件或重新导入；原连接配置独立保存，无需重填 Key。团队 Skill 自动同步仍只更新团队库发布的 Skill。

## 3. 逐项目开启后台采集

自动安装 Hook 当前支持 Linux/macOS；其他环境可以使用标准 Session v2 文件导入。已有连接、明确授权一个项目后，Agent 可直接执行：

```bash
te capture enable --project /absolute/path/to/project --runtime codex --tenant pilot
```

Claude Code 使用 `--runtime claude-code`。新的授权只覆盖所选 Runtime 下的该项目目录及其子目录，不改变已有授权。也可以手动分步配置：

```bash
te capture allow /absolute/path/to/project
te capture install --runtime codex
te capture install --runtime claude-code
te capture run
```

按本机实际使用的 Agent 安装 Hook。Codex 在交互会话用 `/hooks` 审阅并信任 TE 的 `Stop` Hook；仅写入配置不会执行。根据运行时提示启用后打开新会话。Codex 与 Claude Code 的 Hook 只记本地接入标记；后台进程负责读取并上报。保持 `te capture run` 运行，可交给本机进程管理器。`te capture flush` 可单次处理到期标记。Codex 按已完成轮次并在空闲约五分钟后上报；Claude Code 正常结束时可提前处理，未退出时也走空闲窗口。仍在写入的轮次、子 Agent、未授权目录和授权前的轮次不作为自动上报来源。网络或服务暂不可用时重试，标记最多保留 72 小时；未接受的非法或不支持格式不会反复投递。`te capture deny /absolute/path/to/project` 停止该范围的新采集和待上报；已上传的记录不受影响。`te capture uninstall --runtime RUNTIME` 只移除该配置中由当前客户端登记的 Hook。

默认上报经过本地规则脱敏的用户输入、回复、工具调用（含参数与结果正文，脱敏为 `[redacted]`）；不发送附件、模型推理和原始 Session 文件。若项目不允许发送工具文本，可在 `configure` 页面选择“仅工具名”，或在连接时显式使用 `--tool-content omit`。脱敏不是保密证明；不要给无权转交源码、敏感任务正文或密钥的项目开启自动采集。可先用 `te session preview` 或 `te session preview-import` 在本地核对将发送的内容，再用 `te session submit` 确认上报。客户端只在观察到对已安装团队 Skill 的可核对读取时记录使用；证据不能核实版本时不补猜。

### 对账及补齐历史轮次

会话页默认按原会话分页展示。展开查看各批正文、发生和入库时间；切到「按归档批次」可以导出或建数据集。旧数据没有可验证的原会话标识就单列；没有逐轮标识的合计显示为「各批合计」。

Codex 和 Claude Code 的后台进程每五分钟检查曾经由已授权 Hook 记录、现已空闲的原文件。如果授权仍有效且文件仍在，只补服务端尚未接收的授权内轮次。旧版游标只有与现有授权和原文件精确匹配才接管。这两类文件的断网待发标记不会因超过 72 小时被丢弃。`te capture gaps` 查看本机观察到的授权前轮数及需要复查的异常；这些数字不是服务器掌握的总轮数。

在原电脑上运行以下命令。只对账时不写 `--preview-dir`；要预览授权起点之前的缺口，额外加 `--include-history`。对账和创建预览均不会上传正文。

```bash
te session reconcile --source-id 原会话指纹 --preview-dir ./te-review --include-history
te session submit ./te-review/实际生成的预览文件.json
te session reconcile --source-id 原会话指纹
```

也可用 `te session reconcile 原文件 --runtime codex --id 原生会话ID` 指定来源。`accepted` 表示已受理，`archived` 表示轮次已在归档中核对到；`before_authorization` 不会自动补传，`needs_review` 不会猜测覆盖范围。提交前会再次检查是否已受理，部分重叠须重新对账。来源文件已删除、授权已撤销，或服务端不可达时不宣告补齐。

### 无 Hook 的工具：任务结束后自动上报

Trae、DeepSeek Harness 和千问办公共用 `te-connect` 的任务收尾检查；WorkBuddy 与豆包工作由本地轨迹自动采集，无需规则或 Skill 上报。开启自动上报并保存后，客户端为 Trae 写入规则；其余工具由 Agent 通过可用的工具设置导入 Skill、添加并核对收尾规则。向导不要求用户复制指令。如果工具没有可用的规则入口或无法运行本机客户端，Agent 会指出哪一步无法完成。

新开本地会话后，Agent 在实质任务收尾时按实际工具和项目确认授权，只把尚未上报的已完成交互写入私有临时 JSON，并按选定连接执行：

```bash
python3 /绝对路径/te-connect/scripts/te.pyz --profile PROFILE session report \
  --runtime RUNTIME --project /absolute/path/to/project --file /tmp/te-report.json
```

`session report` 只在当前 profile 的 `capture.mode` 为 `auto`、Runtime 已配置、项目在授权范围内时接受上报，自动丢弃授权时间之前的轮次，沿用本地脱敏和 `tool_content` 策略，不补传历史，也不接受凭摘要编造的记录。`te status` 的 `skill_reporting` 会列出当前由 Skill 自主上报的 Runtime。

WorkBuddy 使用 `--runtime workbuddy`，豆包工作使用 `--runtime doubao-work`，千问办公使用 `--runtime qwenwork`。先在相应客户端的新本地任务里运行 `te status`，确认可访问同一份本机配置，再用一条新任务的 Session 受理回执核对渠道。云端任务不会继承本机配置。

### 其他桌面与终端 Agent

在 `configure` 中选对应 Runtime，先授权一个项目并打开新会话。Linux/macOS 可自动安装本地 Hook 和插件。

| 运行时 | 接入入口和范围 |
| --- | --- |
| OpenCode `opencode` | 使用 [OpenCode 2](https://opencode.ai/v2/docs/)，重启 OpenCode 服务（包括共享后台服务）。TE 插件只采集正常完成的本地会话轮次，不接 1.x 插件、子会话或 Fork。 |
| Cursor `cursor` | 使用 [Cursor Desktop Agent Chat](https://cursor.com/docs/agent/hooks) 单目录工作区，并允许本地用户 Hook。按会话 ID、生成 ID 配对输入、答复与工具结果；取消或记录不完整的轮次不上报。不含 Tab、Cloud Agent。 |
| 千问办公 `qwenwork` | 在桌面端「[技能](https://help.aliyun.com/zh/qwenwork/skills-3)」导入 ZIP，在可访问本机 Python 和 TE 配置的任务中调用 `te-connect`。使用 Skill 自主上报；企业 HTTP Hook 不由本配置启用。 |
| Qoder `qoder` | 使用 [Qoder CLI](https://docs.qoder.com/cli/hooks-reference)，按提示信任项目。若 CLI 用了 `--config-dir DIR`，用 `te capture install --runtime qoder --config DIR/settings.json` 安装到同一目录，并通过 `te capture source-root --runtime qoder DIR/projects` 授权该记录目录。`DIR` 使用绝对路径。此适配器不覆盖 QoderWork。 |
| Hermes Agent `hermes-agent` | 在向导所用的同一个 `HERMES_HOME` 或 CLI profile 下执行 `hermes plugins enable teamevolver-default`（将 `default` 换成 TE profile 名），在授权项目开新 CLI 会话。不采 Gateway 或由另一 CLI 进程续开的历史会话。 |
| Pi Agent `pi-agent` | 使用当前 [Pi Agent](https://docs.pi.dev/latest/extensions)，重启或重载扩展。只采 `agent_settled` 时活动分支的已完成轮次。 |
| ZCode `zcode` | 使用 [ZCode 4.2.1](https://zcode.z.ai/cn/changelog) 或随包 Agent。TE 在 `~/.zcode/cli/config.json` 配置用户级 [Hook](https://zcode.z.ai/cn/docs/hooks)，开新会话后按原生轮次和工具 ID 关联问答与回执，不保留临时 transcript。 |
| Kimi Code `kimi-code` | 使用 [Kimi Code CLI 2.10.1](https://moonshotai.github.io/kimi-code/zh/release-notes/changelog.html) 的本地交互会话。TE 用 Python 3.11+ 在 `$KIMI_CODE_HOME/config.toml`（默认 `~/.kimi-code/config.toml`）加 `Stop` Hook，只读取与该轮对应的主 Agent 记录。未启用文件监听时需重载或重启。 |

后台采集用 `te capture recent` 查回执，再用 `te session status EXTERNAL_ID` 查归档状态。千问办公使用 `session report` 返回的回执。

### DeepSeek Harness

选择 DeepSeek Harness 并启用 `auto` 时同样使用上面的 Skill 自主上报，无需先配置专用 JSONL 根目录。客户端也会自动发现默认存储 `$DSH_HOME/sessions`（未设置时 `~/.dsh/sessions`）下的明文 `session*.jsonl`，跳过 `.zstd` 压缩与 SQLite 会话。如果你希望由 Harness 持久化文件自动扫描，同一个 Skill 包用 `te skills install-entrypoint --runtime deepseek-harness --dest PATH` 装到 Harness 的 Skill provider 所使用目录；自动扫描需要显式给 Harness 配置**新的**独立 JSONL 持久化根目录，使用 `@deepseek-ai/dsh-session-persistence-jsonl` 且 `compression: none`；保留既有配置和 Zstandard/SQLite 会话，不在原目录切编码。然后执行：

```bash
te capture source-root --runtime deepseek-harness /absolute/path/to/plain-session-root
te capture allow /absolute/path/to/project
te capture run
```

客户端只检查该专用根目录的近期 Session，执行相同项目授权与空闲检查。Codex/Claude Hook 兼容桥不能替代这个路径：它不会交付可读取的 Harness Session 路径。默认压缩或 SQLite 部署可以从 Harness 导出逻辑 `session.vN.jsonl`，用 `te session preview ... --runtime deepseek-harness --id ID --out PREVIEW` 导入，或者走标准 Session v2 文件导入。

## 4. 双机验收和日常操作

1. 在两台机器的授权项目中各完成一次真实任务。用 `te capture recent` 查看本地受理回执，`te session status EXTERNAL_ID` 核对中心是否分析归档。等待期间看 `te doctor` 的最近轮询和退避结果。相同任务重试不应重复受理，同一运行时 Session 的后续轮次不会增加独立 Session 门槛计数。
2. 在控制台或用 `te manage evolution preview` 核对证据与候选，不把受理或归档误认为进化通过。用 `te manage candidate show --id ID` 审阅来源、差异和候选修订。管理员可查看命令帮助并用独立登录操作；候选发布必须显式确认。
3. 发布后，在各机器执行 `te skills pull --runtime codex --name SKILL --preview`，再去掉 `--preview` 安装；Claude Code 换对应 runtime，Harness 指定目的目录。核对相同版本和 `tree_sha256`，在新 Agent 会话使用新版本。客户端不覆盖手写、本地修改或其他配置管理的 Skill；不会自动删除本机副本。

`te manage --help` 覆盖 Session、进化、候选、Skill 版本、数据集、回放、Memory、挖掘、任务、统计、MA 和设置的命名工作流。命令输出 JSON；`--preview` 只列调用目标和请求字段，不表示服务端验证通过；`--wait` 查询任务结果状态，仍需核对具体业务结果。服务部署、Schema、Root Key 和可信 Replay Adapter 源码由运维独立管理。跨运行时隔离 True Replay 不会随采集入口自动开启。
