# Prompt Studio Guide

Prompt Studio provides the "Skills Self-Evolution" and "Prompt Self-Evolution" pages under "Evolution Pipeline". It shows each pipeline, edits the system prompt and model parameters of each LLM stage, and tests stage output against real Sessions. All stage settings are stored per tenant in the `skills` module configuration. The Worker uses the configuration revision pinned when a task was accepted.

Code entry points: `team_skills/api/prompts.py:create_router` (API), `team_skills/evolution/prompt_studio.py` (stage catalog and prompt resolution), `team_skills/evolution/prompt_test.py` (stage tests), `web-ui/src/features/skills/PromptStudioView.tsx` (page).

## Pipeline

```text
ingest → analyze_session → group
                           ├─ evolve_skill / create_skill ─ (optional merge) ─┐
                           └─ dataset_synthesis ──────────────────────────────┤
                                                                             ▼
                                              validate → replay_checklist → publish
analyze_session → analyze_trace_badcase
```

Skill evolution and Dataset synthesis start concurrently from the same frozen Sessions and cross-cycle Evidence. Dataset synthesis does not read this round's proposal; validation starts only when both the Candidate and its Cases are ready. The console marks improve/create as conditional paths and validation as a join.

| Node | Kind | Description |
|------|------|------|
| `ingest` | Input | Sessions arrive through the ingest API or a data source pull |
| `analyze_session` | LLM | One call performs value classification, trajectory summary and session scoring |
| `analyze_trace_badcase` | LLM | Analyzes problems across all Traces of a Session |
| `group` | Logic | Groups by Skill used; Sessions without a Skill go to the no-skill group |
| `evolve_skill` | LLM | For an existing Skill, decides improve, optimize_description, create or skip |
| `create_skill` | LLM | Decides whether the no-skill group contains a reusable pattern and creates a new Skill |
| `merge` | LLM | Merges two evolved versions of the same Skill when they conflict |
| `dataset_synthesis` | LLM | Runs alongside Skill evolution and independently generates Test Datasets from shared Evidence |
| `validate` | Gate | Waits for the Candidate and Dataset, then runs True Replay to compare turns, tool calls and tokens |
| `replay_checklist` | LLM | Judges each Checklist item from replies, tool trajectory and workspace artifacts |
| `publish` | Output | Candidates passing the gate are published to SkillHub |

The evolution flow is in [Evolution Loop](../concepts/02-evolution-loop.md), and gate rules in [Checklist](../concepts/07-checklist.md).

## Prompt Evolution Pipeline

Select a business Agent execution profile in "Prompt Self-Evolution" to view its actual Prompt, context components and evaluation configuration. A tenant can manage several business Agents, each with its own execution baseline and evaluation policy. Within the tenant, Sessions match an execution profile through Agent identity and the Prompt, variables and context actually used.

```text
ingest → analyze_session → group
                           ├─ evolve_prompt ───────────────┐
                           └─ prompt_dataset_synthesis ────┤
                                                           ▼
                    validate → [replay_checklist | evaluate] → publish
analyze_session → analyze_trace_badcase
```

`group` checks the selected Agent's execution baseline and source Evidence. `evolve_prompt` edits business Prompt and context candidates, while `prompt_dataset_synthesis` independently produces Replay Cases from the same original Evidence. Once the Candidate and Dataset are ready, True Replay runs before comparison and review under the selected business Agent's evaluation policy.

The two dedicated stages save separate Prompt, model and sampling settings, which actual candidate editing and Dataset synthesis consume. `analyze_session`, `analyze_trace_badcase` and `replay_checklist` are shared by both tenant pipelines. Editing them affects later tasks that use those stages. The default temperature and max_tokens are 0.2 and 16384 for `evolve_prompt`, and 0.3 and 16384 for `prompt_dataset_synthesis`.

Query the graph and stage list through `GET /api/skill-evolution/pipeline?module=prompt` and `GET /api/skill-evolution/prompts?module=prompt`. Omitting `module` or passing `module=skill` selects the Skill pipeline. Stage detail, save, reset and test requests use the corresponding `stage_id`.

