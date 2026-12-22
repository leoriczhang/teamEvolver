# Configure teamEvolver

## Startup settings

The API and Worker read environment variables at startup. `TEAMEVOLVER_CONFIG_FILE` can point to a read-only YAML file. Environment variables take precedence. Restart the affected service after a change and use `teamEvolver config show` to inspect redacted settings.

| Setting | Purpose |
| --- | --- |
| `TEAMEVOLVER_PG_DSN`, `TEAMEVOLVER_PG_SCHEMA` | PostgreSQL connection and application schema, which defaults to `teamevolver`. See the [environment template](../../../.env.example). |
| `TEAMEVOLVER_ENV`, `TEAMEVOLVER_ROLE` | Deployment environment and runtime role; `all` is available only in `local`. |
| `TEAMEVOLVER_API_HOST`, `TEAMEVOLVER_API_PORT` | API bind address and port; default `0.0.0.0:52010`. |
| `TEAMEVOLVER_API_TLS_CERT_FILE`, `TEAMEVOLVER_API_TLS_KEY_FILE` | Set both to serve HTTPS directly on the API port (HTTP is not served); paths to certificate and private key files. |
| `TEAMEVOLVER_ROOT_API_KEY`, `TEAMEVOLVER_SECRET_MASTER_KEY` | The first authenticates service management calls. The second encrypts saved credentials and falls back to the Root Key if unset. |
| `TEAMEVOLVER_LLM_BASE_URL`, `TEAMEVOLVER_LLM_MODEL`, `TEAMEVOLVER_LLM_API_KEY` | Service defaults for the analysis model. Tenants can override them. |
| `TEAMEVOLVER_OV_ENDPOINT`, `TEAMEVOLVER_OV_API_KEY` | OpenViking endpoint and Root Key when using its features. |
| `TEAMEVOLVER_SELF_REGISTRATION_ENABLED` | Controls self-registration in the console. Set it to match your access policy. |

## Console settings

- Use **Integration Center** for MA, data sources, and Runtime push. The first MA setup tests the model, discovers resources, and optionally enables automatic evolution on the same page.
- Use **Evolution Settings** for run policy, the pipeline, stage models, Replay, and publication. Automatic evolution, validation, and publication are separate settings.
- Use **Tenants and Users** to manage members and optional execution capacity. TE imposes no per-tenant quota on concurrent sessions or daily evolutions. Platform administrators can also manage platform accounts and tenants.

Under **Tenants and Users → Tenant execution limits**, optionally set `llm_rpm` and `llm_tpm`. Each is a rolling 60-second budget for each model, endpoint, and credential combination within one tenant Worker process. Leaving a field blank applies no additional rate limit. TPM uses an estimate of text input plus the declared maximum output; media tokens are not included, so this is not the provider quota. An HTTP 429 pauses subsequent requests to the same combination according to `Retry-After`, without delaying other eligible models. Provider quotas shared by tenants or processes still need upstream enforcement or a shared limiter.

Keep the encryption key when deploying or restoring data. Saved credentials cannot be decrypted with a changed key. Give the tenant key only to the corresponding Agent; model and service Root Keys serve different purposes.

## Frequently asked questions

### How do the three experience distillation modes differ?

Select the target tenant, then open **Settings → Evolution Settings → Run Policy**. Choose an experience distillation trigger mode and save the run policy.

| Mode | When distillation starts |
| --- | --- |
| Follow automatic evolution (default) | While **Automatic Skill Evolution** is on, the background scheduler checks archived Sessions on the distillation schedule. Turning off automatic evolution stops new automatic distillation runs. Distillation does not wait for a full evolution run to finish or use its interval. |
| Manual only | The background scheduler does not start distillation. Open **Agent Context → Experience Library → Distill from Historical Sessions**, choose the target Skill and Sessions, and start a run. |
| Independent schedule | The background scheduler checks archived Sessions on the distillation schedule even if **Automatic Skill Evolution** is off. It starts a run only if eligible Sessions are available. |

Both automatic modes use the experience distillation interval and start a run only when eligible archived Sessions are available. To keep collecting experience while starting full evolution runs manually, turn off **Automatic Skill Evolution** and choose **Independent schedule**.

TE adds useful notes to the target Skill's pending Candidate. Validation and publication follow their own policies.
