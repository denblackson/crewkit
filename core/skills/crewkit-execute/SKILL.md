---
name: crewkit-execute
description: Implement an approved change or regression fix. Do not use for exploration or unresolved design.
---
Inputs are the request, .ai/project.json and current task evidence.
Verify ownership and isolation in WORKFLOW.md. Reproduce failures. Add a failing behavior test when feasible. Apply one scoped procedure. Delegate bounded backend or UI only as permitted. Integrate and inspect diff.
Follow .ai/policies/routing.md and .ai/policies/delivery.md. Delegate only for required independence or a scoped specialty. Workers never redelegate.
Return scoped change, tests and risks. Pause affected work on scope collision, new dependency or contract decision.
