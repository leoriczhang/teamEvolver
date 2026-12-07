# For users: your first MA Skill improvement

> **Keep using your Ark Agent for real work. teamEvolver uses completed Sessions to propose a Skill change. Review the evidence and the diff before deciding whether to publish.** Keep publication manual for the first run.

## Hand setup to a coding agent

On first setup, choose a platform twice: where the analysis model runs and where the MA lives. Each choice fills its own default URL for Volcengine Beijing or BytePlus Singapore. The two choices can differ.

If you already have an MA connection and the analysis model has passed its test for that tenant, skip to the walkthrough. Otherwise give a coding agent with access to this checkout the following request:

> Follow `docs/agents/ma/for-agents-ma-local-setup.md` to start teamEvolver locally without OpenViking. Select my tenant, configure its analysis model and wait for a successful model test before connecting my Ark MA. Keep publication manual. Tell me where to enter the key. Return the console URL, tenant, entry Agent, connection status and model test result.

Select the tenant and open Model Settings. Save the model ID, API base URL and model key, then run the test. Only create the MA connection once the test succeeds: the Worker can start analyzing existing Sessions as soon as MA is connected. Enter the entry Agent ID and **MA Key**, then check that the connection is ready. You can reuse the Ark key if it grants both permissions, but enter it in both settings. The tenant key is separate. See the [deployment runbook](../../agents/ma/for-agents-ma-local-setup.md) for commands.

## Follow a real task

Before the first evolution, ask the deployment agent to show the five most recent Skill versions, the date corresponding to midnight seven days ago, and how many Sessions match both bounds. Adjust and confirm before saving. For example, “v55 or newer, starting at midnight November 29” also admits future v60 Sessions and keeps the same start date. Both manual and scheduled evolution use the saved range. Matching a range does not guarantee a candidate.

Suppose two colleagues ask MA to prepare weekly reports. Both have to ask again for the source of the figures. Their Sessions might support a change to the reporting Skill: cite the source of each key figure. The system can also decide there is insufficient evidence.

| Step | Who | Action and completion check |
| --- | --- | --- |
| 1. Do the work | Business user in Ark MA | Complete the task normally, including corrections. Let the main Session and its child threads finish. No reporting hook is needed. |
| 2. Find the evidence | Worker collects and analyzes; administrator checks | Find the Session in the MA connection’s collection tab. To collect a specific Session, enter its ID and request collection. In the dashboard, check which Skill was actually used and where the user had to ask again. Collection alone does not establish value. |
| 3. Generate a proposal | Administrator or scheduled Worker | In manual mode, trigger evolution from the evolution pipeline. Open the dashboard’s evolution audit to see whether the group produced a candidate or was skipped. Inspect the diff in candidate review. The live Skill is still unchanged. |
| 4. Review the change | Worker validates; administrator reviews | Start evaluation if needed. Do the cited Sessions support this rule? Is the change limited to reporting? Evidence review checks support without executing the Skill. Candidate execution runs the new version on a case. Full A/B runs both versions on the same task. |
| 5. Publish and verify | Administrator decides; Worker writes to Ark and reads back | Publish according to the validation result, or keep the candidate open. Confirm success in the MA release history and check the version actually bound to the target member. Try a new weekly report and see whether it cites sources. Existing Sessions keep their snapshots. |

## When a step appears stuck

- **Many Sessions queued, only two being analyzed:** new tenants run up to two Session analyses at once by default. As a tenant administrator, select the tenant, open Members and Access → Tenant Execution Capacity, set Session Analysis to a value from 1 to 32 (for example, 5), and save the capacity settings. The Worker picks up queued tasks at the new limit after about five seconds, without a restart or resubmission. Model concurrency separately limits simultaneous model requests. Failed analysis jobs still need to be retried.
- **Ready connection, no Session:** check the tenant, entry Agent and Session ID. Wait for child threads and request collection if needed. If collection succeeded but the formal Session is missing, check the analysis job and model configuration.
- **Sessions, no candidate:** read the grouping reason in the evolution audit. The default gate is two independent Sessions and two users per group; check the tenant’s settings. Extra turns in one task do not count as independent Sessions. Passing the gate does not turn a personal preference into a team rule.
- **Candidate, no new version:** check the verdict and publish policy. Evidence review does not prove runtime improvement. A queued publish does not prove a member is using the new version. If the Ark baseline has changed, reassess the candidate before publishing.

For replay requirements, version conflicts and rollback, see [MA integration](../agent-integrations/07-managed-agents.md) and [candidate validation and publication](../api/10-validation.md).
