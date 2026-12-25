<p align="center">
  <img src="./docs/assets/readme/logo.png" width="96" height="96" alt="TeamEvolver Logo">
</p>

<h1 align="center">TeamEvolver</h1>

<p align="center">
  <b>Skills evolve from real interaction tasks. True Replay proves every change is real and effective — then the best version is shared with every Agent.</b>
</p>

<p align="center">
  English · <a href="./README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-2563eb?style=flat-square&labelColor=1f2328">
  <img alt="License MIT" src="https://img.shields.io/badge/License-MIT-15803d?style=flat-square&labelColor=1f2328">
  <img alt="Deploy Self-hosted" src="https://img.shields.io/badge/Deploy-Self--hosted-0f766e?style=flat-square&labelColor=1f2328">
  <img alt="Hermes supported" src="https://img.shields.io/badge/Hermes-supported-e5484d?style=flat-square&labelColor=1f2328">
  <img alt="Codex · Claude Code · Trae" src="https://img.shields.io/badge/Codex-Claude%20Code%20%C2%B7%20Trae-24292f?style=flat-square&labelColor=1f2328">
  <img alt="Managed Agents supported" src="https://img.shields.io/badge/Managed%20Agents-supported-6d4fd6?style=flat-square&labelColor=1f2328">
</p>

<p align="center">
  <a href="#why">Why TE</a> · <a href="#loop">Evolution loop</a> · <a href="#replay">True Replay</a> · <a href="#memory">Agent Memory</a> · <a href="#connect">Connect</a> · <a href="#console">Console</a> · <a href="#architecture">Architecture</a> · <a href="#start">Quick start</a> · <a href="#docs">Docs</a>
</p>

<p align="center">
  <img src="./docs/assets/readme/hero-en-2x.gif" width="900" alt="Main story: multiple real interaction tasks trigger a Skill candidate, True Replay validates it, it is published, and the next session uses it right away">
</p>

<p align="center"><sub>Main story: one evolution loop in 12 seconds (multiple real interaction tasks → candidate → True Replay → publish &amp; feed back).</sub></p>

**Supported ecosystem**

<p>
  <img src="./docs/assets/readme/logos/codex.svg" width="16" height="16" alt=""> Codex &nbsp;
  <img src="./docs/assets/readme/logos/claude-code.svg" width="16" height="16" alt=""> Claude Code &nbsp;
  <img src="./docs/assets/readme/logos/kimi-code.png" width="16" height="16" alt=""> Kimi Code &nbsp;
  <img src="./docs/assets/readme/logos/trae.svg" width="16" height="16" alt=""> Trae &nbsp;
  <img src="./docs/assets/readme/logos/hermes-agent.png" width="16" height="16" alt=""> Hermes Agent &nbsp;
  <img src="./docs/assets/readme/logos/opencode.svg" width="16" height="16" alt=""> OpenCode &nbsp;
  <img src="./docs/assets/readme/logos/cursor.svg" width="16" height="16" alt=""> Cursor &nbsp;
  <img src="./docs/assets/readme/logos/deepseek.svg" width="16" height="16" alt=""> DeepSeek &nbsp;
  <img src="./docs/assets/readme/logos/qoder.svg" width="16" height="16" alt=""> Qoder &nbsp;
  <img src="./docs/assets/readme/logos/pi-agent.svg" width="16" height="16" alt=""> Pi Agent &nbsp;
  <img src="./docs/assets/readme/logos/zcode.png" width="16" height="16" alt=""> ZCode &nbsp;
  <img src="./docs/assets/readme/logos/workbuddy.svg" width="16" height="16" alt=""> WorkBuddy &nbsp;
  <img src="./docs/assets/readme/logos/doubao-work.png" width="16" height="16" alt=""> Doubao Work &nbsp;
  <img src="./docs/assets/readme/logos/qwenwork.svg" width="16" height="16" alt=""> Qwen Work &nbsp;
  <img src="./docs/assets/readme/logos/managed-agents.svg" width="16" height="16" alt=""> Volcengine Managed Agents &nbsp;
  <img src="./docs/assets/readme/logos/managed-agents.svg" width="16" height="16" alt=""> BytePlus Managed Agents
</p>

<p align="center">
  <img src="./docs/assets/readme/onboarding-en-2x.gif" width="900" alt="Deploy and connect in three sentences: ask your Agent to deploy TeamEvolver, share the te-connect Skill, and each teammate connects their Agents with one sentence">
</p>


> **TeamEvolver is a shared Skill hub (SkillHub) for individuals and teams: it distills what works in real interaction tasks into Skills, syncs them to all your computers, Agents and teammates, and uses True Replay to guarantee every evolution is real and effective.**
>
> For solo OPC builders, one hub to manage multiple Agents and computers; for teams, excellent practices become everyone's capability — without changing models or how Agents work.

**If you remember four things:**

