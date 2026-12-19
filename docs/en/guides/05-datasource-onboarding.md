# Connect an External Data Source

If Sessions already live in Doris or Langfuse, connect a data source Adapter to collect them on a schedule. Use [MA Integration](../agent-integrations/02-managed-agents.md) for ModelArk, or [Protocol v2](../agent-integrations/01-protocol-v2.md) for Agents that can report directly.

## Bind and verify

1. Configure and test the analysis model in the target tenant. Have an operator provide the upstream credentials to the Worker. Langfuse pulls use `LANGFUSE_PULL_*`, separate from the settings for sending TE traces to Langfuse. See the [environment template](../../../.env.example).
2. In **Settings → Integration Center → Data Source Pull**, select and bind a saved Adapter version. For a first connection, start with the [Doris template](../../../session_ingestion/adapters/example-doris.py) or [Langfuse template](../../../session_ingestion/adapters/example-langfuse.py). Fill in upstream connection settings and enable the Adapter in `SOURCE`, then save the version using the table below.
3. Test the connection, then preview a short time window. Verify Sessions, users, tool calls and Skills before pulling.
4. Wait for the Worker and confirm archived Sessions under **Evolution → Sessions**. Then optionally set the daily pull time and timezone on the data source page.

## Run the workflow by API

Select the target tenant using the [management API authentication rules](../api/05-operations.md#authentication-and-job-receipts). Reading, saving or testing **draft Python source** requires the service Root Key. A tenant administrator can bind and run a saved Adapter.

| Step | Request | Input and confirmation |
| --- | --- | --- |
| Inspect current state | `GET /api/datasource` | Check `available` and the bound `file` and `revision`. Skip source preparation if the desired version is already saved. |
| Prepare source | `GET /api/datasource/code?file=example-doris.py`; optional `POST /api/datasource/code/test` | GET reads the latest saved source and revision. Draft tests take `file`, `code` and `mode`. `validate` checks structure synchronously; `health`, `preview` and `session` return jobs. For `preview` use `filters` / `max_sessions`; for `session` use `session_id`. Draft tests leave the binding unchanged. |
| Save a version | `PUT /api/datasource/code` | Send `file`, `code` and `expected_revision` (`0` on the first save); use the returned `revision`. On `409`, read the current version again. |
| Bind the version | `PUT /api/datasource` | Send `{"file":"example-doris.py","revision":1}`, replacing the revision with the value from the previous step. Omit `revision` to select the latest; use `{"file":""}` to unbind. Read back the binding. |
| Test the bound version | `POST /api/datasource/test` | No request body. After the job succeeds, verify `result.health.ok`. |
| Preview | `POST /api/datasource/sessions` | Example: `{"filters":{"from_timestamp":"2026-12-01T09:00:00+08:00","to_timestamp":"2026-12-01T10:00:00+08:00"},"max_sessions":20}`. The limit is 1–1000. Inspect `result.sessions`; preview does not archive them. Filters depend on the bound Adapter. |
| Pull | `POST /api/datasource/pull` | Reuse the verified window, for example `{"from_timestamp":"2026-12-01T09:00:00+08:00","to_timestamp":"2026-12-01T10:00:00+08:00"}`. Other criteria go in `filters`. Do not send `max_sessions`; the preview limit does not cap a pull. |
| Save a schedule (optional) | `GET /api/datasource/schedule` → `PUT /api/datasource/schedule` | Example: `{"enabled":true,"time":"02:00","timezone":"Asia/Shanghai","window":"previous_day"}`. Pulls the previous calendar day in the selected time zone. Read back `schedule` after saving. |
| Run the schedule now (optional) | `POST /api/datasource/schedule/run` | No request body. Pulls the previous calendar day immediately using that rule. Use the normal pull endpoint for an arbitrary range. |

For background jobs, follow the returned `status_url`. On `succeeded`, get the business result from `GET /api/datasource/jobs/{job_id}/result`. **A successful pull only confirms that the data source job finished.** Find the archive with `GET /api/sessions/page` and use `GET /api/sessions/{session_id}/stages` to check analysis. Use the TE archive ID here.

## Command line

`teamEvolver datasource --help` lists `status`, `bind`, `test`, `list` and `pull`. Select the tenant with `--tenant`. Asynchronous tests, previews and pulls return a job ID. Read results with `GET /api/datasource/jobs/{job_id}/result`.
