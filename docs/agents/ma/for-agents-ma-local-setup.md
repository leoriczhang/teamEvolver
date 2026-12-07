# 给 Agent：从源码启动 MA 场景的本地控制台

> **先选租户，再分别确认分析模型和 MA 在火山方舟还是 BytePlus。模型实测通过后才创建 MA 连接。** 只启动 UI 不需要平台 Key 或 OpenViking。数据库密码、服务 Root Key 和加密主密钥由部署 Agent 在本机生成。

适用于 Linux 本地开发机，下面的命令从仓库根目录用 Bash 执行。需要 Python 3.11（含 venv）、Node.js 22.12+、npm、curl，以及本机可用的 Docker Engine。Docker 只运行 PostgreSQL。此手册不部署生产服务。

## 1. 安装和构建

```bash
set -euo pipefail
bash scripts/install_teamEvolver.sh --python python3.11
npm --prefix web-ui ci
npm --prefix web-ui run build
test -s teamEvolver/web/dist/index.html
```

## 2. 准备本机密钥和 PostgreSQL

以下示例为本实例保留容器 `te-ma-local-pg`、卷 `te-ma-local-pgdata` 和回环端口 55432。首次运行前确认这些名称、端口及 UI 端口 52010 空闲。重启已有实例时复用原容器、卷和密钥文件，不覆盖或删除其他部署的数据。各段命令在同一 Bash 中执行；新终端先重新加载 `local.env`。

```bash
umask 077
state="${XDG_STATE_HOME:-$HOME/.local/state}/te-ma-local"
mkdir -p "$state"
if [[ ! -e "$state/local.env" ]]; then
  python3.11 - "$state/local.env" <<'PY'
import secrets, sys
with open(sys.argv[1], "x") as out:
    for name in ("POSTGRES_PASSWORD", "TE_APP_PASSWORD", "TEAMEVOLVER_ROOT_API_KEY", "TEAMEVOLVER_SECRET_MASTER_KEY"):
        print(f"export {name}={secrets.token_hex(32)}", file=out)
PY
fi
source "$state/local.env"
```

已有专用 PostgreSQL 时，导出其 `TEAMEVOLVER_PG_DSN`，确认 `teamevolver` Schema 归属应用角色（非 SUPERUSER、非 BYPASSRLS），直接进入第 3 步。否则执行：

```bash
if ! docker container inspect te-ma-local-pg >/dev/null 2>&1; then
  docker run -d --name te-ma-local-pg -e POSTGRES_PASSWORD \
    -p 127.0.0.1:55432:5432 -v te-ma-local-pgdata:/var/lib/postgresql/data postgres:17
else
  docker start te-ma-local-pg
fi
for i in {1..45}; do
  docker exec te-ma-local-pg pg_isready -h 127.0.0.1 -U postgres >/dev/null && break
  sleep 1
done
docker exec -i -e TE_APP_PASSWORD te-ma-local-pg psql -X -U postgres -v ON_ERROR_STOP=1 <<'SQL'
\getenv app_password TE_APP_PASSWORD
SELECT format('CREATE ROLE te_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD %L', :'app_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname='te_app') \gexec
SELECT 'CREATE DATABASE teamevolver OWNER te_app'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname='teamevolver') \gexec
\connect teamevolver
CREATE SCHEMA IF NOT EXISTS teamevolver AUTHORIZATION te_app;
SQL
export TEAMEVOLVER_PG_DSN="postgresql://te_app:${TE_APP_PASSWORD}@127.0.0.1:55432/teamevolver"
unset POSTGRES_PASSWORD TE_APP_PASSWORD
```

## 3. 启动并验收 UI

先运行 `.venv/bin/python -c 'import sqlite3'` 检查标准库。在 IDE 终端若出现 `undefined symbol: sqlite3_deserialize`，可用 `env -u LD_LIBRARY_PATH .venv/bin/python -c 'import sqlite3'` 验证是否误加载了 IDE 自带的库；若验证通过，在执行本节的 Bash 中 `unset LD_LIBRARY_PATH` 后继续。

