# Quickstart

Start the teamEvolver console and Worker locally. You need Python 3.11 and PostgreSQL 14+, plus Node.js 20+ and npm to build the console from source. The console opens without a model key or OpenViking. Configure a model before analyzing Sessions, and connect OpenViking for Memory, resources or knowledge mining.

## 1. Install and prepare the console

Run these commands from the repository root. If you have a release with the console bundled, use the [deployment guide](../guides/02-deployment.md) to install it and skip the source build.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
python -m pip install --no-deps -e .
npm --prefix web-ui ci
npm --prefix web-ui run build
```

## 2. Initialize PostgreSQL

Have a database administrator create the database and application schema. Replace the sample password. If reusing a database and schema, make sure the application role owns the schema.

```sql
CREATE ROLE te_app LOGIN PASSWORD 'replace-me' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE teamevolver OWNER te_app;
```

Connect to the new `teamevolver` database, then run:

```sql
CREATE SCHEMA teamevolver AUTHORIZATION te_app;
```

Set the connection and keys in the same terminal. The service Root Key is used for management API calls. Keep the same encryption key across restarts so stored credentials remain readable.

```bash
export TEAMEVOLVER_PG_DSN='postgresql://te_app:replace-me@127.0.0.1:5432/teamevolver'
export TEAMEVOLVER_ROOT_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export TEAMEVOLVER_SECRET_MASTER_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
teamEvolver schema apply
```

## 3. Start and sign in

```bash
export TEAMEVOLVER_ENV=local
export TEAMEVOLVER_API_HOST=127.0.0.1
teamEvolver start --role all
```

From another terminal, check `http://127.0.0.1:52010/readyz` for HTTP 200. Open `http://127.0.0.1:52010/` in a browser and set the first administrator's username and password. Press `Ctrl+C` to stop the foreground process.

## 4. Connect your first real Session

1. In **Platform Administration → Tenants**, create or select a tenant, then switch to it.
2. In **Settings → Evolution Settings → Evolution Models**, save and successfully test the analysis model before connecting data. For the first MA connection, you can also test the model directly in **Integration Center**.
3. Follow the [MA Skill evolution walkthrough](./02-for-humans-ma-first-evolution.md) for ModelArk, [Session ingestion](../api/01-session-ingest.md) for a custom Agent, or [Data Sources](../guides/05-datasource-onboarding.md) for an existing logging system.
4. In **Evolution → Sessions**, confirm the Session was analyzed and archived, then follow [Evolution and Publishing](../concepts/02-evolution-loop.md) to inspect Candidates.
