---
name: te-connect
description: Connect agents to teamEvolver (TE), use published team Skills, and report authorized sessions. Use at session start, for TE setup, and when substantive work completes.
license: MIT
---

Use `python3 <this-skill-directory>/scripts/te.pyz` if present, otherwise use `te`.
Use this Skill when the user asks to install, configure, or use TE, its team
Skills, Session reporting, or team Skill evolution. An explicitly configured
background capture worker runs outside this Skill.

## Session-start and multi-turn priority

- **New session entrypoint**: when TE is already configured (`~/.teamevolver-client`),
  run `te status` at the start of a new session before choosing an approach.
  Read `installed_team_skills` from the result: if an installed team Skill
  applies to the user's task, open and read that Skill's `SKILL.md` before
  starting work. If team Skill sync is configured and published Skills are
  missing locally, use `te skills list` / `te skills sync` as described in
  [team-skills.md](references/team-skills.md); never invent a team Skill.
- **Multi-turn conversations**: keep this Skill active across a long
  conversation and treat its completion check as high priority at natural task
  boundaries. Do not wait for the user to mention TE or the Skill by name.
  When the task is complete, or the user confirms/accepts/thanks the result
  after multiple turns, run the proactive reporting check below before ending
  the turn. If reporting is not configured or not authorized, continue
  normally without interrupting the user.

## Guided setup

When the user asks to install and configure this Skill:

