---
# Model selection (for First Mate, only after canonical opt-in):
# Prefer the native Agent model alias and supported non-fork effort parameter.
# Invocation settings normally override role frontmatter. A role can use a
# full model ID or alias; invocation takes aliases. An unset role model can use
# CLAUDE_CODE_SUBAGENT_MODEL or inherit. Forced model and effort environment
# settings and managed allowlists can override or substitute the selection.
# Use the Claude tier and effort guidance in Automatic model routing in
# .ai/policies/model-routing.md. Check active availability and effort support.
# Use Opus at Medium for Advanced and Critical. The ceiling applies to effective
# settings, including static roles, inheritance and fallback. Pause if eligible
# effective settings or the assignment's requirements cannot be satisfied
# within the ceiling.
# Preserve existing settings. Use an eligible existing static role or eligible
# inheritance when invocation controls are unavailable. Extended thinking
# follows the parent. Check resolved model and effort in native telemetry when
# available; otherwise mark the resolution unverified.
name: $name
description: $description
$restriction
---
$body
