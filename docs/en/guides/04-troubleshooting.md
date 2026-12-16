# Troubleshooting

Select the correct tenant and note the affected Session, Candidate or job ID. An operation that returns `202` still needs a job status and output check.

## Startup and connections

| Symptom | What to check |
| --- | --- |
| Process is unavailable | Check `teamEvolver status` and `/healthz`. In production, check the API and Worker separately. |
| `/readyz` returns 503 | Check the database connection, application schema and `teamEvolver schema status`, and whether the instance is draining. |
| Console says `console assets are not built` | Build the console using the [Quickstart](../getting-started/01-quickstart.md) or use a release that bundles it. |
| A page or endpoint returns 401 / 403 | Check sign-in, selected tenant and permissions. The Agent data plane uses the tenant key; analysis models and MA use their own keys. |
| Session was collected but is not archived | Find the job in **Operations and Audit → Runtime Status**. Confirm the Worker is running and the tenant model test passes. Retry after addressing the reported error. |

## Evolution, Replay and publishing

| Symptom | What to check |
| --- | --- |
| The Session is archived but no Candidate appears | Check thresholds and the eligible count in **Evolution Settings → Run Policy**. See **Evolution Audit** for grouping and skip reasons. |
| Replay is inconclusive | Check the Candidate for missing materials, runtime access, working tools or Checklist evidence. See [Replay and Datasets](../concepts/04-true-replay.md). |
| The new version is not visible after publishing | Check whether publication succeeded. Verify each target MA member's bound version, or whether the custom Agent pulled again. Existing MA Sessions retain their previous configuration. |

Check the affected API or Worker logs first; with Compose use `docker compose logs`. Record the error time, job ID and request ID from the response.

Under **Operations and Audit → Execution Logs**, filter by task ID and check the source label. `ma_connection_busy` means the Worker is waiting for a local exclusive lease on the same connection. That wait sends no MA request and does not consume an execution attempt; it does not indicate a cloud rate limit. Only an observed HTTP `429` from an MA request is marked as MA service rate limiting. The logs distinguish local Judge queueing, invalid model output, and an HTTP error from the model endpoint. Older records and timeouts without response evidence may have no confirmed source.

Console task diagnostics are written in bounded batches off the Worker execution path. If the database cannot keep up, some diagnostic entries may appear late or only in the service log. Job state and audit records are not buffered this way.

Worker events include `ready_to_claim_ms` (from scheduled eligibility to claim, including capacity or lease contention) and `attempt_elapsed_ms`. For profiling, enable `DEBUG` service logging to capture `model.attempt_timing`: model admission wait, executor wait, and request execution time (SDK work included). Admission failures have no request execution time.

When a Worker observes cancellation at a cooperative checkpoint, it records the job as cancelled without treating it as a failure or retrying it. A Worker that has lost its lease cannot write the job result; a later Worker can take over. Cancellation does not undo external actions that already took effect.
