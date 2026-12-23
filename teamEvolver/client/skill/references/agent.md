# Agent workflows

- Start with `te status` to see configured capabilities, scopes, configured
  runtimes, `skill_reporting`, `installed_team_skills`, and authorized projects.
  It does not upload content and never prints a Key. At the start of a new
  session, if `installed_team_skills` contains a Skill that applies to the
  task, read that installed `SKILL.md` before working. `te doctor` additionally
  verifies the saved connection and local capture status.
- `te session status EXTERNAL_ID` reads the user's receipt and its archive IDs,
  including children if splitting occurred. `accepted` is not analysis success.
- **Skill-triggered reporting**: follow [Task completion reporting](../SKILL.md#task-completion-reporting)
  for the trigger, routing, authorization, and payload.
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