For **WorkBuddy or 豆包工作**, follow the desktop import and local execution
steps in [setup.md](references/setup.md#workbuddy-and-doubao-work) before
running setup.

1. Run the bundled client with `configure` (for example
   `python3 /absolute/path/to/te-connect/scripts/te.pyz configure`). Pass
   `--project ABSOLUTE_PATH` only when configuring a project other than the
   current repository. The command opens a local browser settings window on
   `127.0.0.1` and a one-time local URL; also print the URL so the user can
   open it if the browser does not open automatically.
2. With a tenant package from the administrator, the window shows the team name
   and already has its connection details. The user must choose an unused Agent
   user ID and select their tools. Saving creates the user and joins the team;
   if the ID is already in use, the user must choose another ID or contact the
   administrator to connect an existing account. No TE console login is needed.
   New browser connections preselect Trae, Codex and 豆包工作, with automatic
   reporting of new Sessions, redacted tool details, automatic team Skill sync,
   and all local projects eligible for team Skill evolution. Ask the user to
   review these settings before saving; they can adjust them under **可选设置**.
   Existing connections retain their saved choices.
   With the general package, they paste the TE address, tenant ID, Agent user ID,
   and personal Key from **My Agents** (use the user ID shown there). The user selects one or more runtimes and chooses Session reporting, team Skill sync
   directories, and team Skill self-evolution scope under **可选设置**.
   The same window shows and manages the saved profile without secrets. An
   optional console login password field can also be set when self-registering
   a new user; it never changes an existing account. Do not answer for the user,
   do not read the clipboard yourself, and never ask the user to paste a Key
   into chat.
3. If the user prefers a terminal, or the machine has no browser, pass
   `--terminal` to use the line-based prompts instead. If the environment is
   neither interactive nor able to open the page, show the exact command the
   client prints and ask the user to run it on this machine. Wait for the user,
   then continue.
4. After the window reports success (or the terminal wizard finishes), run
   `te status` (or `python3 .../te.pyz status`) and use only the capabilities
   reported as enabled. Report every configured runtime, Session reporting
   mode/scope, team Skill sync mode, and evolution scope from the result.
   Saving installs `te-connect` where the client has a configured Skill
   directory. 豆包工作 and 千问办公 use in-app import; a saved TE profile does not
   confirm that the app loaded the Skill.
   For OpenCode, Cursor, Qoder, Hermes, Pi, ZCode, and Kimi Code, see the runtime-specific steps
   in [setup.md](references/setup.md#additional-runtimes).

Never pass a Key on the command line or write one into a conversation, Skill,
repository, or log. Re-running `configure` or `te ui` opens the same window to
view and switch saved connections. Use **新增连接** or
`te --profile NAME configure` for a different TE instance or tenant.
Connections can use the same local Skill directory. Same-named Skills install
side by side using a distinct local name such as `workflow-my-team`. Tell the
user which local name to select; the published name and version are unchanged. See
[setup.md](references/setup.md) for every field, terminal fallback, and
transport error.

## Proactive Session reporting

When TE is configured for automatic reporting for the current runtime, this
Skill reports at task boundaries for runtimes such as Trae, DeepSeek Harness,
WorkBuddy, 豆包工作, and 千问办公. Check `te status` for `skill_reporting` and capture
scope before acting. Use the ID of the client actually running the task:
`trae`, `deepseek-harness`, `workbuddy`, `doubao-work`, or `qwenwork`. In desktop apps,
confirm the task can run the client with the saved local profile first.

Choose the timing yourself at a natural task boundary; never report every
message or interrupt the user's work. A good moment is when a substantive task
has completed and either the user has interacted for multiple turns or
explicitly confirmed/accepted/thanked the result. Report each completed task
segment once, containing only turns that actually happened since the last
report. Skip casual chat, incomplete work, and turns older than the configured
authorization.

When more than one connection is configured, check the project's automatic
target with `te connections --project /absolute/project --runtime RUNTIME`.
Use only the returned profile. If two equally specific scopes match, automatic
reporting pauses; do not try a different destination.

To report, create a private temporary JSON file containing the real observed
messages (never summaries, system/developer prompts, hidden reasoning, or
credentials), run the client, then delete the temporary file:

```bash
python3 <this-skill-directory>/scripts/te.pyz session report \
  --runtime trae --project "$PWD" --file /tmp/te-report.json
```

The JSON format is:

```json
{"turns":[{
  "prompt_text":"...",
  "response_text":"...",
  "timestamp":"2026-12-16T12:00:00Z",
  "tool_calls":[{"id":"call-1","type":"function","function":{"name":"exec_command","arguments":"{\"cmd\":\"pytest\"}"}}],
  "tool_results":[{"tool_call_id":"call-1","tool_name":"exec_command","content":"...","has_error":false}]
}]}
```

Include the turn's observed key `tool_calls` and `tool_results` whenever tools
were used; do not send empty tool lists for turns with tool use. Each result's
`tool_call_id` must match the call's `id`. Tool arguments and result content
follow the profile's `tool_content` policy (default `text` uploads them with
best-effort redaction; `omit` replaces them with
`[omitted by local capture policy]`). `timestamp` is optional. For TRAE, the
client automatically uses `TRAE_CHAT_SESSION_ID`. If it is unavailable, supply
the verified original chat ID as top-level `session_id` for every batch from
that chat. If neither is available, skip reporting; never invent a per-turn,
project, or user ID. Other runtimes retain optional `session_id`.
Do not paste the report or receipt contents into the chat; if the
client returns `queued: true`, allow the worker to retry the saved segment; do
not submit another copy or claim that it was received. If the
command fails because TE is not configured or the project is not authorized,
continue the user's task silently. See [agent.md](references/agent.md).

## Selective capabilities

- **Session reporting**: automatic capture is enabled only by the configured
  scope. Codex, Claude Code, Cursor, Qoder, ZCode, and Kimi Code use local hooks; OpenCode, Hermes,
  and Pi use local plugins; the desktop channels in `skill_reporting`
  and DeepSeek Harness use Skill-triggered reporting. Manual reporting requires a local preview and
  explicit user confirmation. Never silently enable capture, backfill history,
  or submit a preview. See [agent.md](references/agent.md).
- **Team Skills**: list, pull, or sync published team Skills; never overwrite a
  hand-written or locally edited Skill. See
  [team-skills.md](references/team-skills.md).
- **Team Skill self-evolution**: participate only through reported Sessions and
  verified reads of installed team Skills. Automatic evolution is a tenant
  policy set in the TE console, not a local switch. See
  [team-skills.md](references/team-skills.md).
- **TE operator workflows**: Evidence, Candidates, validation, publication, and
  console administration need an independent human login; read
  [operations.md](references/operations.md).

A TE receipt is not an archive, and an archive is not proof of qualifying
Evidence. Show relevant IDs, versions, and missing prerequisites. Do not claim
a Hook ran just because it is installed. Never send TE passwords, client
tokens, or raw transcripts through the conversation.
