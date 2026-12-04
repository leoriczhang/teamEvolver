# Experience notes in a Skill

Store usage notes and domain experience as Markdown in the Skill bundle's `references/experience/` directory. TE maintains a scene index at the end of `SKILL.md`, with a link and a description of when to use each note. Before choosing an approach or starting a specialist step, open all matching notes. The console can still read legacy casing; path conflicts are reported through the pending Candidate.

In the console, open **Agent Context → Experience Library**, then choose a Skill to read its published Markdown notes. Pending changes are marked in the candidate queue and can be reviewed in the file diff.

Tenant admins can select **Distill experience from Sessions**, enter 1–10 Session archive IDs, and choose a published target Skill. The Session detail view also offers a shortcut that pre-fills its ID. Distillation considers tool receipts, user feedback, and the assistant's approach. Recent tasks show drafts and source turns. If staging is blocked, admins can retry staging after resolving the cause.

Both automatic and manual distillation admit a Session with at least three qualifying user turns or explicit praise for a result already shown. Either condition is sufficient. Automatic continuations, system prompts, and bare “continue” messages do not count as turns. Polite acknowledgements alone do not count as praise. The model checks evidence, Skill scope, and actionability in the same distillation step. The Worker stages the notes, source turns, and index before formal planning, so they stay available if planning skips or times out.

The model compares proposals with existing notes during distillation and skips ideas already covered. When staging, the Worker checks the published version and pending Candidate for identical notes and only records the additional sources for duplicates. Staging does not wait for a separate model consolidation or review.

Automatic evolution records new source turns even when the note text stays the same. When a note has sources from at least two independent tasks, formal planning compares their opening requests and reads the note and original traces. Segments of the same MA Session count once. Repeated requests help distinguish more specific scenarios by the deliverable, subject, and visible outcome, but do not demonstrate that a practice worked. A new default step or required check still needs execution evidence.

Distilled notes automatically join the Skill's single pending Candidate. An admin publishes the whole Candidate as one version, either using the validation verdict or choosing Force Publish. Force Publish skips replay and records the operator decision; it still checks the package and live baseline. A replay from an earlier revision cannot approve a new revision. Related notes from the same source Session can be read together across Skills.

- Changes limited to Markdown files under that directory: show the diff and check the pointer, format, duplicates, and obvious credentials. A reviewer confirms the notes remain optional before publishing. No A/B replay is required.
- Other bundle changes, including adding or updating the index in `SKILL.md`, require full isolated A/B when publishing by verdict. An admin may explicitly choose Force Publish instead.
- To make a note a default step, required check, or automatic trigger, add the rule to `SKILL.md` and run full A/B. Remove a published note in the same candidate only if the formal rule covers it in full; keep any note that still contains distinct guidance.

The standalone experience library, Pattern compilation and sync are retired. Migration `026_remove_legacy_experiences.sql` removes the old tables, sync tasks and tenant sync configuration, preserving source Sessions, candidate history and replay evidence. Drain old workers and switch to code that no longer schedules sync. Record the former targets before applying the migration and clean up only verified OpenViking copies of the old sync.
