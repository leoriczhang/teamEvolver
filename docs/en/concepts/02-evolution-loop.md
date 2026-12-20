# Skill Evolution and Publishing

TE uses real Sessions as evidence. After collection or reporting, the Worker normalizes, splits when needed, analyzes and archives them. The console shows when a Session happened and when it was ingested. After collection or acceptance, check the analysis in **Evolution → Sessions**.

For API calls and read-back steps, see [Evolve, Evaluate and Publish](../api/05-operations.md#3-evolve-evaluate-and-publish).

## From Session to Candidate

- In **Settings → Evolution Settings → Run Policy**, check the eligible Session count, minimum independent Session and user counts, and the manual or automatic evolution policy. **Run Evolution Now** starts one batch.
- Skill evolution gathers evidence by relevant Skill and proposes changes. A group can still be skipped after meeting the minimum counts. See **Operations and Audit → Evolution Audit** for the reason.
- Experience distillation can run independently. See the [three trigger modes](../guides/01-configuration.md#how-do-the-three-experience-distillation-modes-differ). Notes live in `references/experience/` inside the Skill, with an entry in `SKILL.md` pointing to notes by use case. They go into the same Skill's pending Candidate and ship with its new version.

## From Candidate to published version

Discovery requires a trigger, deliverable, acceptance criteria and references to Sessions the planner read. It compares the closest published route before creating a new one. Automatic team-library review can also propose consolidation when the catalog changes, even without new Sessions.

In **Evolution → Candidates → Consolidate Skills**, choose the team library or one MA connection. Keep an existing destination, or choose a new name and at least two sources. In MA these sources must be mounted in the same connection. A team library in a tenant with MA supports existing team destinations only. The activity list persists across navigation and shows running, failed and completed requests with their Candidates. An open MA merge Candidate can be given a new destination name from that list; its reviewed contents are carried forward, the previous proposal remains in history, and live bindings change only on publication.

Review the merged project, including its entry, code, references, configuration and assets. After staging, rebuilding or renaming a merge, TE checks other Skills in the same team library or MA connection for incompatible handoffs. It assesses each available package using its current draft or live version, anchors proposed edits to its original files, and stages just those edits in the caller's own Candidate. The merge detail lists staged proposals, compatible Skills and blocked checks; nothing is published by this scan. Use `POST /api/skill-consolidation/dependencies` with the open `candidate_id`, `revision` and original connection to check an earlier merge without rebuilding it. Use `POST /api/skill-consolidation/rebuild` to rebuild the main proposal, optionally supplying `feedback`.

Review or edit the proposed Candidate, inspect exclusions and compare model routing for available historical requests. Generating the Candidate does not change live bindings. A team-library publication retires the source routes and archives their Candidates. An MA publication mounts the surviving Skill on all affected members, removes the source references, and archives source Candidates after cloud readback. Native source resources and version history remain available. Changes to input versions or bindings stop publication. MA replay applies the merged bindings in the Candidate branch only.

When rejecting a Candidate, you can add a category and a short note. In **Settings → Evolution Settings → Evolution Pipeline**, tenant administrators can select **Evolution Blacklist** from the editable prompts to draft a shared prompt from recent feedback, review it, and save it as a version. The feature is off by default. Once enabled, new Skill evolution and experience distillation jobs include the selected version in their existing prompts. Disabling the feature or selecting another version affects only newly accepted jobs.

Open **Evolution → Candidates** to inspect sources, file diffs and [validation evidence](./04-true-replay.md). Automatic evolution and automatic publication are separate settings. Check publication results for the version in use.

- **Keep selected changes:** When a pending Candidate has independent change groups, select the ones to keep under **Changes**. Supporting files in the same group stay together. Preview the combined diff, then apply the selection. This saves a new revision of the same Candidate, records the omitted changes, and clears the previous validation. The published Skill stays the same. Validate the new revision before publishing. Candidates without reliable groups are reviewed as a whole.
- **Publish based on validation:** Changes limited to Markdown in `references/experience/` can use reference note checks. Changes to other files, including `SKILL.md`, require full A/B Replay under this path. Recheck validation whenever the Candidate changes.
- **Confirm publication manually:** This records who confirmed it, their reason, the content's origin and the actual Replay verdict for that revision. Operators can record a decision when Replay failed, was inconclusive or did not run. A revision created by applying selected changes must complete its applicable validation first. Files and the publication baseline are still checked. Manual publication does not count as a Replay pass.
- **Confirm the rollout:** Check **Evolution → Publication History**. Custom Agents [pull their Skills](../api/04-skill-sync.md); for MA, verify the cloud version and selected member bindings as described in [MA Integration](../agent-integrations/02-managed-agents.md).
