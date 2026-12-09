# Production Deployment

Run the `api` and `worker` roles from the same release against the same PostgreSQL database. The API serves the console and integration endpoints (default port 52010). The Worker runs background jobs and serves health checks on port 52011 by default. Expose the API through HTTPS.

## 1. Prepare dependencies and settings

Prepare PostgreSQL 14+ with a schema owned by the application role, which must be `NOSUPERUSER NOBYPASSRLS`. See the [Quickstart database example](../getting-started/01-quickstart.md#2-initialize-postgresql).

Give both roles the same database connection, service Root Key and encryption key. Configure analysis models in the tenant console. Provide OpenViking if you use Memory, resources or knowledge mining. See [Configuration](./01-configuration.md) for common settings.

## 2. Install and apply the schema

Use a prebuilt image or install the delivered `app.tar` release offline in a Python 3.11 environment:

```bash
mkdir -p /app/deploy
tar -xf app.tar -C /app/deploy
python3.11 -m venv /opt/teamEvolver-venv
PYTHON_BIN=/opt/teamEvolver-venv/bin/python sh /app/deploy/install.sh
source /opt/teamEvolver-venv/bin/activate
```

Run the following in an application environment configured for the same database:

```bash
teamEvolver schema apply --dry-run
teamEvolver schema apply
teamEvolver schema status
```

## 3. Start and verify

With an image, put settings in `deploy/.env`. The repository's [Compose configuration](../../../compose.yaml) starts both roles from the image named in `TEAMEVOLVER_IMAGE`:

```bash
TEAMEVOLVER_IMAGE=teamevolver:YOUR_TAG docker compose up -d --no-build
docker compose ps
```

Alternatively, run `teamEvolver start --role api` and `teamEvolver start --role worker` separately under a process manager. Check `/readyz` for each role, then open the console through its public address and verify that a background job runs.

## Upgrades and backups

Back up PostgreSQL before upgrading and preserve its encryption key. If you use OpenViking, back up its knowledge data separately. Verify schema changes in staging, apply them, then replace the API and Worker instances in a rolling update. Roll back only to a release compatible with the current schema.
