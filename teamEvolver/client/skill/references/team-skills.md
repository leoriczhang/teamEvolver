# Team Skills and self-evolution

## Sync published team Skills

The profile stores the team Skill sync mode and install directory chosen in
`configure` / the local settings window (`features.team_skills`, including
per-runtime `dests`). Modes:

- `off`: no team Skill sync is configured.
- `manual`: the user or Agent runs a sync when needed.
- `auto`: the local background worker refreshes published team Skills
  periodically; results are recorded in `skills-sync.json`.

Commands:

- `te skills list`: list published team Skills and versions.
- `te skills sync`: sync all published team Skills into the configured
  directory (supports `--dest` and `--preview`).
- `te skills pull --name NAME --runtime RUNTIME`: preview or install selected
  Skills with full verification.

Installs are tracked in the profile's managed index. The client refuses to
overwrite an unmanaged Skill or a locally changed managed Skill, and verifies
the bundle tree hash before replacing files. Never manually edit a managed team
Skill to silence a conflict; report the conflict and keep the user's copy.
On a full sync, an explicit deletion or merge notice removes an older, unchanged
installation from this profile. A missing catalog entry alone does not remove it.

## Participation in team Skill self-evolution

`features.evolution` records whether this profile participates and its scope:

- `none`: reported Sessions are not intended as evolution evidence.
- `project`: only Sessions from the configured current project are used as
  evidence; automatic reporting is limited to that project when participation
  is enabled.
- `global`: Sessions from all authorized projects on this machine may be used as
  evidence.

Sessions become evidence only after they are reported (automatically by the
configured Hook/worker, by Skill-triggered reporting in Trae and other coding
Agents, or manually after preview and confirmation) and archived by TE. Actual
team Skill usage is verified from reads of the real installed
`SKILL.md` files, so keep installed team Skills intact and let the Agent read
them when using them.

The TE console's tenant-level automatic evolution switch and publication policy
are separate from this client configuration. If the user asks why no new
candidate appeared, point them to the TE console (**Evolution Settings → Runtime
Policy**) and show the configured profile status; do not claim evolution is on
merely because reporting is enabled.
