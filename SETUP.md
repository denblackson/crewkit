# CrewKit setup (instructions for the AI assistant)

Use when the user says something like "Analyze this framework and configure it for my project." Work through the steps, ask only what changes the setup, install nothing without approval, never overwrite existing user configuration (merge or append), and copy canonical files instead of retyping them. English only.

## 0. Locate or install CrewKit (before anything else)
Find an existing installation first, in this order: the project's `git config --get crewkit.home`, the `CREWKIT_HOME` variable, then `~/crewkit` (the `crewkit` folder in the user's home). A valid one contains `scripts/crewkit.py` and `VERSION`. Reuse it as it is: never move, update or modify an existing installation without asking; if it looks outdated or has local edits, report that and continue with it.
If none is valid, clone `https://github.com/denblackson/crewkit` to `~/crewkit`, or to another durable folder the user names. Never use a temporary, cache or session scratch directory: backups, rollback data and sync receipts live in the installation, so a temporary one loses them. Tell the user the path. Several projects share one installation.
Record it for later sessions in the project's own git config (bootstrap does this when it is not set yet): `git config --local crewkit.home <path>`. Do not change global git config or global environment variables.

## 1. Environment (one lightweight command each)
Record a state per item: available (command ran and worked), installed but unavailable (found, failed), not installed, not required, not verified (not tried, or authentication unknown).
- OS: `uname -s` (bash) or `$PSVersionTable.OS` (PowerShell).
- Provider: you are Codex or Claude Code; note whether you have native subagents.
- Tools: `git --version`; `python --version` (also try `python3` and `py -3`; need 3.11+); `node --version`; `gh --version` and `gh auth status`; `graphify --version`; Playwright through the project's own tooling; `codex --version`; `claude --version`; MCP servers your client lists (do not assume they are reachable).
- With Python, `python <framework>/scripts/crewkit.py tools .` lists every tool with its level (configured, installed, discoverable, executable, functional with `--deep`) and the fallback when it is missing. Never describe a tool as verified beyond the level it printed. Missing pinned tools (Graphify, Playwright CLI) are prepared only after the user approves: `tools . --prepare graphify --yes` installs into the framework's own `.venv` or `tools` folder from the lock files, never globally. A project can opt in with `"tools": {"graphify": "auto"}` in `.ai/project.json`.

## 2. Project
Ask which repository if it is not obvious. Then `git rev-parse --show-toplevel`, look at manifests (`*.sln`, `package.json`, `pyproject.toml`, `go.mod`, `pom.xml`) and for existing `AGENTS.md`, `CLAUDE.md`, `.claude/`, `.codex/`, `.agents/`, and test and CI setup. Do not scan other repositories or clone anything without permission.

## 3. Choices
- providers: only the one you run on, plus any the user names. Never silently drop a configured provider later.
- execution: single (default). multi only if the user will run several independent AI sessions at the same time; it needs Python and git. Having two providers installed is not a reason.
- technology profiles: `base` plus matching files from `profiles/` (backend, web, distributed).

## 4. Project profile
Write `.ai/project.json` in the project (the project owns it; project skills, role notes and engineering notes go in `.ai/project/`, see README): `name`, `profiles`, `providers`, `execution`, `base` (null if unknown), `commands` (only commands you verified, each as an argument array such as `{"test": ["npm", "test"]}`), `source_roots`, `sensitive`, `skills` (start with `grilling`, `grill-with-docs` and `domain-modeling`, which the discussion routes in `.ai/policies/routing.md` use, then any project skills from `core/vendor/local` you want), optional `protected_paths`. Leave unknown values null.

## 5. Configure
Python 3.11+ and git available: use the installation from step 0 (`CREWKIT_HOME` for this session, `git config --local crewkit.home` for later ones; bootstrap sets the latter when it is missing), then from the project root `python <framework>/scripts/crewkit.py prepare . --dry-run`, `prepare .`, `bootstrap .`, `doctor .`. If the project already has its own `AGENTS.md` or `CLAUDE.md`, `bootstrap` refuses to overwrite it. Ask the user before touching it. With their approval, `git mv` it to `AGENTS.user.md` (or `CLAUDE.user.md`) and copy its rules verbatim into `.ai/project/engineering.md` (project-owned, never overwritten by sync) before running `bootstrap`; that file is rendered into `.ai/engineering.md`, which the generated `AGENTS.md` makes the agent read first, so the project's own rules keep applying. Keep the renamed original unchanged, and tell the user where the rules now live. Without approval, stop and report BLOCKED. Later changes: edit the profile and run `sync .`. Switching execution or adding a provider is a profile edit plus `sync`; sync never removes a configured provider. Before moving from multi to single read `.ai/claims/active.json`, leave active records alone and tell the user which ones finish first.

