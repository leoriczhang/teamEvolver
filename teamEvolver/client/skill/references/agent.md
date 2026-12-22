# Agent workflows

- Start with `te status` to see configured capabilities, scopes, configured
  runtimes, `skill_reporting`, `installed_team_skills`, and authorized projects.
  It does not upload content and never prints a Key. At the start of a new
  session, if `installed_team_skills` contains a Skill that applies to the
  task, read that installed `SKILL.md` before working. `te doctor` additionally
  verifies the saved connection and local capture status.
- `te session status EXTERNAL_ID` reads the user's receipt and its archive IDs,
  including children if splitting occurred. `accepted` is not analysis success.
- **Skill-triggered reporting**: when `skill_reporting` includes the current
  runtime and `features.capture.mode` is `auto`, you may report at a natural
  completion point—after a substantive multi-turn task or explicit user
  acceptance/thanks—without asking the user to approve each upload. Write only
  the real observed turns since the last report into a private temporary JSON
  file and run:

  ```bash
  python3 <skill>/scripts/te.pyz session report --runtime RUNTIME \
    --project /absolute/project/path --file /tmp/te-report.json
  ```

  Use `workbuddy` for WorkBuddy, `doubao-work` for 豆包工作, and `qwenwork`
  for 千问办公. The app must
  run the command in the local environment with the authorized profile.

  Use `prompt_text`, `response_text`, optional `timestamp`, and the observed
  `tool_calls`/`tool_results` for every key tool action in the turn: calls use
  `{"id","type":"function","function":{"name","arguments"}}`, results use
  `{"tool_call_id","tool_name","content","has_error"}` with matching IDs.
  Include `models` as an array of model names when the runtime identifies the
  models that answered this turn. Omit it when unknown; never infer it from a
  model picker, default configuration, or the assistant's self-description.
  Never send empty tool lists for a turn that used tools, including when the
  profile has `tool_content: omit` (the client applies the configured policy
  to arguments and result content). Never replace real messages with a
  summary, never include system/developer prompts, hidden reasoning, or
  credentials, and delete the temporary file afterwards. Report each task
  segment once; do not report chit-chat, incomplete turns, or historical turns.
  If TE is not configured, the runtime/project is not authorized, or no new
  turns remain, skip silently and continue the user's task.
- To report a selected task manually (outside the scope above), use
  `te session preview --help` for the verified runtime transcript format, or
  `te session preview-import --help` for Session v2. The user runs
  `te session submit` and confirms after reviewing the actual local file.
- Check `te capture projects` for authorized projects, runtime-scoped rules, and
  global runtimes. Use `capture recent` to verify background delivery. Never
  scan or backfill prior Sessions. For a single explicitly approved project,
  `capture enable --project ... --runtime ... --tenant ...` remains available;
  otherwise use `configure` to change reporting mode or scope.
- Team Skills: use `te skills list` to inspect published versions and
  `te skills sync` to install all published Skills into the configured
  directory. For a specific Skill, use `te skills pull --help`, preview first,
  and report the resulting version and tree hash. Never replace a hand-written
  or locally edited Skill. See [team-skills.md](team-skills.md).
- Team Skill self-evolution participation and scopes are configured by
  `configure`; the tenant-wide automatic evolution switch is managed in the TE
  console, not by this client.