```bash
export TEAMEVOLVER_ENV=local TEAMEVOLVER_API_HOST=127.0.0.1
.venv/bin/teamEvolver schema apply
.venv/bin/teamEvolver schema apply --dry-run
.venv/bin/teamEvolver start --role all --port 52010 --daemon --log-file "$state/server.log"
url=http://127.0.0.1:52010
curl -fsS --retry 20 --retry-connrefused --retry-delay 1 "$url/readyz"
curl -fsS "$url/" | grep -F 'id="root"'
asset=$(python3.11 -c 'import pathlib,re; print(re.search(r"<script[^>]+src=\"([^\"]+)\"", pathlib.Path("teamEvolver/web/dist/index.html").read_text())[1])')
curl -fsS "$url$asset" -o /dev/null
curl -fsS "$url/api/auth/status" | python3.11 -c 'import json,sys; print("需要初始化管理员" if json.load(sys.stdin)["needs_setup"] else "已有管理员，请登录")'
```

第二个迁移命令应报告 `no pending versions`。就绪探针、首页、前端 JS 和登录状态接口都成功后，把 `http://127.0.0.1:52010/` 交给用户。首次访问按页面提示创建管理员（密码至少 12 位）。远程开发机需转发 52010 到用户本机。启动失败查看 `$state/server.log`；只有健康探针成功、首页缺失时，先检查前端构建产物。

## 4. 按需接入已有 MA

**先向用户说明首次进化会参考哪些会话。** 默认建议取目标 Skill 最近 5 个实际存在的版本（含最新版，不足 5 个取全部），且会话业务时间不早于七天前零点。明确展示起点和时区；确认后保留这个具体起点，不在用户不知情时向前滚动。按“实际用过”判断，不计仅挂载或版本未知的会话。首次接入尚无数据时说明数量待查，不把未知说成零。请问「这两个范围合适吗？版本数和起点都可以改。」收到明确答复后再采用。

已有归档时，用只读预览给出实际数字。沿用管理身份，参数取当前租户、连接和用户指定的 Skill：

```bash
.venv/bin/python scripts/preview_ma_evidence.py --tenant "$MA_TENANT_ID" \
  --connection "$MA_CONNECTION_ID" --skill "$MA_SKILL_NAME"
```

调整用 `--recent-versions N`、`--since <带时区的 ISO 时间>`。预览列出范围匹配数（含已处理的正式 Session），不写配置。用户明确确认后，在同一命令中传回预览的确切 `--since` 并追加 `--confirm <skill_id> <最低版本>`；若版本或身份已变化，重新预览。保存的是固定的时间和版本下限，后续新版本也符合。脚本保留其他 Skill 的设置，不提交进化任务。自动模式下，调度器在下次检查时使用新范围。

实际配置通过 `GET/PUT /api/skill-evolution/settings` 的 `evolve.ma_evidence_ranges` 持久化。直接调用时先读 `revision`，保留数组中其他规则，按 `(connection_id, skill_id)` 更新目标项；409 时重新读取和核对。未确认范围的旧连接维持原行为。已确认后，普通「立即进化」与自动进化都由 Worker 按受理时的范围筛选；不再需要为了覆盖首次发现时间而使用 `reprocess`。

按 API 逐步操作时，使用 [MA 自进化：核心 API 与策略清单](./for-agents-ma-evolution-api.md) 核对每一步的输入、返回 ID 和完成标志。

**先确定租户，再配置模型、创建 MA 连接。** `tenant_token` 是 teamEvolver 签发的租户数据面 Key（`tevt_` 开头）。三个名称指同一个值：租户 API 返回 `agent_token`，通用脚本读取 `MA_TENANT_KEY`，MA 连接请求体写 `tenant_token`。

分别问用户：「分析模型用火山方舟还是 BytePlus？MA 在火山方舟还是 BytePlus？」两项可以不同。未确认的平台先不配置；已有配置先展示地址。按每项回答分别填模型 `base_url` 和 MA `ma_base_url`，凭证也分别取对应账号有权限的 Key。

| 用户选择 | 默认 Base URL | MA 的 `provider` |
|---|---|---|
| 火山方舟（北京） | `https://ark.cn-beijing.volces.com/api/v3` | `volcengine-managed-agents` |
| BytePlus（新加坡） | `https://ark.ap-southeast.bytepluses.com/api/v3` | `byteplus-managed-agents` |

