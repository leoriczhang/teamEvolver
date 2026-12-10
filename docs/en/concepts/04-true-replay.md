# Replay and Datasets

## Choose a validation method

| Method | What runs | What it tells you |
| --- | --- | --- |
| Reference note check | Checks that changes are limited to Markdown under the experience directory and reviews the notes and their entry point. | Can support publication through the note check; no Agent runs. |
| Candidate execution | Runs the Candidate in a real Agent. MA cases that support historical comparison reuse the original Session as the baseline and start only a Candidate Session. | Shows whether the new version can do the task. Differences from history are observational. |
| Full A/B | Holds the case and environment fixed and runs independent baseline and Candidate Sessions. | Checks formal changes for regressions. Turns, tool calls and token usage are compared after both sides meet the Checklist. |

The Checklist evaluates task completion item by item. If original materials, tools or output evidence are missing, inspect blocked or unassessed items. Missing metrics remain unavailable.

## Choose datasets and inspect results

- **Candidate-source datasets:** Trace changes to real source Sessions and test the problem the Candidate is meant to solve. Candidates with real sources are prepared in the background. Dataset details show cases with missing materials.
- **Historical regression datasets:** Keep earlier tasks to check that new versions still handle them well.

Browse the two types separately in **Experiments and Datasets → Datasets**. Use **Evolution → Candidate Replay Records** to inspect runs, Candidate versions, source Sessions, Checklists and outputs. See [Evolution and Publishing](./02-evolution-loop.md) for publication status.

MA uses its [integration settings](../agent-integrations/02-managed-agents.md) to prepare Replay environments. For a custom Agent, an administrator can bind a [Replay Adapter](../api/03-replay-branch.md). For API calls and read-back options, see [Datasets and Replay Results](../api/05-operations.md#4-datasets-and-replay-results).