| What you get | How it works |
| --- | --- |
| **Evolve from real interaction tasks**<br>`evidence → candidate` | Every candidate traces back to the user's exact words, session turns and concrete file changes; no edit without evidence. |
| **True Replay prevents regressions**<br>`true replay · A/B` | Source cases verify the fix; historical regression cases verify nothing broke. Both must pass. |
| **Experience & Memory compound**<br>`experience · memory` | Experience merges into Skills instead of piling up; team Memory supports snapshot replay comparison. |
| **Connect existing Agents**<br>`codex · claude · trae · hermes` | Managed Agents / Langfuse / Doris / desktop CLI / one HTTP API — Agents keep their own models and tools. |

<a name="why"></a>
## Why TeamEvolver

Most Agents start from zero every session: the same follow-up question, the same rework, again and again. TE does not train a new model or take over your Agent — it turns feedback from multiple real interaction tasks into reviewable Skill changes, validates them against past and present real tasks, and publishes by version.

<p align="center">
  <img src="./docs/assets/readme/why-en-2x.gif" width="900" alt="Two-task comparison: without compounding every task starts from zero; with TE, feedback becomes a Skill version and the second task gets it right">
</p>

<p align="center"><sub>Why TE: turn a one-off correction into something the next task does by default.</sub></p>

<a name="loop"></a>
## How one evolution loop closes

Each round starts with session ingestion: forced analysis, grouping by referenced or injected Skill, then three parallel branches producing candidates and test sets. Results merge into True Replay; only passing changes are published. The published version becomes the baseline for the next round.

<p align="center">
  <img src="./docs/assets/readme/flow-en.svg" width="1000" alt="Evolution loop: ingest, analyze, group by Skill into three parallel branches (experience, skill evolution, test sets), merge into True Replay and review/publish, with the new version feeding the next round">
</p>

- **Experience**: edits Markdown only under `references/experience/`; lightweight checks and manual publish.
- **Skill evolution**: edits `SKILL.md`, scripts or other files; runs improve / create / merge per group; must pass real A/B replay.
- **Test sets**: runs in parallel with skill evolution; only generates True Replay cases and Checklist, never reads this round's candidates.

<a name="replay"></a>
## True Replay: fixed it, without breaking anything

Every change must answer two questions: did it fill the missing requirement, and did it keep what already passed? TE runs A/B on two sets of real cases: **candidate source cases** check improvement, **historical regression cases** check no regressions. Passing requires at least one source case improved and zero regressions across all selected cases; missing materials or undecidable results do not pass.

<p align="center">
  <img src="./docs/assets/readme/replay-en-2x.gif" width="900" alt="True Replay A/B: baseline v41 misses the source, candidate v42 cites it while the regression case stays correct">
</p>

<p align="center"><sub>True Replay: baseline and candidate side by side on the same case.</sub></p>

| Check | Requirement |
| --- | --- |
| Candidate source case | At least one improvement, proving the source issue is fixed |
| Historical regression case | All selected cases confirmed with no regression; one regression cannot be offset by other improvements |
| Missing materials / undecidable | Not a pass; cannot be used for publishing |
| Only `references/experience/` changed | Lightweight check allowed (does not mean a real Agent ran it) |

<a name="memory"></a>
## Agent Memory: remembers, and proves it helps

Memory stores facts, preferences and context; Skills describe reusable practices. TE stores personal and team Memory in OpenViking and records aggregation and changes; to compare the effect of a change, use **Memory Replay** to check Agent behavior under different snapshots.

<p align="center">
  <img src="./docs/assets/readme/memory-en-2x.gif" width="900" alt="Agent Memory with OpenViking: personal and team Memory are stored, retrieved and cited by a task, and Memory Replay compares snapshots">
</p>


<a name="connect"></a>
## Connect existing Agents without changing how they work

One central API + Worker + PostgreSQL serves desktop CLI, cloud Managed Agents and your own Agents. After connecting, Agents keep their own models, tools, workspaces and execution environments.

| Where sessions live | How to connect |
| --- | --- |
| Volcengine / BytePlus Managed Agents | Settings → Integrations → Managed Agents collection: create a connection, then “Discover resources” to verify members and bound versions · [Managed Agents guide](./docs/en/agent-integrations/02-managed-agents.md) |
| Langfuse / Doris | Data source pull: read-only credentials, preview first, then pull; set schedule and frequency for continuous collection · [Data source guide](./docs/en/guides/05-datasource-onboarding.md) |
| Desktop / CLI Agents<br><sub>Codex, Claude Code, Trae, Hermes, OpenCode, Cursor, etc.</sub> | Install `te-connect`; for Hermes run `hermes plugins enable teamevolver-default` and start a new CLI session in the authorized project · [Client setup & runtime matrix](./docs/en/agent-integrations/04-developer-agents.md) |
| Your own Agent / server | Report real user sessions through one HTTP API; add a replay adapter when you need True Replay · [Session reporting API](./docs/en/agent-integrations/01-protocol-v2.md) · [Replay branch](./docs/en/api/03-replay-branch.md) |

<a name="console"></a>
## A look at the console

The console lays out the same chain in four columns: Ingest & Analysis, Skill Evolution, Experience & Test Sets, Validation & Publishing. Click any LLM node to inspect and edit its Prompt and parameters.

