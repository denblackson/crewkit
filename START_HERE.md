# CrewKit - Quick Start

Your AI crew. Your engineering workflow.

Use this prompt to initialize CrewKit in any new software project with Codex or Claude Code.

## Initialization prompt

Open your new project in your AI coding assistant, then copy everything in the block below into the chat.

```text
Initialize CrewKit (the AI Engineering Framework, AEF) in my current project.

Framework repository:
https://github.com/denblackson/crewkit

Instructions:
1. Retrieve the framework repository using the available Git and GitHub tools. If authentication is required, ask me to authenticate; never ask for credentials in chat.
2. Read SETUP.md from the framework repository and follow its Adaptive Bootstrap procedure.
3. Detect the current project's technology stack, operating system, available development tools and AI provider.
4. Configure the relevant AEF skills, agents, policies and adapters for this project.
5. Use the Single AI execution profile by default. Enable Multi AI only if I explicitly ask for it.
6. Configure the AI provider I am currently using. Preserve any existing provider configuration.
7. Prefer existing tools. Do not install dependencies, change global settings or enable additional integrations without my approval.
8. Preserve existing source code, project instructions, Git configuration and unrelated files. Do not overwrite conflicting user-managed files.
9. If Python is unavailable, follow the Python-free setup path in SETUP.md and report its limitations.
10. Validate the installation with the available checks.

Report:
- Detected project and technology stack.
- Selected execution profile and configured AI provider.
- Installed skills, agents and framework capabilities.
- Available and missing optional tools.
- Validation results.
- Readiness: READY, READY WITH LIMITATIONS or BLOCKED.

Do not modify application business logic or start implementing features during initialization.
When setup is complete, explain how to initialize First Mate for this project.
```

## After initialization

1. Create a new AI chat named `00 - First Mate`.
2. Paste the First Mate initialization prompt from [CHAT_SETUP_GUIDE.md](CHAT_SETUP_GUIDE.md).
3. First Mate then coordinates your normal engineering workflow.

Detailed setup rules live in [SETUP.md](SETUP.md); this page only starts the process.
