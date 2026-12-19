# Your First MA Skill Evolution

Say your teammates use MA to write weekly reports and twice have to ask which table the figures came from. The reporting Skill may be missing a source citation step. Follow the workflow with real tasks and check whether TE identifies the issue and proposes an evidence-backed change.

## Connect and check Sessions

1. [Start the console](./01-quickstart.md), select the tenant, and configure the analysis model and connection as described in [MA Integration](../agent-integrations/02-managed-agents.md).
2. Complete tasks in MA as usual. Keep the follow-up questions, corrections and final results. Wait for the Sessions and their threads to finish.
3. Check **Integration Center → MA Collection → Session Collection**, then confirm the archived Sessions, actual Skill versions and rework turns in **Evolution → Sessions**. Collect a missing Session by its original ID if needed.

## Generate and validate a Candidate

1. Start with recent versions and recent Sessions for the same Skill. Verify the actual versions, when the Sessions happened and how many qualify. Use the tenant's configured evidence range and minimum independent Session and user counts.
2. Open **Evolution Settings → Run Policy**, review the batch preview, and click **Run Evolution Now**. If no Candidate appears, check grouping and skip reasons in **Operations and Audit → Evolution Audit**.
3. Open the change in **Evolution → Candidates** and check that the Session evidence supports citing a source for each key figure. Select [reference note checks or Replay](../concepts/04-true-replay.md) based on the files changed. You can keep publication manual for the first run.

## Publish and verify the version

After publishing based on the current validation result, verify the version and status in **Evolution → Publication History**, then confirm the version attached to the target member in **Integration Center → MA Collection → Members and Skills**. Start a new weekly report and check that important figures have verifiable sources. Historical Sessions retain their original configuration.
