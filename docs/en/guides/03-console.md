# Web Console

Select your tenant after signing in. Platform administrators manage users and tenants. Tenant administrators manage connections, models and evolution policy. Menus depend on permissions and enabled features.

## Find a page by task

| Task | Where to go |
| --- | --- |
| Inspect daily Sessions, Skill calls and experience reads | Tenant administrators can open statistics in **Workbench** and filter by Beijing date and MA connection |
| Review recent evolution | Evolution Calendar and Daily Evolution Report in **Workbench** |
| Check Sessions, Candidates, Replay and releases | **Evolution → Sessions, Candidates, Candidate Replay Records, Publication History** |
| Evolve or normalize the entry Agent's System Prompt | **Evolution → System Prompt**. Review the before and after text, publish, and verify the live version. |
| Inspect Skills, experience and context | **Agent Context → Skills, Experience Library, Memory Library, Resource Library** |
| Test Skill changes | **Agent Context → Skills → Versions**, open the Skill, then start an experiment from its current published version |
| Build or manage reusable datasets | **Validation → Datasets**; select a dataset directly in the Skills **Experiment** tab |
| Connect Sessions | **Settings → Integration Center** for MA Collection, Data Source Pull, and Runtime Push |
| Configure evolution | **Settings → Evolution Settings** for run policy, pipeline, models, Replay, and publication |
| Manage tenants and users | **Settings → Tenants and Users** for membership and capacity, with platform accounts and tenants shown according to permissions |
| Check jobs and skip reasons | **Operations and Audit → Runtime Status, Evolution Audit, Filter Audit**. Administrators can use **Task Logs** for failures and retries in the selected tenant. Platform administrators can also view Permission Audit and Tracing. |
| Turn materials into Skills or a knowledge base | **Skill Mining**, after configuring OpenViking |

In **Evolution Audit**, open the task's logs to filter by its ID. The console keeps key Worker events for 14 days without requiring Langfuse or storing prompts or response text. Expand an evidence extraction error to see the model, batch, finish reason and validation result. Logs from before this feature was enabled are unavailable.

## Evolution prompt versions

To rename the active custom version, click its name next to **Active version**, edit it and select **Save name**. Its version number stays the same and unsaved prompt edits remain in the editor. The built-in default cannot be renamed.

Select a prompt in **Settings → Evolution Settings → Pipeline**. After editing its text, check the version number and name beside **Save and activate**, for example `v3 · 2026-12-10`. The name defaults to today's date (UTC); you can edit it before saving. Numbers are separate for each prompt in each tenant. Renaming the active custom version preserves its number. Pre-existing custom text becomes v1.

Selecting a version previews it. **Use this version** or **Use built-in default** activates it without removing history or changing model settings. The built-in default follows the installed release. Newly accepted Skill evolution tasks pin the selected templates, numbers and hashes before entering the queue. These prompts control the evolution process; the MA Agent instructions under **Evolution → System Prompt** are separate.

## Workbench statistics

The default range is the last seven calendar days in Beijing time. Sessions are counted once on the day of the first user message. A collected MA Session that is awaiting archiving can appear under pending or missing records. Select a date, count, or ranking entry to open its Sessions, Candidates, or successful tool receipts. Admission, output, and publication are separate measures.

Skill calls and experience body reads are counted on the date of the successful event, currently for verifiable MA tool events. Missing usage evidence appears as a dash. Topic changes are counted from the point when change recording is enabled. Known Replay and explicitly marked tests are excluded.

The Worker generates the Daily Evolution Report each day at 23:00 Beijing time. The brief covers releases and changed Candidates still open at the cutoff over the preceding 24 hours, with one entry per Candidate for its final revision. Replay comparisons cover the preceding two days. The page opens yesterday's report by default. Changing the date or refreshing only reads saved reports.

## Mine source materials

Prepare documents in **Skill Mining → Knowledge Sources**. **Skill Mining** produces Skill files you can review in the job result. Add materials and notes for any outstanding evidence items and review again. **Knowledge Base Mining** compiles selected materials into a Wiki. Submit or publish the resulting files through the appropriate workflow; a finished mining job does not replace an existing Skill by itself.
