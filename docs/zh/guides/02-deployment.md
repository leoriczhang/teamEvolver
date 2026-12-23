# 生产部署

使用同一版本启动 `api` 与 `worker`，共用 PostgreSQL。API 提供控制台和接入接口（默认 52010）；Worker 处理后台任务（健康检查默认 52011）。对外只需通过 HTTPS 提供 API。

## 1. 准备依赖与配置

准备 PostgreSQL 14+ 及由应用角色持有的 Schema，角色须为 `NOSUPERUSER NOBYPASSRLS`。数据库初始化示例见 [快速开始](../getting-started/01-quickstart.md#2-初始化-postgresql)。

给两个角色注入相同的数据库连接、服务 Root Key 和加密主密钥。模型可在租户控制台配置；使用 Memory、资源或知识挖掘时再提供 OpenViking。常用参数见 [配置](./01-configuration.md)。

## 2. 安装并应用 Schema

可以使用已构建的镜像，或在 Python 3.11 环境中离线安装已交付的 `app.tar`：

```bash
mkdir -p /app/deploy
tar -xf app.tar -C /app/deploy
python3.11 -m venv /opt/teamEvolver-venv
PYTHON_BIN=/opt/teamEvolver-venv/bin/python sh /app/deploy/install.sh
source /opt/teamEvolver-venv/bin/activate
```

在已配置相同数据库的应用环境里执行：

```bash
teamEvolver schema apply --dry-run
teamEvolver schema apply
teamEvolver schema status
```

## 3. 启动并验证

使用镜像时，把设置放到 `deploy/.env`，让仓库的 [Compose 配置](../../../compose.yaml) 从同一镜像启动两种角色。`TEAMEVOLVER_IMAGE` 指定实际镜像：

```bash
TEAMEVOLVER_IMAGE=teamevolver:YOUR_TAG docker compose up -d --no-build
docker compose ps
```

也可用进程管理器分别启动 `teamEvolver start --role api` 和 `teamEvolver start --role worker`。两种角色各自检查 `/readyz`；再通过对外地址打开控制台并确认后台任务实际执行。

如需分发 Agent 接入包，请用租户管理员账号在「设置 → 接入中心」实测一次「下载租户接入包」。官方发布的应用 wheel 含通用 `te-connect.zip`，由 API 在下载时加入当前租户的接入信息。若旧部署提示未安装 Skill 包，请升级到含该资源的发行版；也可先将通用 ZIP 放到 API 使用的 `teamEvolver` Python 包目录旁（源码部署时即仓库根目录），然后重试下载。

### 为 Agent 提供 HTTPS 入口

产品部署默认只对外暴露 API 的 `52010` 一个端口。内网可信环境可以直接使用 HTTP 单端口部署（不设置 `TEAMEVOLVER_API_TLS_*`）；浏览器会标注「不安全」，且远程 HTTP 不是安全上下文，前端会使用降级复制方式。需要浏览器受信或安全上下文时，在 API 进程同时设置 `TEAMEVOLVER_API_TLS_CERT_FILE` 与 `TEAMEVOLVER_API_TLS_KEY_FILE`，重启后 `52010` 直接提供 HTTPS。也可以用受信域名的 HTTPS 反向代理转发到只监听回环地址的 API；代理保留原始 Host 并设置 `X-Forwarded-Proto: https`。不要把 Worker 健康端口或 PostgreSQL 作为接入入口。

改用 HTTPS 后，原来的 `http://...:52010` 调用和健康探针必须同步切换为 HTTPS。直接用 IP 访问 HTTPS 时，证书的 SAN 必须包含该 IP；使用私有证书时，通过可信渠道把公开证书或 CA PEM 交给客户端，私钥只留在服务端。Worker 健康检查端口 `52011`（以及额外 Worker 的健康端口）仅用于内部探活，不承载控制台或业务接口。

在 API 进程设置 `TEAMEVOLVER_AGENT_HTTPS_URL` 为 Agent 可访问的 HTTPS 地址，例如 `https://te.example.com:52010`。这只在 `GET /api/agent-connect` 公布地址，不创建 TLS 监听、不返回证书或凭证；配置后重启 API。对于私有 HTTPS，管理员从部署端运行 `openssl x509 -in /path/to/server.crt -noout -fingerprint -sha256`，在可信渠道分享公开指纹，不用给每台客户端分发文件。受信证书不需要这一步。若公布的是另一主机，请通过可信渠道直接给用户 HTTPS 地址。最后从 Agent 实际运行的主机检查 `/readyz`。

只有在受信内网试用自签证书时，运维才可额外设置 `TEAMEVOLVER_AGENT_TRUST_ON_FIRST_USE=1`。它只为同主机内网 IP 提供首次人工确认，默认关闭；不能用来向公网用户分发自签证书。确认在用户的终端完成，证书仅保存到当前客户端配置，更换后不会自动信任。有冒充风险时使用受信 CA 或从可信渠道核对指纹。

控制台以明文展示可复制的接入信息（TE 地址、租户 ID、当前租户 Key）。若使用自签证书，部署方可把叶证书 SHA-256 指纹写入 `TEAMEVOLVER_AGENT_CERTIFICATE_SHA256`（冒号分隔或 64 位十六进制均可），证书更新时同步修改；用户信任的 HTTPS 控制台展示接入信息时会自动带上此指纹。HTTP 公开提示中的指纹不用于建立信任。

## 升级与备份

升级前备份 PostgreSQL，保留配套加密密钥。若启用 OpenViking，另行备份其中的知识数据。先在预发核对 Schema 变更，应用后滚动替换 API 和 Worker。应用回退只能选择与当前 Schema 兼容的版本。
