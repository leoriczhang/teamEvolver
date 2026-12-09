# 快速开始

在本机启动 teamEvolver 控制台和 Worker。需要 Python 3.11、PostgreSQL 14+；从源码构建控制台还需要 Node.js 20+ 和 npm。打开控制台不需要模型 Key 或 OpenViking；分析会话前配置模型，使用 Memory、资源或知识挖掘时再连接 OpenViking。

## 1. 安装并准备控制台

在仓库根目录执行。已有带控制台的发布包可按 [部署指南](../guides/02-deployment.md) 安装，跳过源码构建。

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
python -m pip install --no-deps -e .
npm --prefix web-ui ci
npm --prefix web-ui run build
```

## 2. 初始化 PostgreSQL

由数据库管理员创建数据库和应用 Schema。示例中的密码请替换；已有数据库可复用已有 Schema，确保应用角色是该 Schema 的所有者。

```sql
CREATE ROLE te_app LOGIN PASSWORD 'replace-me' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE teamevolver OWNER te_app;
```

连接新建的 `teamevolver` 数据库，再执行：

```sql
CREATE SCHEMA teamevolver AUTHORIZATION te_app;
```

在同一个终端设置连接和密钥。服务 Root Key 用于管理 API；加密主密钥用于保存凭证，重启时应继续使用原值。

```bash
export TEAMEVOLVER_PG_DSN='postgresql://te_app:replace-me@127.0.0.1:5432/teamevolver'
export TEAMEVOLVER_ROOT_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export TEAMEVOLVER_SECRET_MASTER_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
teamEvolver schema apply
```

## 3. 启动并登录

```bash
export TEAMEVOLVER_ENV=local
export TEAMEVOLVER_API_HOST=127.0.0.1
teamEvolver start --role all
```

在另一个终端访问 `http://127.0.0.1:52010/readyz`，HTTP 200 表示服务就绪。浏览器打开 `http://127.0.0.1:52010/`，按页面提示设置首个管理员的账号和密码。前台进程按 `Ctrl+C` 停止。

## 4. 接入第一条真实会话

1. 在「平台管理 → 租户管理」创建或选择租户，切换到该租户。
2. 在「设置 → 进化设置 → 进化模型」保存并测试分析模型，再接入数据。首次接入 MA 时也可直接在「会话接入」完成模型测试。
3. 使用方舟的团队走 [MA Skill 进化示例](./02-for-humans-ma-first-evolution.md)；自有 Agent 走 [Session 上报](../api/01-session-ingest.md)；已有外部日志系统走 [数据源接入](../guides/05-datasource-onboarding.md)。
4. 在「进化 → 会话」确认真实会话已分析并归档，随后按 [进化与发布](../concepts/02-evolution-loop.md) 查看候选。
