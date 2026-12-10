# Web Console

Select your tenant after signing in. Platform administrators manage users and tenants. Tenant administrators manage connections, models and evolution policy. Menus depend on permissions and enabled features.

## Find a page by task

| Task | Where to go |
| --- | --- |
| Inspect daily Sessions, Skill calls and experience reads | Tenant administrators can open statistics in **Workbench** and filter by Beijing date and MA connection |
| Review recent evolution | Evolution Calendar and Daily Evolution Report in **Workbench** |
| Check Sessions, Candidates, Replay and releases | **Evolution → Sessions, Candidates, Candidate Replay Records, Publication History** |
| Evolve or normalize the entry Agent's System Prompt | **Evolution → System Prompt**. Review the before and after text, publish, and verify the live version. |
| Inspect Skills, experience and context | **Agent Context → Skill Versions, Experience Library, Memory Library, Resource Library** |
| Build datasets and test Skill changes | **Experiments and Datasets → Datasets, Experiment Workbench** |
| Connect Sessions | **Settings → Session Intake** for MA Collection, Data Source Pull, and Runtime Push |
| Configure evolution | **Settings → Evolution Settings** for run policy, pipeline, models, Replay, and publication |
| Manage tenants and users | **Settings → Tenants and Users** for membership and capacity, with platform accounts and tenants shown according to permissions |
| Check jobs and skip reasons | **Operations and Audit → Runtime Status, Evolution Audit, Filter Audit**. Administrators can use **Task Logs** for failures and retries in the selected tenant. Platform administrators can also view Permission Audit and Tracing. |
| Turn materials into Skills or a knowledge base | **Skill Mining**, after configuring OpenViking |

In **Evolution Audit**, open the task's logs to filter by its ID. The console keeps key Worker events for 14 days without requiring Langfuse or storing prompts or response text. Expand an evidence extraction error to see the model, batch, finish reason and validation result. Logs from before this feature was enabled are unavailable.

## Workbench statistics

The default range is the last seven calendar days in Beijing time. Sessions are counted once on the day of the first user message. A collected MA Session that is awaiting archiving can appear under pending or missing records. Select a date, count, or ranking entry to open its Sessions, Candidates, or successful tool receipts. Admission, output, and publication are separate measures.

Skill calls and experience body reads are counted on the date of the successful event, currently for verifiable MA tool events. Missing usage evidence appears as a dash. Topic changes are counted from the point when change recording is enabled. Known Replay and explicitly marked tests are excluded.

## Mine source materials

Prepare documents in **Skill Mining → Knowledge Sources**. **Skill Mining** produces Skill files you can review in the job result. Add materials and notes for any outstanding evidence items and review again. **Knowledge Base Mining** compiles selected materials into a Wiki. Submit or publish the resulting files through the appropriate workflow; a finished mining job does not replace an existing Skill by itself.
