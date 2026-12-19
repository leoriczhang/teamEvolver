# teamEvolver

[中文](./README.md) · [Start with an Agent](#start-with-an-agent) · [Choose a policy](#choose-an-evolution-policy) · [Connect an Agent](#connect-an-agent) · [Check for regressions](#check-for-regressions) · [Documentation](./docs/README.md) · [MIT](./LICENSE)

> **TeamEvolver (TE) proposes Skill improvements from real tasks. Teams can test a change on past work before sharing the new version with other Agents.**

- **Trace a change to its source.** See “Which table did these figures come from?” alongside the proposed edit: “Cite the source for each key figure.”
- **Check the fix and catch regressions.** Replay a report that lacked citations, then rerun a previously accepted report to check that its figures and formatting still hold up.
- **Share what works.** Sync a published Skill across Codex, Claude Code and Trae on your own machines, or let several people improve the same Skill in a shared business Agent.

## Start with an Agent

For a first deployment, open the cloned repository in your coding Agent and ask: **“Install and start this project for me.”** If you already have a TE service, skip deployment and start with whichever request fits:

- **Personal development:** “Connect Codex and Trae on this machine to my existing TE service. Only use sessions from this project for evolution.”
- **Existing MA:** “Connect my Managed Agent. Show me the members you discover and the Skill versions actually bound to each one.”
- **Custom Agent:** “Help me report one real session using the ingestion protocol, then check whether TE archived it.”

After setup, try asking: “What changed in this candidate? Which session prompted the change? Was it replayed?” Your Agent can look up those records through the [management API](./docs/en/api/05-operations.md) with the permissions you grant it.

## Choose an evolution policy

Codex on your laptop and Claude Code or Trae on another machine can form a personal Agent team. Connect both machines to one tenant, report sessions from the projects you select, and sync published Skills. In a larger team, people can share one Agent or use different ones. **Keep one stable `user_id` per person across machines and runtimes.** This lets TE distinguish a recurring issue for one person from a pattern across users. Changes target the relevant Skill; Agents with different jobs can keep different workflows.

These are **suggested pilot settings**, not built-in presets. In the target tenant, open **Settings → Evolution Settings → Run Policy**, enable automatic Skill evolution, and set the minimum independent sessions and distinct users. These thresholds determine when TE has enough evidence to consider a formal Skill change. Extra turns in one session do not count as new sessions, and reaching a threshold does not guarantee a candidate.

| Who uses the Agents? | Start with: sessions / users | How to decide whether to share a change |
| --- | --- | --- |
| One person, several machines or Agents | 2 / 1 | Two independent coding tasks needed the same correction, such as running project tests before delivery. Review the diff, publish manually, then try the Skill in a new session on the other machine. |
| A team using one or several Agents | 3 / 2 | Two people asked for sources in weekly reports. Add citations to the reporting Skill, then check that a previously accepted report still meets another colleague’s formatting requirements. |
| A business serving enterprise customers (B2B) | 3 / 2 | Use separate tenants where customers cannot share materials or delivery rules. Replay that customer's acceptance cases, such as contract extracts with page references. Have the business owner review the results before publishing. |
| A consumer product (B2C) | 10 / 5 | Look for an issue across several users, such as a returns assistant skipping the order-status question. Test that fix on its source cases and keep both routine returns and exceptional orders in the regression set. |

Check distinct users in the archived sessions first. If your source reports everyone under one service account, lowering the threshold cannot establish that an issue affects multiple users. **Evolution interval (seconds)** controls how often TE checks; **maximum sessions per cycle** controls batch size. To collect experience without automatically proposing formal changes, turn off automatic Skill evolution and choose independent scheduled extraction. See [Configuration](./docs/en/guides/01-configuration.md).

## Connect an Agent

[Start the central TE service](./docs/en/getting-started/01-quickstart.md), select the tenant, and test its analysis model. Only the central instance needs the API, Worker and PostgreSQL. Under **Settings → Integration Center**, choose the route that matches where the sessions already live:

| Session source | How to connect | What to verify |
| --- | --- | --- |
| Volcengine or BytePlus Managed Agents (MA) | In **MA Collection**, create a connection. Select the platform, enter the connection name, entry Agent ID and MA key, then **Save and Discover Resources**. | Check discovered members and bound Skill versions under **Members and Skills**. Find a completed task under **Session Collection**. [MA guide](./docs/en/agent-integrations/02-managed-agents.md) |
| Existing Langfuse traces or Doris records | Give the Worker read access to the source (`LANGFUSE_PULL_*` for Langfuse). In **Data Source Pull**, bind a saved adapter revision, test it, preview a small time window, then pull. For recurring pulls, set the time and time zone. | Look up the archived session, user and tools under **Evolution → Sessions**. A preview does not ingest data, and pulling traces does not install Skills in the source Agent. [Data source guide](./docs/en/guides/05-datasource-onboarding.md) |
| Desktop or CLI Agents | Under **Runtime Push**, view the Agent connection details and download `te-connect`. Install or import the Skill on each machine. In a new session ask “Install and configure the TE Skill.” Paste the address, tenant ID and key into the local setup window; keep the key out of chat. Select the runtimes, project scope, participation in evolution and published Skill sync. | Complete a new task in an authorized project. Use its receipt with `te session status EXTERNAL_ID` to confirm archival; after publication, verify the synced version on each machine and start a new session. [Client setup and runtime matrix](./docs/en/agent-integrations/04-developer-agents.md) |
| Your own application or server-side Agent | Get tenant credentials from **Runtime Push**. Send sessions from your backend using [Protocol v2](./docs/en/agent-integrations/01-protocol-v2.md) with a stable ID for the actual user. Add Skill pull if you want distribution. | Look up the submitted session ID. To execute real Replay, bind a [Replay Adapter](./docs/en/api/03-replay-branch.md) separately. |

**Desktop clients use different reporting paths.** Codex and Claude Code use local hooks. Trae, WorkBuddy, Doubao Work, Qwen Work and DeepSeek Harness can report through the `te-connect` Skill within the authorized scope; Harness also supports a dedicated JSONL source. OpenCode 2, Cursor Desktop, Qoder CLI, Hermes, Pi, ZCode and Kimi Code have runtime-specific hooks or plugins. Check the client guide for supported versions and modes. Cloud tasks do not inherit a desktop profile.

## Check for regressions

Under **Evolution Settings → Replay and Publication**, choose separately whether to submit candidates for validation automatically and whether to publish after validation passes. Start a pilot with manual publication. For real Replay, first check that isolated Replay is enabled on the MA connection, or bind an executable Replay Adapter for your own Agent. Session collection, candidate creation, validation and publication each have a separate result.

For the reporting Skill, use two sets of real tasks in full A/B Replay. **Candidate-source cases** check that the missing citations now appear. **Historical regression cases** check that previously correct amounts, formatting and deliverables remain intact. Run the baseline and candidate separately with the same inputs and environment. When using both sets, at least one source case must improve and every selected case must show no regression. A gain on one case cannot cancel a regression on another. Missing materials or inconclusive evidence do not count as a pass.

A candidate changing only Markdown under `references/experience/` can take a lightweight check with no Agent execution. Running the candidate alone shows what it delivered; a controlled comparison answers whether it regressed. See [Replay and Datasets](./docs/en/concepts/04-true-replay.md) for the criteria. After publication, verify the version bound to the target MA member or pulled by each desktop Agent. [Walk through your first MA Skill evolution](./docs/en/getting-started/02-for-humans-ma-first-evolution.md).

## How teams control evolution

- **Use rejected proposals to guide future changes.** One client’s request for an internal spreadsheet should not become a rule for every report. An admin can turn rejection reasons into an *evolution blacklist*, review it and enable it. New evolution and experience-extraction jobs then include it in their prompts. It guides the model rather than enforcing a hard block.
- **Choose which steps to automate.** Schedule experience extraction on its own, or set evidence thresholds, automate proposals and validation, and leave publication to a reviewer. When a candidate has independent change groups, reviewers can accept just the ones they want. Editing the candidate invalidates its previous validation result. [Evolution and publishing](./docs/en/concepts/02-evolution-loop.md)
- **Define success for each business.** A reporting Agent must cite figures; a returns assistant must check eligibility. Each uses its own Skills, real cases and acceptance criteria. Both can use the same review, Replay and release process. Custom Agents can start by reporting sessions and add a Replay Adapter when they need to run tests in their own runtime.

## Explore the project

[![Workbench showing session activity, Skill usage and published changes](./docs/assets/workbench-overview-cf3a61ad.png)](./docs/assets/workbench-overview-cf3a61ad.png)

The [console guide](./docs/en/guides/03-console.md) explains the workbench, candidate diffs and publication history. The API and Worker share PostgreSQL; MA remains the source of truth for its cloud Skill versions and bindings. OpenViking is optional for team memory and knowledge mining. See [architecture](./docs/en/concepts/01-architecture.md), [production deployment](./docs/en/guides/02-deployment.md) and [repository development checks](./AGENTS.md).
