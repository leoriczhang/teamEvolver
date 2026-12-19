# Operator workflows

`te manage --help` lists named workflows; `te manage DOMAIN --help` lists its
actions and input flags. Use TE's API guide or the selected server's Swagger
for body fields. `--preview` is local and must not be described as a remote
validation. Use `--wait` for an accepted job, then read the domain result.

| Request | Workflow |
| --- | --- |
| See qualifying Evidence, generate a candidate, or distill experiences | `evolution preview`, `run` or `experience`, then `result`; inspect source Sessions |
| Review or release a Candidate | `candidate list`, `show`, optionally `preview-changes`/`apply-changes`, `evaluate`, then read `show` again before `publish` |
| Compare or restore a Skill version | `skill versions`, `rollback` creates a candidate; review, validate and publish separately |
| Build a regression or validate a new method | `dataset`, `replay`, then read the Checklist, artifacts and actual comparison verdict |
| Operate mining | `mining` for Skill/knowledge jobs |
| Diagnose or configure TE | `jobs`, `workbench`, `setup`, or `ma`; inspect current config and revisions before any write |

Automatic Skill evolution is a tenant policy, separate from local Session
reporting. If asked for both, configure authorized project reporting first
using [setup.md](setup.md) or the guided configure wizard. For the tenant policy,
send the user to the selected TE instance's **Settings > Evolution Settings >
Runtime Policy > Automatic Skill evolution** to check and save it as a tenant
admin. Append `/?view=evolution-settings&settings_tab=policy&tenant=TENANT_ID`
to the verified TE base URL using the URL-encoded tenant ID. Do not make the
user run `manage evolution settings` as an onboarding step or ask them to share
console credentials. Do not infer the switch is on, change validation or
publication policy, or trigger a run just because they asked to enable scheduling.

Pass the exact tenant/profile, resource ID and revision; show the evidence range,
validation method and relevant differences before an operator confirms. Do not
infer a replay passed from a successful job. Report unavailable dependencies
(e.g. missing Replay Adapter or OpenViking) without claiming an equivalent result.
A MA setup requires the configured analysis model to pass an actual call before
creating the connection. Analysis model platform and MA platform are separate
choices. Use the TE MA documentation for first-time setup and Evidence preview.
