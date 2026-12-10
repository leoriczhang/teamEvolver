# Team Memory

Memory stores facts, preferences and background. Skills describe reusable procedures. OpenViking stores Memory content; TE tracks aggregation runs and changes.

## Personal and team scope

- **Personal Memory** belongs to a user in the current tenant. Agents can search, write and delete their own Memory through [Agent Context](../api/02-context-workspace.md).
- **Team Memory** is shared in a tenant. Cross-user aggregation can distill common knowledge from several users, and DreamCycle can maintain existing team Memory. Team Memory is read-only for ordinary Agents.

## Inspect Memory in the console

After connecting OpenViking, open **Agent Context → Memory Library**, then check the tenant and the relevant personal or team scope. Use Memory Replay to compare Agent behavior under different snapshots. The validation record and whether Memory was updated are separate results.