"Business Agent Evaluation Settings" under the selected Agent saves a dedicated policy or restores inheritance from the tenant default. See [Replay evaluation settings](../api/05-replay-branch.md#business-agent-evaluation-settings) for the API and freezing rules.

## Editable Stages

| Stage ID | Default temperature | Default max_tokens |
|---------|------------------|-----------------|
| `analyze_session` | 0.1 | 32768 |
| `analyze_trace_badcase` | 0.1 | 8192 |
| `evolve_skill` | 0.4 | 16384 |
| `create_skill` | 0.4 | 16384 |
| `merge` | 0.3 | 8192 |
| `dataset_synthesis` | 0.3 | 16384 |
| `evolve_prompt` | 0.2 | 16384 |
| `prompt_dataset_synthesis` | 0.3 | 16384 |
| `replay_checklist` | 0.0 | 8192 |

`evolve_skill`, `create_skill` and `merge` run as an Agent loop: the model plans, calls tools to load evidence as needed, and finally submits a result.

Before dedicated Dataset settings are saved, the Prompt pipeline inherits existing `dataset_synthesis` overrides. Explicit saves take effect independently. Without an explicit output cap, complete offline request anchors use 32768 and other inputs use 16384. A single-Session stage probe uses one source, while production cross-Session synthesis still requires at least two independent sources.

### Shared Blocks

The `evolve_skill` and `create_skill` templates contain shared-block placeholders that expand into common rules at run time:

| Placeholder | Content |
|--------|------|
| `__GENERALIZATION_RULES__` | Generalization rules, so details of a single Session are not written into the Skill |
| `__USER_OVERRIDE_RULE__` | Explicit user requests take precedence |
| `__EVIDENCE_ROUTING_RULES__` | Evidence loading rules |
| `__OUTPUT_LANGUAGE_RULE__` | Output language rule |

The editor shows the unexpanded template; saved overrides are expanded the same way at run time. Removing a placeholder removes the corresponding rules from that stage.

## Settings

Each stage can override:

| Field | Description |
|------|------|
| `prompt` | System prompt override; must not be empty |
| `model` / `base_url` | Stage-specific model; empty inherits the tenant default model |
| `temperature` / `max_tokens` | Sampling parameters |
| `api_key` | Stage-specific key, encrypted as a Secret Ref and never echoed; `clear_api_key=true` clears it |

Saving `api_key` requires `TEAMEVOLVER_SECRET_MASTER_KEY` (or `TEAMEVOLVER_ROOT_API_KEY`) on the service, otherwise 503 is returned. Reset removes both the prompt override and the model settings of the stage.

Process parameters are edited under "Process Parameters" on the same page:

| Field | Default | Description |
|------|------|------|
| `evolution_max_sessions` | 100 | Maximum Sessions consumed per evolution round |
| `min_group_sessions` | 2 | Minimum independent Session sources per Skill or Prompt evolution group |
| `min_group_users` | 2 | Minimum distinct users per evolution group |
| `evolution_trigger_mode` | manual | Manual trigger or periodic automatic trigger |
| `evolution_interval_seconds` | 600 | Automatic trigger interval |
| `bundle_allow_delete` | true | Whether evolution may delete bundle files |
| `bundle_prompt_max_bytes` | 786432 | Total budget of bundle content injected during evolution |
| `bundle_edit_max_bytes` | 262144 | Per-file edit limit |
| `auto_evaluate` | true | Whether a new Candidate is submitted for validation automatically |
| `publish_mode` | manual | Publish after accepted validation or wait for human review |

Skill and Prompt evolution share one automatic plan per tenant. After automatic mode and the default scope are saved, the Worker waits for the previous cycle to finish and the configured interval to elapse. It counts valuable Sessions still pending in the selected consumption scope and their distinct users before enqueueing a cycle. A Prompt-only plan uses the saved execution profile.

**Evolve now** submits a cycle immediately for the selected modules and business Agent. Both triggers use the same Worker. For each group with new Sessions, the Worker combines those Sessions with eligible historical evidence and checks distinct sources, users and observed requests. Insufficient evidence can yield a completed cycle with zero Candidates. Development replay scores and reasons can guide changes to a pending Candidate. Replays do not count as new business Sessions.

## Testing a Stage

1. Choose a stage on the left and edit the prompt (saving is optional).
2. Choose a real Session from the sample list.
3. Click test. The request is accepted as a `skill.evolve` task (operation `prompt_test`) and returns a `job_id`.
4. The Worker runs it with the edited prompt and the stage model settings; the result includes the system prompt, user message and model output. Agent-loop stages run at most 6 rounds and return a per-round transcript.

Tests use the real model, write no Candidate and change no Skill. With trace observability enabled, test calls are reported as `team_skills.evolution.prompt_test.<stage_id>`.

For `evolve_prompt` or `prompt_dataset_synthesis`, select a business Agent and a real Session matching its current execution baseline. Include `execution_profile_id` in the request. The service freezes that profile's Prompt, context and release version as test input. Missing profiles or mismatched Sessions return 400. The `evolve_prompt` test uses the candidate editor loop and returns its round transcript.

## API

| Method | Path | Description |
|------|------|------|
| GET | `/api/skill-evolution/pipeline` | Pipeline nodes and edges for `module=skill` (default) or `prompt` |
| GET | `/api/skill-evolution/prompts` | Summary of stages in the selected `module`, including override flags and current model parameters |
| GET | `/api/skill-evolution/prompts/{stage_id}` | Stage details: default template, current template, expanded text, variables |
| PUT | `/api/skill-evolution/prompts/{stage_id}` | Save stage settings, optionally with `expected_revision` |
| POST | `/api/skill-evolution/prompts/{stage_id}/reset` | Restore defaults |
| GET | `/api/skill-evolution/settings` | Process parameters and `revision` |
| PUT | `/api/skill-evolution/settings` | `{"evolve": {...}, "revision"}` save process parameters |
| GET | `/api/skill-evolution/session-samples?limit=` | Sessions available for tests (1–200) |
| POST | `/api/skill-evolution/prompts/{stage_id}/test` | `{"session_id", "prompt"?, "execution_profile_id"?}` accepts a test. The two dedicated Prompt stages require an execution profile. Returns 202 |

Write operations require a tenant administrator. Configuration writes compare revisions; concurrent edits return a conflict and must be retried after refresh. Unknown stages return 404 and unsupported fields return 400.

## Recommendations

- Compare outputs before and after an edit in the test panel before saving
- Change one stage at a time and watch the Candidates and True Replay results of the next evolution round
- `replay_checklist` is the validation judge; raising its temperature reduces judgment stability
- Before changing the output structure of `analyze_session`, make sure downstream parsing fields stay the same

## Related Documents

- [Evolution Loop](../concepts/02-evolution-loop.md)
- [Trace Observability Guide](./04-observability.md)
- [Web Console User Guide](./03-console.md)
