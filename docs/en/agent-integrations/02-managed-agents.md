# Connect a ModelArk Managed Agent

TE discovers members and custom Skills through the entry Agent and collects completed Sessions. Business tasks keep running in the original ModelArk Agent. Volcengine and BytePlus are supported; the analysis model and MA can use different platforms.

For API-based setup, follow [Management API: Integration to Publication](../api/05-operations.md).

## Create a connection

**Members and Skills** reads `agents` for `coordinator` and enabled `subagents.predefined_agents` for `multiagent_20261001`. Discovery follows nested members of the newer mode; a coordinator referenced as a member is a leaf. Self and Inline Agents inherit their creator’s Skills and have no separate bindings to list.

1. Select the target tenant and open **Settings → Integration Center → MA Collection**. For the first connection, save and successfully test the analysis model on this page.
2. Click **New Connection**, choose the MA platform, and enter a connection name, entry Agent ID, and MA key. TE fills in the endpoint and reuses the saved tenant key. If it cannot load the key, enter the existing key or look it up in **Runtime Push** on the same page.
3. Click **Save and Discover Resources** and wait for the connection to show **Ready**. Check the member and Skill bindings under **Members and Skills**, and verify collected records under **Session Collection**. You can enable automatic Skill evolution for the current tenant on this page; validation and publication settings remain separate.

The default endpoints are `https://ark.cn-beijing.volces.com/api/v3` for Volcengine Beijing and `https://ark.ap-southeast.bytepluses.com/api/v3` for BytePlus Singapore. Use **Advanced Settings** for a different region or gateway. TE usually detects the environment from a recent business Session. If no Session exists yet, you can provide an initial Environment ID in **Advanced Settings**.

Under **Evolution → System Prompt**, select an entry Agent. Edit its existing Prompt or generate suggestions from Sessions or the normalization template. Suggestions for identical Prompt text appear in one review even if the Agent version changed only due to a Skill binding. Expand the diff, select changes, and verify the combined text. Publishing creates one MA Agent version and reads its Prompt and version back. An older draft cannot overwrite a newer live Agent version.

Collection, discovery, reconciliation and publication remain mutually exclusive on the same connection. While the connection is held, Workers skip pending jobs for it instead of repeatedly claiming them. Long collection batches can save progress and yield between Sessions, then resume the same page. This is TE scheduling, not cloud rate limiting. An individual Session is not forcibly interrupted.

## Use isolated Replay

New connections enable **Isolated MA True Replay** by default. Adjust it per connection under **Evolution Settings → Replay and Publication**. TE reads source runtime configuration and Vault references. Each case still needs the relevant materials and working tools. Cases that called a custom tool without an executor may be blocked. Check the Candidate's execution record for the outcome.

The entry Agent defaults to the model recorded in each source Session. To override it, select the connection, refresh the model list, choose a version and save. The list intersects versions visible to the connection's MA key with the platform's published MA model versions. Visibility does not guarantee inference permission or quota. New isolated executions use the selected model with its defaults; child Agents, the judge and historical baselines are unchanged. Check the actual model ID in the execution snapshot. Select the source Session option to restore the default.

When a connection required for Candidate validation has MA Replay turned off, the Candidate page disables starting or rerunning validation and names the connection. Follow the settings link to that connection, enable Replay, then return to the Candidate to run it. Past results remain readable. Changes confined to reference experience Markdown still allow lightweight checks.

## Confirm publication and bindings

ModelArk is authoritative for MA Skill content and versions. Check **Integration Center → MA Collection → Publication History** for the result, then **Members and Skills** for the latest cloud version and the version bound to each target member. Existing Sessions retain their original configuration; new Sessions see the applied version.

If a new cloud version already exists, recheck the Candidate baseline and diff. To restore content, open the Skill in **Agent Context → Skills → Versions**. If the target version offers rollback, create a rollback Candidate, then validate it, publish it and verify member bindings.
