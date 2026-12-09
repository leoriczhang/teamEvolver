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

## 升级与备份

升级前备份 PostgreSQL，保留配套加密密钥。若启用 OpenViking，另行备份其中的知识数据。先在预发核对 Schema 变更，应用后滚动替换 API 和 Worker。应用回退只能选择与当前 Schema 兼容的版本。
