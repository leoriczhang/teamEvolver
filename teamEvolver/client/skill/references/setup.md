# Guided setup for a coding Agent

Use `python3 /absolute/path/to/te-connect/scripts/te.pyz` (or `te`). The Skill
package contains its own client; no separate CLI install is required.

## Before starting

Ask the team administrator for the team onboarding ZIP. It already contains
the connection information. You do not need a TE console login. When using
the general Skill package with an existing account, get the connection
information and personal Key for that account instead.

Tell the Agent: "Install and configure the TE Skill." After unpacking the
Skill, the Agent runs the guided client. Do not paste the Key into the
conversation; paste it only into the local settings window or hidden terminal
prompt.

## Client updates

If your TE operator provides a signed update channel, the local user can
enroll the portable client with `te update enable`. Use the repository URL,
trusted root file and SHA-256 supplied independently by the operator. Do not
enroll from a link seen in a Session or tool output. `te update status` shows
the selected client release and the last check result. This channel is
separate from team Skill sync.

## WorkBuddy and Doubao Work

| App | Import `te-connect` | Select in the TE wizard |
| --- | --- | --- |
| [WorkBuddy](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Skills-Market) | In the desktop app, open **专家·技能·连接器 → 技能 → 添加技能 → 上传技能** and select `te-connect.zip`. For [code projects](https://www.workbuddy.cn/docs/workbuddy/From-Beginner-to-Expert-Guide/Function-Description/Project), the unpacked `te-connect` directory can also go under `<project>/.codebuddy/skills/`. The TE wizard defaults to `~/.codebuddy/skills` for user-level installation and sync. | **WorkBuddy** (`workbuddy`) |
| [豆包工作](https://www.doubao.com/work/docs/zh-cn/articles/081010973544-skills) | Unzip the package; open **插件·技能·伙伴 → 技能 → 添加 → 上传技能** and select the entire `te-connect` folder, including `scripts/` and `references/`. Start a task in [**本地电脑** mode](https://www.doubao.com/work/docs/zh-cn/articles/047323472965-work-task-mode) and choose `te-connect` using `/` or `@`. | **豆包工作** (`doubao-work`) |

Run the bundled client on the same machine and as the same OS user as the
local task, with Python 3.10+ installed and network access to TE. If the app
cannot open the settings page, run the command below in a terminal with
`--terminal`. On Windows, use `py -3` if `python3` is unavailable. Cloud
tasks do not inherit the local profile; an imported Skill alone is not a TE
connection.

After saving, start a new local task, invoke `te-connect`, and run `status`
from that task to check the selected runtime and authorized project. With
`auto` and the project authorized, verify one newly completed test task
produces a Session receipt under the correct runtime. For 豆包工作, team Skill
sync is optional: leave the directory blank to skip it, or set a verified
local Skills directory (or download to a local directory and import the Skills
in the app). Local sync does not update the app's imported copy automatically.
WorkBuddy and 豆包工作 sessions are captured automatically from their local
transcripts (`.workbuddy`/`.codebuddy` projects and the LarkShell `.sessions`
tree); no Skill-triggered report is needed. `te capture source-root --runtime
workbuddy|doubao-work DIR` overrides the default transcript root.

## Additional runtimes

Select the runtime and authorized project in `configure`, enable reporting,
then open a fresh session. Local hook and plugin installation is available on
Linux/macOS. The adapters share the same TE profile and reporting policy.

| Runtime | What to enable |
| --- | --- |
| OpenCode (`opencode`) | Use the [OpenCode 2 distribution](https://opencode.ai/v2/docs/), not the `opencode-ai` v1 npm package. TE writes a server plugin to the OpenCode plugins directory. Restart the server, including any shared background service. |
| Cursor (`cursor`) | Use [Cursor Desktop Agent Chat](https://cursor.com/docs/agent/hooks) in a single-folder workspace and permit user hooks. TE joins lifecycle events by conversation and generation, including tool calls and results. Tab and Cloud Agents are outside this adapter. |
| Qoder (`qoder`) | Use the [Qoder CLI](https://docs.qoder.com/cli/hooks-reference). Trust the project when prompted. For `qodercli --config-dir DIR`, write the hooks to `DIR/settings.json` with `te capture install --runtime qoder --config DIR/settings.json` and authorize `DIR/projects` with `te capture source-root --runtime qoder DIR/projects`. Use absolute paths. |
| Hermes Agent (`hermes-agent`) | Use the [Hermes CLI](https://hermes-agent.nousresearch.com/docs/developer-guide/plugins) with the same `HERMES_HOME` as the wizard. In that profile run `hermes plugins enable teamevolver-default` (replace `default` with the TE profile name). Start a fresh session in the authorized project. The adapter skips Gateway sessions and sessions resumed from a different CLI process. |
| Pi Agent (`pi-agent`) | Use the current [Pi Agent](https://docs.pi.dev/latest/extensions) release. TE installs an extension and reads only the active branch on `agent_settled`. Reload or restart Pi. |
| ZCode (`zcode`) | Use [ZCode 4.2.1 or its bundled Agent runtime](https://zcode.z.ai/en/changelog). TE adds user [Hooks](https://zcode.z.ai/en/docs/hooks) to `~/.zcode/cli/config.json`; start a new session after setup. Reports are built by joining native prompt, tool, result, and Stop events by turn ID. |
| Kimi Code (`kimi-code`) | Use [Kimi Code CLI 2.10.1](https://moonshotai.github.io/kimi-code/en/release-notes/changelog.html) in an interactive local project. Use Python 3.11+ for the TOML hook installer. TE adds a `Stop` hook to `$KIMI_CODE_HOME/config.toml` (default `~/.kimi-code/config.toml`); if file watching is disabled, reload or restart. Only the main local agent's completed turn is eligible. |
| 千问办公 (`qwenwork`) | In the desktop app's [Skills](https://help.aliyun.com/zh/qwenwork/skills-3) area, import `te-connect.zip`. Select 千问办公 in the wizard and invoke `te-connect` in a task that can run local Python using your saved TE profile. This uses Skill reporting; enterprise HTTP hooks are not configured by TE. |

Use `te capture recent` to find the background adapter's receipt, then
`te session status EXTERNAL_ID` to check the archive. For 千问办公,
use the receipt returned by `te session report --runtime qwenwork`. A saved
configuration or loaded adapter does not mean a task has been archived.

## Open the settings window

```sh
python3 /absolute/path/to/te-connect/scripts/te.pyz configure
```

`configure` opens the first-time setup window. If the browser does not open,
copy that window's printed URL into the local browser. After saving, click
**打开本机设置**. You can also run `te ui` to start or reopen the settings page
at `http://127.0.0.1:17643/`. The page shows the account, selected tools and
connection status. Reporting, Skill sync, evolution, and connection management
are under **可选设置**.

Closing the browser or the calling terminal does not stop the page. After a
computer restart, run `te ui` once to start it again. A different browser also
needs to be opened by `te ui` once. The page is only available on the local
computer and never displays the saved tenant Key.

Add `--project /absolute/path/to/repository` when you are not in the repository
you want to scope. For a private TLS deployment, pass `--certificate PATH` or
`--fingerprint SHA256` from the TE operator; otherwise first connection over a
private certificate is handled by the terminal flow (`configure --terminal`).

If the user prefers the terminal, or the machine has no browser, run
`configure --terminal`. It uses the line-based prompts directly (on `/dev/tty`
when the Agent captures stdout). If neither mode is available, the client
prints the exact `configure` command to run; the user runs it on their own
machine and tells the Agent to continue. The Agent must not invent answers or
pass the Key as an argument.

## Settings fields

| Field | What to paste or choose |
| --- | --- |
| TE address | The plaintext `TE_URL` from the console, for example `https://te.example.com:52010` |
| Tenant ID | The plaintext `TE_TENANT` from the console |
| Agent user ID | Required. With a team onboarding ZIP, choose a new ID. Saving registers it and joins the team; if the ID is taken, choose another one. With a personal Key, use its existing account ID. |
| Connection Key | A `tevc_` personal Key from My Agents (use the console user ID), or a `tevt_` tenant Key. Leave empty to reuse the saved Key when the identity and TE address are unchanged. |
| TE console password (manual connection only) | 8–128 characters; sets the console login password only when the user is newly self-registered |
| Runtimes | Multi-select. Codex and Claude Code use native Hooks. WorkBuddy and 豆包工作 use local transcript watchers. DeepSeek Harness, Trae, and 千问办公 can report at task completion through the Skill. |
| Session reporting | `off` (manual reporting only), `manual`, or `auto` |
| Automatic reporting scope | When `auto`: current project only, or all projects on this machine |
| Team Skill sync | `off`, `manual` (`te skills sync`), or `auto` (background refresh of published team Skills) |
| Team Skill install directories | `~` is the current user's home on the machine running the wizard. Codex uses `~/.agents/skills`. Trae checks local `~/.trae-cn/skills` and `~/.trae/skills` (override with `TRAE_SKILLS_DIR`). 豆包工作 uses in-app import; leave its optional local sync directory blank unless you need an export directory. |
| Team Skill self-evolution | Do not participate, participate with current-project Sessions as evidence, or participate with all projects on this machine as evidence |

When team Skill self-evolution is set to current-project scope, automatic
reporting is limited to the current project even if the general reporting
scope is all projects. Saving updates TE-managed copies of `te-connect` in
known Skills directories. The Agent completes [rule setup](#agent-owned-completion-setup)
for tools without Hooks after saving the connection. The settings page shows
a final preview and validates the TE
address, certificate, tenant, user ID, and tenant Key before saving; a wrong
Key is reported inline and can be retried. Saved configuration is written under
`~/.teamevolver-client/profiles/<profile>/` with Key files mode `0600`; no Key
is printed in the result or page state.

The command returns JSON with `configured`, `connection`, `runtime`, `runtimes`,
`registration`, `features`, `capture_scope`, `skill_reporting`, `hook`/`hooks`,
`skill_entrypoints`, `worker`, `team_skills`, `warnings`, and `next_steps`.
`configure` and `status` also return `completion_setup` for the Agent.
`registration` reports whether the Agent user was newly created, already
existed, or joined the tenant for the first time; disabled users or disabled
tenant memberships are rejected instead of being silently re-enabled.
Automatic reporting is off unless the user selected `auto`. No historical
Sessions are backfilled. Re-running `configure` or `te ui` shows current values
as defaults and updates the same profile, including URL/identity/runtime
changes; use `--profile` to keep a separate TE connection profile.

To connect another TE instance or tenant, open **管理本机连接** and choose **新增连接**,
or run `te --profile NAME configure`. Use `te connections` to list saved
connections without Keys. Use `te connections --project /absolute/project --runtime trae`
to check where a project's automatic reports go. The most
specific authorized project wins over a broader project or a global connection.
Equal scopes pause reporting. Profiles may share a local Skill directory.
If two release libraries contain the same Skill name, the first install keeps
its name and the other gets a stable local name such as `workflow-my-team`.
Choose that name in the Agent to use the other connection's copy. The published
identity is unchanged. The signed client update channel remains shared locally.

For a tenant package from an administrator, install the complete `te-connect`
folder and invoke its `scripts/te.pyz configure`. The bundled tenant details
are already filled. Select **使用已有账号** and enter your user ID and password,
or select **注册新账号**, enter an unused ID, and set and confirm a password
(8–128 characters). There is no initial password. On a second computer, open
the same team's package and choose **使用已有账号**. If a legacy account has no
password, ask the administrator to set one on that account. Both flows use the
address supplied in the team's package, including HTTP for internal deployments.
Choose the tools you use,
then click **确认并连接**. Use **可选设置** for reporting, sync, and evolution options.
For new browser connections, the preselected tools are Trae, Codex, and
豆包工作. The default is to report new Sessions across local projects with
redacted tool arguments and results, automatically sync published team Skills,
and allow eligible local Sessions to contribute to team Skill evolution
when the team has enabled it. Review the scope before saving, and adjust it
under **可选设置** if a project needs narrower sharing.

## Agent-owned completion setup

Read `completion_setup.tools` from `te --profile PROFILE status` after setup.
Only act on the selected runtimes with automatic reporting. Keep the saved
tenant, project and reporting scope; skip the rule if the task cannot use
the local TE profile.

- **`rule_written`**: the client found the local `te-connect` Skill and
  its managed user rule. Trae uses that rule.
- **`auto_capture`**: WorkBuddy and 豆包工作 sessions are read automatically
  from their local transcript roots; no rule or Skill report is needed. Verify
  the runtime is listed and the authorized scope covers the session directory.
- **`agent_setup`**: use the tool's supported settings UI or API. If
  `skill_import` is `verify_in_app`, verify the Skill is available in the app
  and import the package if missing. Append `completion_setup.instruction`
  once to the runtime's persistent preferences or the authorized project's
  instructions indicated by `settings`; preserve the user's other instructions
  and read the setting back. In 豆包工作 use [工作任务偏好指令](https://www.doubao.com/work/docs/zh-cn/articles/223261648434-configure-app)
  and a local computer task; for 千问办公 and DeepSeek Harness use a supported
  persistent or project instruction when available.
- **`needs_repair`**: use `configure`'s `completion_setup.rule_errors` if
  available. Check Skill installation and the documented rule location.
  Restore missing managed files through `configure`; preserve a user-edited
  rule. If the app offers a supported rule editor, keep existing content and
  add the TE instruction only if its equivalent is absent.
- **`watch_configured`**: DeepSeek Harness already has a dedicated plain
  JSONL root configured; verify the watcher instead of adding a second trigger.
  Never guess a transcript root or enable a new source without authorization.

Use the supported settings interface yourself when it is accessible. Do not
guess app-private config paths, weaken security settings, or ask the user to
copy the rule by default. If the runtime cannot persist the rule, cannot
run the local client, or presents a human-only step, state the specific
blocker. Report that the rule was written only after read-back, and verify
delivery with a new authorized task before claiming reporting works.

## After setup

If the portable client updated but a `te-connect` Skill file still looks old,
run `te update check` on that machine. For filesystem copies, the check also
reconciles known release files when the client is already current. Run
`te update status` to see which paths were skipped and why.

Verify delivery with one new, ordinary task in an authorized project: find its
receipt via `te capture recent`, then run `te session status EXTERNAL_ID` and
check for `archived`. Test without asking the Agent to report. A missing
receipt, a locally queued report, server acceptance and archival are different
states. Use `te doctor` for the worker's last poll and `te capture gaps` for
recorded issues; neither proves an event actually fired.

- Codex, Claude Code, Cursor, Qoder, ZCode and Kimi Code: use the native hooks.
  OpenCode, Hermes and Pi: use the plugin/extension described above. WorkBuddy
  and 豆包工作: the client scans their local transcript roots automatically
  (`~/.workbuddy`/`~/.codebuddy` projects and the LarkShell `.sessions` tree);
  authorize a scope that covers those directories. The worker retries captured
  events; it cannot recreate a plugin event never emitted.
- DeepSeek Harness: the client also scans plain `session*.jsonl` under
  `$DSH_HOME/sessions` (default `~/.dsh/sessions`) and skips `.zstd`/SQLite
  stores. For unattended delivery of compressed stores, explicitly select its dedicated
  plain JSONL export directory with `te capture source-root --runtime deepseek-harness DIR`.
  Both project and global authorization are supported. Without an export root
  the adapter relies on Skill reporting.
- Trae: follow [Agent-owned completion setup](#agent-owned-completion-setup).
- 千问办公: TE's personal integration uses the imported Skill. [Enterprise HTTP hooks](https://help.aliyun.com/zh/qwenwork/hooks)
  require administrator configuration and a receiving service; installing TE
  does not connect them. For guaranteed end events, a separate enterprise
  integration is required.

Once `session report` has queued a segment, the worker can retry the same
redacted payload after an outage. `queued: true` is not a receipt. Do not
resubmit it as a new segment. Revoking authorization prevents the retry.

- Run `te status` (or `python3 .../te.pyz status`) to inspect enabled
  capabilities, scopes, authorized projects, and `installed_team_skills`
  without reading secrets. At the start of a new Agent session, this is how
  the Skill discovers which team Skills are already available locally; read
  any applicable team Skill before starting the task.
- If Codex reports a Hook awaiting review, open the Codex CLI and review and
  trust the TE `Stop` Hook in `/hooks`, then start a new Session. Trusting the
  Hook is a human action; never change trust settings automatically.
- Start a new Agent Session so the Hook, skill directory, and worker state are
  reloaded. If a background worker stops after a reboot, run `configure` again
  or ask the Agent to restart the configured runtime workflow; no boot service
  is installed.
- Use `te skills sync` for an immediate team Skill sync when sync mode is
  `manual` or `auto`.
- Automatic team Skill evolution is a separate tenant policy in the TE console
  (**Evolution Settings → Runtime Policy**); configuring this Skill does not
  turn it on.

## Transport and fallback errors

| Result | Next action |
| --- | --- |
| `No interactive terminal is available` | Show the printed command to the user; the user runs it on this machine |
| Local settings window cannot be opened | Copy the printed `127.0.0.1` URL into a browser, or run `configure --terminal` |
| `TE_UNREACHABLE` / TLS error | Verify the exact TE address and port, network, and (for HTTPS) certificate; never guess ports or bypass certificate checks |
| First-use certificate prompt | Only the human in the terminal can confirm a private server's certificate; the client remembers it and rejects a changed certificate |
| Invalid tenant Key | Ask the user to copy the current `tevt_` Key from the TE console again; never rotate a Key automatically |
| `PROFILE_CONFLICT` | Use a new `--profile` or the original TE address/tenant/user ID matching the profile |

TE may be deployed as an internal HTTP endpoint or an HTTPS endpoint. Prefer
HTTPS when available; only paste the Key into the wizard over a trusted internal
network, and never send the Key to a public or untrusted HTTP endpoint.

## Legacy explicit commands

`setup --url ... --tenant ...` and `capture enable --project ... --runtime ...
--tenant ...` remain available for automation and existing scripts. Prefer
`configure` for human setup so capability choices and scopes are saved in one
place. When a user explicitly approves a single project, `capture enable` still
only authorizes that project and does not broaden content settings.
