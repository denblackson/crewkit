---
# Model selection (for First Mate, only after canonical opt-in):
# A role here inherits the model and effort of the session that starts it, and
# an invocation has no verified model or effort control. Select an eligible
# session model first, from Automatic model routing in .ai/policies/model-routing.md.
# The Medium ceiling applies to effective settings, including static roles,
# inheritance and fallback. Pause if eligible effective settings or
# the assignment's requirements cannot be satisfied within the ceiling.
# Preserve existing settings. Without eligible inheritance use a new session
# with an eligible model. If the resolved model is not shown,
# mark the resolution unverified.
name: $name
description: $description
$restriction
subagent: true
mainAgent: false
---
$body
