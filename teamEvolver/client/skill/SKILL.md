---
name: te-connect
description: Connect agents to TeamEvolver (TE), use published team Skills, and report authorized sessions. Use at session start, for TE setup, and when substantive work completes.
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
  after multiple turns, run the [task completion reporting](#task-completion-reporting) check before ending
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
   After saving, **打开本机设置** opens the fixed local page at
   `http://127.0.0.1:17643/`. Run `te ui` to reopen it or start it again after a
   computer restart.
2. With a tenant package from the administrator, the window shows the team name
   and already has its connection details. Users with an account choose
   **使用已有账号** and enter their Agent user ID and password. Users without an
   account choose **注册新账号**, enter an unused ID, and set their own password.
   On another computer, open the team's package and choose **使用已有账号** with
   the same ID and password. Use the address supplied in the team's package.
   Neither flow opens the TE console or stores account passwords on the client.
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
   `te --profile PROFILE status` (or the bundled equivalent) for the saved
   profile and use only the capabilities reported as enabled. When it returns
   `completion_setup`, finish [Agent-owned completion setup](references/setup.md#agent-owned-completion-setup)
   before declaring automatic reporting ready. Handle supported rule and
   Skill installation yourself. Report every configured runtime, Session reporting
   mode/scope, team Skill sync mode, and evolution scope from the result.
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

## Task completion reporting

In a Harness without Hooks, run this check before the final reply to a
substantive task or when the user later confirms the result, even if the task
did not use any team Skill. The same check applies to Trae, DeepSeek Harness,
and 千问办公. WorkBuddy and 豆包工作 sessions are captured automatically from
their local transcripts and do not need Skill-triggered reporting.

1. Identify the runtime actually running the task and the real project directory:
   use `trae`, `deepseek-harness`, or `qwenwork`.
   The task must be able to run `te` with its local configuration.
2. Resolve the target with `te connections --project /absolute/project --runtime RUNTIME`.
   Skip when there is no target or there are conflicting matches. Run `te --profile PROFILE status`
   for the resolved profile and proceed only when the runtime is listed in
   `skill_reporting`, capture mode is `auto`, and the project is authorized.
3. Report only completed, observed turns since the last report and after
   authorization. Skip casual chat, unfinished work, and segments already
   covered by a background adapter. If no new turns remain, end the task
   normally.
4. Submit once and check the receipt. A queued submission is retried by the
   client; do not submit a second copy.

To report, create a private temporary JSON file containing the real observed
messages (never summaries, system/developer prompts, hidden reasoning, or
credentials), run the client, then delete the temporary file:

```bash
python3 <this-skill-directory>/scripts/te.pyz --profile PROFILE session report \
  --runtime RUNTIME --project /absolute/project --file /tmp/te-report.json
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

Include `models` as an array when the runtime identifies the models that
answered the turn; omit it when unknown. Include the turn's observed key
`tool_calls` and `tool_results` whenever tools were used; do not send empty
tool lists for turns with tool use. Each result's
`tool_call_id` must match the call's `id`. Tool arguments and result content
follow the profile's `tool_content` policy (default `text` uploads them with
best-effort redaction; `omit` replaces them with
`[omitted by local capture policy]`). `timestamp` is optional. For TRAE, the
client automatically uses `TRAE_CHAT_SESSION_ID`. If it is unavailable, supply
the verified original chat ID as top-level `session_id` for every batch from
that chat. If neither is available, skip reporting; never invent a per-turn,
project, or user ID. Other runtimes retain optional `session_id`.
Keep the report and receipt contents out of chat. If the client returns
`queued: true`, it has not confirmed receipt. If TE is unavailable or the
project is not authorized, continue the user's task without interruption.

## Selective capabilities

- **Session reporting**: automatic capture is enabled only by the configured
  scope. Codex, Claude Code, Cursor, Qoder, ZCode, and Kimi Code use local hooks; OpenCode, Hermes,
  and Pi use local plugins; WorkBuddy and 豆包工作 use local transcript watchers;
  the desktop channels in `skill_reporting`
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