用户有其他区域或网关时使用其确认的地址。脚本接入同样要按答案更新私有模板中的 `connection.provider` 和 `connection.ma_base_url`，不要照抄示例的北京地址。BytePlus 官方参考：[MA Session](https://docs.byteplus.com/zh-CN/docs/ModelArk/2553723)、[模型调用](https://docs.byteplus.com/api/docs/ModelArk/1330626)。

| 从哪里开始 | 部署 Agent 的操作 | 下一步用哪个值 |
| --- | --- | --- |
| 没有客户租户 | 平台管理员调用 `POST /api/tenants`，例如 `{"account_id":"acme","display_name":"示例团队"}`。 | 用响应中的 `tenant.tenant_id` 选定租户，用同一响应中的 `agent_token` 作为 `tenant_token`。通用脚本创建新租户时自动传递这个值。 |
| 已有客户租户 | 有权限的管理员调用 `GET /api/tenants/{tenant_id}/token`。 | 若 `available: true`，复用返回的 `agent_token`；若旧 Key 未留存，用原先保存的 Key。不要为新增连接自动轮换正在使用的 Key。 |

**创建连接前先验证分析模型。** 后续请求均带 `X-Tenant-Id: <上一步的租户 ID>`。读 `GET /api/model-settings`，用返回的 `revision` 保存模型 ID、Base URL 和模型 Key（`PUT /api/model-settings`）。已有配置可直接验证：`POST /api/model-settings/test` 提交 `{}`，轮询返回的 `status_url`，直到 `status` 为 `succeeded`。失败、超时或仍在排队时，不创建连接。MA 接通后 Worker 会自动采集并分析历史 Session，即使进化策略是手动。

**接入前提醒用户可以设置 Session 分析并发。** 先读取目标租户当前值，告诉用户「现在最多同时分析几条会话，其余会排队」，并询问是否要调整。新租户默认是 2，可设 1–32；接入后也能调整。租户管理员在「成员与接入 → 租户执行容量」修改「Session 分析」，点击「保存执行容量」。约 5 秒后，Worker 会按新上限领取排队任务，无需重启或重新提交。同一页面的「模型并发」单独限制本租户同时执行的模型请求数，默认 8，可设 1–16。调整 Session 分析并发不会自动修改模型并发。

由 Agent 代办时，读 `GET /api/tenants/{tenant_id}/runtime-config`，取 `config.analysis_concurrency` 和 `revision`。用户指定新值后，向同一路径 `PUT`，例如从 2 调到 8 只提交 `{"expected_revision": <刚读到的 revision>, "config": {"analysis_concurrency": 8}}`。保存后再 GET 核对；未要求调整时保留原值。

模型测试通过后，以管理员身份调用 `POST /api/ma/connections`：请求体 `tenant_token` 填同一租户的 Key，`ma_api_key` 填有权访问所选平台入口 Agent 的 Key。

**交付 UI 时，请直接告诉用户：**「启动控制台不用填 Key。先选目标租户，在『设置与接入 → 模型配置』选分析模型的平台、保存并测试。看到测试成功后，再到『MA 接入』选 MA 的平台，填入口 Agent ID 和对应平台的 MA Key。『当前租户 Key』由 teamEvolver 提供。不要把 Key 发到聊天里。」

如果用户选择脚本接入，请让用户把所选 MA 平台的 Key 作为 `MA_API_KEY` 写入私有环境文件（例如 `~/.arkagent/config.env`，权限 `600`），调用接入脚本时用 `--env-file "$HOME/.arkagent/config.env"` 指定。脚本不会自动读取这个路径。其余接入参数见下方手册。

1. 只要求启动 UI：到此完成，无需索要 Key。要求同时接入 MA：从用户指定的部署配置读取入口 Agent ID；若无法唯一确定，交付 UI 后请用户选定。不要用 Key 猜目标，也不要把 Key 写进仓库、命令历史或交付消息。
2. 在已通过模型测试的租户打开「设置与接入 → MA 接入」。选择 MA 平台、核对地址，填连接名称、入口 Agent ID 和该平台的 MA Key；当前租户 Key 由表单读取。Environment ID 可留空，后续从业务 Session 识别。
3. 点击「保存并发现资源」，等连接显示「运行正常」（`ready`），核对入口及发现的成员。仅保存成功或拿到任务 ID 不能算接入成功。模型分析另需可用的模型 ID 和调用权限；本次 UI/MA 验收不包含分析、OV 归档或 True Replay。

**由部署 Agent 代办时：**先完成上面的租户创建和模型测试，再使用接入脚本。脚本自身不会等待模型测试成功才创建连接。在私有配置目录复制 `examples/managed-agents/generic.json` 为 `ma-validated.json`，移除 `model` 段以保留已验证的配置。准备同一租户的 `MA_TENANT_ID`、`MA_TENANT_KEY`，以及 `MA_CONNECTION_ID`、`MA_ENTRY_AGENT_ID` 和 `MA_API_KEY`。不指定环境或默认用户时，从副本移除 `environment_id`、`default_user_id`。沿用部署时生成的服务 Root Key。

```bash
spec="$HOME/.arkagent/ma-validated.json"  # 上一步准备的私有模板副本
ma=(.venv/bin/python scripts/connect_managed_agent.py)
args=(--config "$spec" --env-file "$HOME/.arkagent/config.env")
"${ma[@]}" plan "${args[@]}"
"${ma[@]}" apply "${args[@]}"
"${ma[@]}" status "${args[@]}"
```

`plan` 只预览。**在 `apply` 前核对私有模板的 `skills` 段**：通用示例设置自动进化、最少 2 个会话、最少 1 位用户、手动评估、人工发布，与新租户默认值不同。用户未要求改策略时，从私有副本移除 `skills` 段，保留租户现值；不要等自动进化开启后才问用户。任务尚在运行时稍后再查 `status`，不用重复 `apply`。

### 第一次进化前：报当前值、预览一轮，再按用户决定执行

1. **先读。** 用目标租户的管理身份和 `X-Tenant-Id` 请求 `GET /api/skill-evolution/settings`，读取 `revision`、`evolve`、`validation`。按下表报**该租户实值**；表中的默认值只用于解释。已有策略不要用新租户默认值覆盖。

   | 问用户什么 | 字段与取值 |
   |---|---|
   | 哪个连接、哪个 Skill、哪些版本和业务时间可作为证据？ | `evolve.ma_evidence_ranges`。按本节的范围预览给出版本下限、时间起点及其时区。最近 5 版加七天前零点是首次建议，不是已保存规则。 |
   | 同一条做法至少要几个独立会话、几位可识别用户支持？ | `evolve.min_group_sessions`、`evolve.min_group_users`，新租户均为 2，接口均允许 1–100。单条跨会话做法至少要 `max(2, min_group_sessions)` 个独立来源；标记跨用户至少要 `max(2, min_group_users)` 位已知用户。全部身份未知的独立 MA 来源只能标记为跨会话。达到门槛仍需提案判断是否值得改。 |
   | 这轮最多取多少？要不要自动跑下一轮？ | `evolve.evolution_max_sessions` 默认 100，Worker 实际限制 1–200。`evolve.evolution_trigger_mode` 默认 `manual`；`automatic` 下 `evolve.evolution_interval_seconds` 默认 600 秒，可设 60–604800 秒。间隔到达仍须满足调度条件。 |
   | 有候选以后，自动提交评估吗？评估后自动发布吗？ | `validation.auto_evaluate` 默认 `false`；`validation.publish_mode` 默认 `manual`，也可设 `automatic`。分别确认；自动提交评估不代表已经运行 True Replay。 |

2. **再改。** 用户要求调整时，只提交已确认的字段。例如把证据门槛提高到 3 个独立会话，向同一路径 `PUT`：`{"revision": <刚读取的 revision>, "evolve": {"min_group_sessions": 3}}`。写后再 GET 核对；409 时重读。切换自动模式前说明调度器后续可能自行启动。仅要求查看则不写。
3. **最后报数。** `GET /api/skill-evolution/preview`，报出当前待处理 `eligible`、每轮上限 `limit`、本轮预计 `batch` 和预计剩余 `remaining`。这是本轮任务输入的预览，不是某个 Skill 的范围匹配数，也不是预计候选数。若 `active_job_id` 非空，先看已有任务，完成后重新预览。用户只确认配置或范围时不触发；明确要跑一轮后才 `POST /api/skill-evolution/trigger`。手动模式有剩余，告知用户可再跑一轮。

## 5. 把可用环境交给客户

客户要体验进化时，在「设置与接入 → 模型配置」确认本租户的模型 ID、Base URL 和凭证，运行模型测试并查看结果。MA 发现成功不能代替模型测试。首次体验使用人工发布；不要用客户的线上 Skill 试发布来验收部署。

交付时给出 **控制台地址、租户、入口 Agent、MA 连接状态、模型测试结果**，附上[给客户的首次自进化指南](../../zh/getting-started/04-for-humans-ma-first-evolution.md)。有历史 Session 时，可再指出一条已采集任务供客户核对；没有则请客户在方舟完成第一项真实任务。不回显凭证；尚未验证的项目注明「待验证」。

## 6. 停止与再次启动

在运行实例的同一系统用户下执行 `.venv/bin/teamEvolver stop`，再执行 `docker stop te-ma-local-pg`。下次从第 2 步开始，保留密钥文件和数据库卷。如果服务已在运行，先核验原实例，避免重复启动。
