# Skill Evolution and Publishing

TE uses real Sessions as evidence. After collection or reporting, the Worker normalizes, splits when needed, analyzes and archives them. The console shows when a Session happened and when it was ingested. After collection or acceptance, check the analysis in **Evolution → Sessions**.

For API calls and read-back steps, see [Evolve, Evaluate and Publish](../api/05-operations.md#3-evolve-evaluate-and-publish).

## From Session to Candidate

- In **Settings → Evolution Settings → Run Policy**, check the eligible Session count, minimum independent Session and user counts, and the manual or automatic evolution policy. **Run Evolution Now** starts one batch.
- Skill evolution gathers evidence by relevant Skill and proposes changes. A group can still be skipped after meeting the minimum counts. See **Operations and Audit → Evolution Audit** for the reason.
- Experience distillation can run independently. See the [three trigger modes](../guides/01-configuration.md#how-do-the-three-experience-distillation-modes-differ). Notes live in `references/experience/` inside the Skill, with an entry in `SKILL.md` pointing to notes by use case. They go into the same Skill's pending Candidate and ship with its new version.

## From Candidate to published version

Open **Evolution → Candidates** to inspect sources, file diffs and [validation evidence](./04-true-replay.md). Automatic evolution and automatic publication are separate settings. Check publication results for the version in use.

- **Keep selected changes:** When a pending Candidate has independent change groups, select the ones to keep under **Changes**. Supporting files in the same group stay together. Preview the combined diff, then apply the selection. This saves a new revision of the same Candidate, records the omitted changes, and clears the previous validation. The published Skill stays the same. Validate the new revision before publishing. Candidates without reliable groups are reviewed as a whole.
- **Publish based on validation:** Changes limited to Markdown in `references/experience/` can use reference note checks. Changes to other files, including `SKILL.md`, require full A/B Replay under this path. Recheck validation whenever the Candidate changes.
- **Confirm publication manually:** This records who confirmed it, their reason, the content's origin and the actual Replay verdict for that revision. Operators can record a decision when Replay failed, was inconclusive or did not run. A revision created by applying selected changes must complete its applicable validation first. Files and the publication baseline are still checked. Manual publication does not count as a Replay pass.
- **Confirm the rollout:** Check **Evolution → Publication History**. Custom Agents [pull their Skills](../api/04-skill-sync.md); for MA, verify the cloud version and selected member bindings as described in [MA Integration](../agent-integrations/02-managed-agents.md).
