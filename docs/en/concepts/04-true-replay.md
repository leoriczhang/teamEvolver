# Replay and Datasets

## Choose a validation method

| Method | What runs | What it tells you |
| --- | --- | --- |
| Reference note check | Checks that changes are limited to Markdown under the experience directory and reviews the notes and their entry point. | Can support publication through the note check; no Agent runs. |
| Candidate execution | Runs the Candidate in a real Agent. MA cases that support historical comparison reuse the original Session as the baseline and start only a Candidate Session. | Shows whether the new version can do the task. Differences from history are observational. |
| Full A/B | Holds the case and environment fixed and runs independent baseline and Candidate Sessions. | Checks formal changes for improvements and regressions. Turns, tool calls and token usage are compared after both sides meet the Checklist. |

The Checklist evaluates task completion item by item. When the Judge finds an unmet item, Replay follows up unless an external blocker or an execution limit prevents it. If the Judge is temporarily unavailable, Candidate Validation reassesses the archived delivery first. If the original Replay Sessions have closed and follow-up is still needed, the same validation job can rerun that case once with the frozen inputs. Full A/B reruns both branches together rather than comparing branches from different attempts.

If original materials, tools or output evidence are missing, inspect blocked or unassessed items. Missing metrics remain unavailable.

## Choose datasets and inspect results

Open a Dataset Case to preview input images, play input videos, and read the original user messages and Agent replies. Attachments recorded only in the original Session are shown separately; if their bytes were not archived, they are not marked as available Replay inputs.

- **Candidate-source datasets:** Trace changes to real source Sessions and test the problem the Candidate is meant to solve. Candidates with real sources are prepared in the background. Dataset details show cases with missing materials.
- **Historical regression datasets:** Keep earlier tasks to check that new versions still handle them well.

When full A/B uses both kinds of cases, it pins the selected cases and dataset revisions before execution. To pass, at least one Candidate-source case must demonstrate an improvement, and every selected case must demonstrate no regression. A tie is sufficient for a historical case. A confirmed regression on any case blocks the gate; an improvement elsewhere cannot offset it. An unverified case (for example, one with missing comparable metrics) is not a tie. Original-Session comparisons are observational and do not count as controlled A/B evidence for publication.

Browse the two types separately in **Experiments and Datasets → Datasets**. Use **Evolution → Candidate Replay Records** to inspect runs, Candidate versions, source Sessions, Checklists and outputs. See [Evolution and Publishing](./02-evolution-loop.md) for publication status.

MA uses its [integration settings](../agent-integrations/02-managed-agents.md) to prepare Replay environments. For a custom Agent, an administrator can bind a [Replay Adapter](../api/03-replay-branch.md). For API calls and read-back options, see [Datasets and Replay Results](../api/05-operations.md#4-datasets-and-replay-results).