No Python (manual path, essential workflow only):
1. `AGENTS.md`: take `core/templates/AGENTS.md`, replace `@@EXECUTION@@` with the text of `core/templates/AGENTS.single.md` (or `AGENTS.multi.md`), append `core/roles/first-mate.md`. If the project has an `AGENTS.md`, keep it and append this block.
2. Claude only: `CLAUDE.md` containing `@AGENTS.md` (append if it exists). Optional `.claude/settings.json` with `permissions.ask` entries `Edit(/<path>)` for `protected_paths`.
3. Copy `core/policies/*` to `.ai/policies/`, the chosen `profiles/*.md` to `.ai/profiles/`; write `.ai/engineering.md` from the project's conventions (or one line).
4. Copy `core/skills/*` and the chosen project skills to `.agents/skills/` (Codex) and `.claude/skills/` (Claude), only for configured providers.
5. Roles: each `core/roles/*.md` except `first-mate` becomes `.codex/agents/<role>.toml` (shape in `adapters/codex/role.toml`) and/or `.claude/agents/<role>.md` (`adapters/claude/role.md`). `explorer`, `architect`, `reviewer`, `security` are read only (Codex `sandbox_mode = "read-only"`, Claude `tools: Read, Grep, Glob`); `backend` and `frontend` may edit.
6. Ignore machine-local state in `.gitignore`: `.ai/claims/`, `.ai/tasks/`, `.ai/cache/`, `.ai/artifacts/`, `.claude/settings.local.json`. Shared AI files are committed by the user.
7. Write `.ai/framework.manual.json` with the framework `git rev-parse HEAD` and the list of copied files, so a later Python run can replace them (move them aside, then `bootstrap`).

## Temporary workspaces
The default root is the system temporary directory's `crewkit-workspaces` folder. Set `git config --local crewkit.workspace <absolute-temporary-directory>` to use a dedicated override. A short absolute path can help Windows tools. From an initialized project, use `python .ai/scripts/coord.py workspace clones TASK --create` to allocate a clone destination in that project's namespace. The `ci` and `temp` categories use the same command. Reserve and create linked worktrees through the existing coordinator. Keep durable evidence and backups outside the workspace. See the rendered delivery policy for identity, migration and clean-up rules.

## 6. Validate
With Python: `doctor .` (add `--deep` for MCP). Without: confirm each copied file exists, every skill starts with frontmatter `name` and `description`, `AGENTS.md` has no `@@`, `CLAUDE.md` imports `AGENTS.md`, the profile parses, and `git status` shows only intended files.

## 7. Without Python you lose
`sync`, `doctor`, hash locks and drift detection, backups and rollback, the claims registry (so Multi AI is unavailable: stay on Single AI), `check.py`, and Graphify freshness. Policies, skills and roles still apply; cleanup and verification run by hand as described in the policies.

## 8. Report
Always end with the First Mate step, in these words or close to them: "Next, create a new chat named `00 - First Mate` in this project and paste the prompt from the `00 - First Mate` section of `CHAT_SETUP_GUIDE.md` (in the CrewKit installation at <path>). First Mate is your primary engineering partner: it chooses the workflow, skills and agents itself, so you never invoke them by hand. The prompt includes your explicit request to use specialized agents automatically for that session; start a new session with the same prompt when needed. The other chats in that guide are optional; none are created for you." Keep it provider-independent.

Readiness is decided by `doctor`, not by you. With Python, report the `readiness:` line that `doctor .` prints, word for word, and explain each item it lists; never re-grade it. The rules behind it: BLOCKED when any check FAILs (integrity failure or a configuration that cannot work). READY WITH LIMITATIONS when there is no FAIL but at least one warning that is neither marked `(expected)` nor `(advice)`: a real limitation such as a stale lock, a missing receipt, a temporary installation or an out-of-date graph. READY when the only warnings are `(expected)` (for example GT03: managed files are not committed yet, on a fresh install where nothing is tracked) or `(advice)` (for example GT04: no `eol=lf` rule). List expected and advice items as notes, with their fix, and do not hide them. Skipped optional checks (Graphify, MCP) never change the result. Without Python there is no doctor: the best result is READY WITH LIMITATIONS, with the section 7 losses listed. List OS, active provider, execution profile, technology profiles, tools with their states, enabled and disabled capabilities, missing optional tools and what each would add, validation results, limitations and the next action. If a tool the chosen workflow needs is missing, the result is BLOCKED or READY WITH LIMITATIONS, never READY.