<p align="center">
  <img src="./docs/assets/readme/console-en-real.png" width="900" alt="TeamEvolver console screenshot in English: Skills evolution chain in four columns — Ingest & Analysis, Skill evolution, Experience and test sets, Validation and publishing">
</p>

<p align="center"><sub>Console screenshot · Skills evolution chain (English UI; switch 中文 / EN in the console header). See the <a href="./docs/en/guides/03-console.md">console guide</a> for every page.</sub></p>

<a name="architecture"></a>
## Architecture: one control plane for every Agent

Coding Agents and the web console use the same API. The API accepts requests; the Worker runs collection, analysis, True Replay and publishing in the background. Both use the same image and can be deployed by role.

<p align="center">
  <img src="./docs/assets/readme/arch-en.svg" width="1000" alt="Architecture: coding Agents and web console call TeamEvolver API; API and Worker exchange tasks via PostgreSQL; Worker runs True Replay, publishes Managed Agents Skills and reads/writes OpenViking on demand">
</p>

PostgreSQL stores sessions, candidates and publish records; Managed Agents remains the source of truth for cloud Skill versions and member bindings. See [architecture overview](./docs/en/concepts/01-architecture.md) and [production deployment](./docs/en/guides/02-deployment.md).

<a name="start"></a>
## Quick start

1. Clone the repo: `git clone https://github.com/leoriczhang/teamEvolver.git`
2. Open the repo in your coding Agent and say: **“Install and start this project for me.”** One central API, Worker and PostgreSQL is all you deploy.
3. Open **Settings → Integrations** to choose a session source, or tell your Agent your scenario:

| Solo dev | Existing Managed Agents | Your own Agent |
| --- | --- | --- |
| “Connect Codex and Trae on this machine to my existing TE. Only use sessions from this project for evolution.” | “Connect my existing Managed Agents, list the discovered members, and show the Skill version actually bound to each member.” | “Report one real session through the API, then check whether it has been archived.” |

After setup, try asking: “What changed in this candidate? Which session prompted the change? Was it replayed?” Your Agent can look up those records through the [management API](./docs/en/api/05-operations.md) with the permissions you grant it.

<details>
<summary><strong>Expand: evolution policy and validation details by scenario</strong></summary>

| Scenario | Starting point: sessions / users | What makes it worth sharing |
| --- | --- | --- |
| Individual, multiple machines & Agents | 2 / 1 | The same correction appears in two independent tasks; review the diff, publish manually, then try a new session on another machine |
| Team, sharing one or more Agents | 3 / 2 | Two members both ask for figure sources in weekly reports; add source citation to the weekly-report Skill and True Replay another member's previously accepted report |
| B2B, serving enterprise customers | 3 / 2 | When customer materials cannot be shared, use one tenant per customer and True Replay that customer's real acceptance tasks |
| B2C, serving many users | 10 / 5 | Start from issues repeatedly hit by different users; validate with source cases and historical regression cases together |

- **Evolution blacklist**: turn rejection reasons into constraints that the next round's evolution and experience distillation reference, rather than hard blocks.
- **Automate by stage**: you can only distill experience on a schedule, or also propose candidates and submit them for validation, with an owner publishing.
- **Let the business define “good”**: each team uses its own Skills, real cases and acceptance checklists, sharing review, True Replay and version publishing.
- If evidence is insufficient, a round may produce no candidates; see [evolution & publishing](./docs/en/concepts/02-evolution-loop.md) and [configuration](./docs/en/guides/01-configuration.md) for skip reasons and publish conditions.

</details>

<a name="docs"></a>
## Docs

| I want to… | Entry |
| --- | --- |
| Deploy and use for the first time | [Quick start](./docs/en/getting-started/01-quickstart.md) · [Console guide](./docs/en/guides/03-console.md) |
| Connect sessions | [Managed Agents](./docs/en/agent-integrations/02-managed-agents.md) · [Data source pull](./docs/en/guides/05-datasource-onboarding.md) · [Desktop Agents](./docs/en/agent-integrations/04-developer-agents.md) · [Session reporting API](./docs/en/agent-integrations/01-protocol-v2.md) |
| Understand evolution and validation | [Evolution & publishing](./docs/en/concepts/02-evolution-loop.md) · [Replay & datasets](./docs/en/concepts/04-true-replay.md) · [Architecture overview](./docs/en/concepts/01-architecture.md) |
| Develop and deploy | [Configuration](./docs/en/guides/01-configuration.md) · [Production deployment](./docs/en/guides/02-deployment.md) · [Repository development checks](./AGENTS.md) |

<p align="center"><sub><a href="./LICENSE">MIT License</a> · English · <a href="./README.zh-CN.md">简体中文</a> · <a href="./docs/README.md">Full documentation</a></sub></p>

<p align="center">
  <a href="https://www.star-history.com/#leoriczhang/teamEvolver&Date"><img alt="TeamEvolver star history" src="https://api.star-history.com/image?repos=leoriczhang/teamEvolver&amp;type=date&amp;legend=top-left"></a>
</p>
