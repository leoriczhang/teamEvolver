# Bind a Replay Adapter for a Custom Agent

A custom Agent needs a Replay Adapter for TE to run cases in the real runtime. ModelArk MA uses the [built-in integration](../agent-integrations/02-managed-agents.md).

## Adapter contract

An operator saves the Adapter as a trusted Python file. It declares a literal `REPLAY_ADAPTER` dictionary with `label` and optional `enabled`, and a function `build_replay_adapter(config)`. The returned factory implements `open(context)`; each Session implements `send(user_message) -> AgentObservation` and `close()`. See the [interface](../../../team_replay/hooks.py) and [AgentsHub example](../../../team_replay/adapters/examples/agentshub.py).

Use an independent Session and workspace per branch, preserve continuity across turns, and apply the Skill from `context.treatment`. Keep the rest of the environment the same in full A/B Replay. Return only observed tool-call and token metrics. Raise `ReplayUnsupported` when the runtime cannot isolate branches. TE handles the Checklist and verdict.

## Save, bind and verify

| Action | Endpoint |
| --- | --- |
| Save trusted source (service Root Key) | `PUT /api/replay-adapter/code` with `file`, `code` and `expected_revision` (`null` for the first save). |
| Test a draft (service Root Key) | `POST /api/replay-adapter/code/test` with `file`, `code`, `context` and `query`; then follow the returned job status. |
| Bind it in the target tenant (tenant administrator) | `PUT /api/replay-adapter` with `file` and optional `revision`. Omit the revision to use the latest saved version. |
| Confirm the binding | `GET /api/replay-adapter`. |

Run a real case from the [Skills Experiment tab or Datasets](../guides/03-console.md) to verify branch isolation, turn continuity and access to actual results.
