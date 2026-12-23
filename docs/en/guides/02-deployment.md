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

To distribute Agent onboarding packages, sign in as a tenant administrator and test **Download tenant package** in the Integration Center. The application wheel in an official release includes the generic `te-connect.zip`; the API adds the selected tenant's connection information on download. If an older deployment reports a missing package, upgrade to a release that includes the asset, or place the generic ZIP beside the `teamEvolver` Python package directory used by the API (the repository root in a source deployment) and retry.

### Expose HTTPS for Agents

The default product deployment exposes only the API port `52010`. A trusted internal network can run HTTP-only on that single port (do not set `TEAMEVOLVER_API_TLS_*`); browsers mark it insecure and remote HTTP is not a secure context, so the console falls back for clipboard copy. For browser-trusted TLS or a secure context, set both `TEAMEVOLVER_API_TLS_CERT_FILE` and `TEAMEVOLVER_API_TLS_KEY_FILE` in the API process, then restart; `52010` then serves HTTPS directly. Alternatively, use an HTTPS reverse proxy on a trusted hostname and forward to an API bound to loopback, preserving the original Host and setting `X-Forwarded-Proto: https`. Do not expose Worker health or PostgreSQL as Agent endpoints.

After switching to HTTPS, existing `http://...:52010` clients and health probes must switch to HTTPS as well. For an IP-based HTTPS URL, the certificate must identify that IP in its SAN. If using private TLS, share the public certificate or CA PEM over a trusted channel and keep the private key on the server. Worker health ports such as `52011` (and extra Worker health ports) are internal probes only, not console or business endpoints.

Set `TEAMEVOLVER_AGENT_HTTPS_URL` in the API process to the HTTPS address reachable by Agents, for example `https://te.example.com:52010`, then restart the API. This advertises the address through `GET /api/agent-connect`; it does not create a TLS listener or return certificates or credentials. For private HTTPS, the operator can run `openssl x509 -in /path/to/server.crt -noout -fingerprint -sha256` on the deployment host and share the public fingerprint by a trusted channel, without distributing PEM files. Normally trusted HTTPS needs no fingerprint. If the HTTPS endpoint uses a different host, give users that URL directly by a trusted channel. Finally, verify `/readyz` from the Agent execution host.

For trials with self-signed TLS on a trusted private network only, an operator may also set `TEAMEVOLVER_AGENT_TRUST_ON_FIRST_USE=1`. It is off by default and offers human confirmation only for same-host private IP addresses, not a way to distribute self-signed certificates to public users. Confirmation happens in the user's terminal, the certificate is saved only to the current client profile, and replacements are not trusted automatically. Where impersonation is a concern, use a trusted CA or verify the fingerprint over a trusted channel.

The console shows plaintext connection information (TE address, tenant ID, and current tenant Key) with copy controls. For self-signed HTTPS, set the leaf certificate SHA-256 fingerprint in `TEAMEVOLVER_AGENT_CERTIFICATE_SHA256` (colon-separated or 64 hexadecimal characters) and update it when rotating the certificate. Connection information shown in the trusted HTTPS console includes this fingerprint. An HTTP discovery hint does not establish trust in a fingerprint.

## Upgrades and backups

Back up PostgreSQL before upgrading and preserve its encryption key. If you use OpenViking, back up its knowledge data separately. Verify schema changes in staging, apply them, then replace the API and Worker instances in a rolling update. Roll back only to a release compatible with the current schema.
