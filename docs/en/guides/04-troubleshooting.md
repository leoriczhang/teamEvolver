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
