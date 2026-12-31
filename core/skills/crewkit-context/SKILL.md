---
name: crewkit-context
description: Resume work or investigate unknown scope across modules. Do not use for known direct file edits.
---
Inputs are the request, .ai/project.json and current task evidence.
Read acceptance and existing packet. For a dependency-sensitive task (.ai/policies/code-graph.md) run python .ai/scripts/graph.py ensure once, record the verdict in packet context.graph and use impact for cross-component questions; otherwise skip the graph. Missing, stale or unavailable means source search, disclosed. Verify edges in source and tests. Delegate a bounded trace to explorer only for complex unknowns.
Follow .ai/policies/routing.md and .ai/policies/delivery.md. Delegate only for required independence or a scoped specialty. Workers never redelegate.
Return references, affected boundaries and unknowns. Pause affected work on conflicting requirements or unsafe data access.
