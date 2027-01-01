# CrewKit 0.2.0

**Your AI crew. Your engineering workflow.**

CrewKit is a set of shared skills, agent roles, policies and provider adapters that turn Codex, Claude Code or Antigravity CLI into a structured engineering crew.

> **New here? Start with [START_HERE.md](START_HERE.md): a copy-and-paste prompt that sets up CrewKit in a new project.**

First Mate runs in the main session. Use English for all communication, instructions, prompts, and documentation, regardless of the language of the request.

Edit core/policies, core/roles, core/skills and profiles in this repository. Project-specific skills, roles and notes never live here; they live in the project (see Project-local sources). All clients use adapters generated from these sources. The vendor registry and SHA-256 hashes live in skills.lock.json. Each checkout records managed files in .ai/crewkit.lock.json.

Each project lock records the framework git revision and a dirty flag for uncommitted framework edits, so generated configuration maps to one framework commit. Sync stops if a generated file has local changes. Review the difference, move approved edits into the source, restore the generated file to its last installed state and rerun the preview. Keep hash checks enabled.

## Daily operations

Run individual commands from the project root in PowerShell.

~~~powershell
$f = "<path to your framework checkout>"   # bash: f=<path to your framework checkout>
python "$f/scripts/crewkit.py" doctor .
python "$f/scripts/crewkit.py" doctor . --deep
python "$f/scripts/crewkit.py" doctor . --json
python "$f/scripts/crewkit.py" sync . --dry-run
python "$f/scripts/crewkit.py" sync .
python "$f/scripts/crewkit.py" dashboard . --watch --open
python .ai/scripts/graph.py status [--json]
python .ai/scripts/graph.py ensure
python .ai/scripts/graph.py impact SYMBOL
python .ai/scripts/graph.py explain SYMBOL
python .ai/scripts/graph.py path A B
python "$f/scripts/check.py" typecheck
python .ai/scripts/coord.py list
~~~

The project entry point `.ai/scripts/graph.py` finds the framework through `CREWKIT_HOME` or `git config crewkit.home`, so agents never need the framework path. `ensure` reuses a fresh graph and rebuilds only when the inputs changed; freshness follows file content, the extraction rules and the Graphify version, not the commit or branch. `status --json` reports the verdict, the reason, the changed files and the coverage (files by extension, components, exclusions). `impact SYMBOL` lists inbound references grouped by component and cross-checks them against `git grep -w`, printing the files the graph has no edge for (DI registration, string routing keys, configuration). Query commands refuse a stale or missing graph unless `--allow-stale` is given. Components are found from solution and package manifests, not from project names. If a symbol is ambiguous, pass its node ID. Check the repository and its scripts before running profile commands. Each check writes a short record to .ai/artifacts. The fingerprint covers Git-visible files for local comparison. Recheck after changes to dependencies or the environment.

## Local dashboard

`crewkit.py dashboard ROOT` draws the tasks of a project as one read-only page. Two views show the same data and a button switches between them: a board with a column per stage, and a route with a line of stages per task. Red marks a task that waits for you, with its question and a link to its chat. The page also lists the open GitHub issues.

Start it without a console: `crewkit.py dashboard ROOT --shortcut FOLDER` writes a start file, `<project> dashboard.pyw`, into a folder such as your desktop. On Windows a double click runs the dashboard in the background and opens the page; a second double click only opens the page. Make the file again after CrewKit or the project moves.

- `--open` opens the page in the default browser.
- `--watch` keeps running and redraws the page when the registry changes. An open page reloads every 15 seconds, or up to two minutes later while you type or select text. Without a running watcher the page says that it is old, one minute after it was drawn. One watcher runs per project.
- `--stop` ends the watcher of the project, also one that was started from the start file. It can take half a minute while GitHub answers. Without it the watcher runs until you sign out.

What the page shows comes from these places:

- Stage, question and chat: the claim. The owner records them with `coord.py update OWNER N --stage STAGE`, `--ask "QUESTION"` and `--answered`; coord.py notes the chat by itself. A claim without a stage gets one from its status, and the page says so.
- Name and state of a chat: the local session files of Claude Code and Codex. Their format is not documented and may change; the page then shows the agent's name instead. Only the title is taken from a transcript.
- Issues: `gh issue list`, every 5 minutes while the watcher runs. When GitHub does not answer, the last list stays and is marked. Everything else works without a network, and no model is involved.
- Open decisions from reports and reports between agents: `reports.json`, folded at the end of the page. The text of a report is never shown.

The page is `<project>/dashboard.html` in the CrewKit projects folder: the one set as `crewkit.workspace`, or `projects/` in this checkout. Its `index.html` links all boards. `<project>` is the name and hash that `coord.py` uses for the project's workspaces, so every worktree of a project shares one page. Nothing is written into the project.

The command exits with 1 when the claims registry is missing, when a registry file is damaged or cannot be read, or when ROOT is not a Git repository. For a registry problem the page says what is wrong. With `--watch` it keeps running instead.

## Merge gate

`coord.py gate OWNER N --pr PR` checks the claim, that the recorded reviews cover the pull request's last commit, and that skills and at least one check that is not marked as failed are recorded. If they are complete it sets the commit status `crewkit/gate`. No model is called.

Each project turns it on or off for itself:

```text
python scripts/crewkit.py gate PROJECT on
python scripts/crewkit.py gate PROJECT off
python scripts/crewkit.py gate PROJECT status
```

The choice is `"merge_gate": true` or `false` in `settings.json` of the project's folder, `projects/<project>/` beside the installation. The command changes it and GitHub together. If you edit the file yourself, run `gate PROJECT apply`, because a local file alone cannot block a merge. While it is on, GitHub refuses a merge into the base branch without the status, also from the Merge button, and refuses direct pushes to that branch. The command keeps its rule in a ruleset of its own, `CrewKit merge gate`, and leaves your other rulesets alone. It needs admin rights and, for a private repository, a GitHub plan with rulesets. Until you turn it on GitHub requires nothing, but an agent may still run `coord.py gate` to check the evidence.

For a pull request without a claim, such as a framework sync, tell the agent that you approve it. It then runs `coord.py gate OWNER --pr PR --human-authorized --reason TEXT`, and the reason is shown on the pull request.

When the evidence is refused, the status turns red, so an earlier pass on the same commit does not stay. A refusal because of the claim, the branch or unpushed work leaves the status as it was.

Limits: the gate proves that reviews were recorded for this exact change, not that they were good, and it cannot tell which commit a test result belongs to. The status belongs to the commit, so another pull request with the same head shows it too. An agent with full access to your GitHub login could set the status itself.

### Checks that depend on the changed files

A project can say in its own `.ai/project.json` what a change to certain files needs:

```json
"change_checks": [
  {"paths": ["src/Shared.Contracts"], "check": "EventContractTests"},
  {"paths": ["src/Identity", "!src/Identity/*.Tests"], "security": true}
]
```

A path is a file or a folder with everything in it, from the repository root and with `/`. `*` stands for any text, also across folders, `/**/` also for no folder between, and `!` leaves paths out. Upper and lower case count only in a `!` path. An update of a submodule counts for every path below it.

- With `check` the packet needs a verification entry in the form `EventContractTests: exit 0, .ai/artifacts/12/contract.txt`, or an object with the name in `name`, `check` or `command` and `"exit": 0`. Words such as "passed" are not enough. The name must stand before the first `: `. A label such as `all except EventContractTests` also counts, so write labels that say what ran.
- With `security` the security review cannot be recorded as `not needed`.

`coord.py gate` refuses the merge otherwise. `coord.py handover` asks for a missing check before the review, also accepts `not run: NAME, REASON`, and says whether a security review is required. Both read the settings file of the primary checkout, so a task in its own worktree cannot remove a rule for itself; keep that checkout up to date. They read the record and do not run the check. A path that no longer exists matches nothing and is not reported, so update the list when you rename a folder.

## Antigravity CLI

Add `"antigravity"` to `providers` in `.ai/project.json` and run `sync`. It is off by default. Antigravity reads `AGENTS.md` and `.agents/skills` as Codex does; the adapter adds the roles in `.agents/agents`. Start it in a terminal at the root of the primary checkout:

~~~powershell
python "$f/scripts/crewkit.py" agy . --git
python "$f/scripts/crewkit.py" agy . --git --brief .ai/tasks/my-task.md
~~~

The second form opens a chat that starts on a task brief, so a task gets its own chat with one command. The model is `gemini-4-neon-medium`; `--model` changes it and `--dry-run` only prints the command.

For that session only, the command adds the folder with the task worktrees of this project (not of your other projects) and read access to this framework checkout, because the project's CrewKit scripts run from it. That includes its `backups` folder. It saves nothing in your agy settings.

The terminal sandbox of agy blocks writes to `.git`, so without `--git` every commit needs your approval. With `--git`, as in the commands above, agy creates branches, worktrees and commits by itself. Leave it out to approve each step, or if the command refuses it for your repository and names the reason. `hooks`, `config` and `info` in `.git` stay closed. Know the risk before you use it:

- Other files in `.git` can point Git at different settings. A misled agent could use that to run code with your rights at the next Git command outside the sandbox. The closed folders stop direct edits, not this. The command refuses to start if an earlier session left a changed `commondir` file, but it does not look for other traces, such as an unfinished rebase.
- agy can move or delete any local branch.

With or without `--git`, these steps need your approval: `coord.py worktree` and `sync`, because they write CrewKit receipts outside the project, and push and fetch, because commands have no network. In our headless runs they were blocked; the approval question itself was not tested. The sandbox is no full barrier in any mode: an agent that can edit project files can change scripts that you later run yourself. Do not add `--dangerously-skip-permissions` yourself. Orca starts its agent tabs with that flag by default; see [CHAT_SETUP_GUIDE.md](CHAT_SETUP_GUIDE.md) for what this means and how to change it.

Checked with agy 1.6.6 on Windows 11, in headless runs:

- `explorer`, `architect`, `reviewer` and `security` get `read_file` and `send_message`; agy itself adds `manage_task` for background tasks. In our runs these roles reported no tool to write a file or start a command, and changed nothing when asked to. They also cannot search or list folders, and agy 1.6.6 has no search tool for them, so First Mate passes the diff, the exact paths and the search results.
- A role inherits the model of its session. Choose the session model by the hardest gate the task needs.

The dashboard shows such a task as "Antigravity", without a title or state.

## Set up another project

Shared AI configuration (AGENTS.md, CLAUDE.md, .ai, .agents, .claude, .codex) is tracked in Git. Machine-local state (.ai/claims, .ai/tasks, .ai/cache, .ai/artifacts, .claude/settings.local.json, .claude/worktrees, secrets) stays untracked. Add core/templates/gitattributes.snippet to the repository's .gitattributes so hash-locked files keep LF on every platform. The prepare command appends only the missing machine-local ignore entries to Git's info/exclude and never hides shared files. A fresh clone or linked worktree that already tracks the configuration is attached on its first bootstrap, sync or update after its files match the lock. Bootstrap keeps the revision that the branch tracks, so a new task worktree starts clean; run sync or update to move a checkout to the revision of this framework. Bootstrap still renders this revision when a managed file is missing or the project has an old `framework.lock.json`. Set CREWKIT_HOME or run git config crewkit.home PATH so the generated bootstrap script can find the framework; no local path is stored in tracked files.

~~~powershell
python "$f/scripts/crewkit.py" prepare . --dry-run
python "$f/scripts/crewkit.py" prepare .
python "$f/scripts/crewkit.py" bootstrap . --dry-run
python "$f/scripts/crewkit.py" bootstrap .
python "$f/scripts/crewkit.py" doctor .
~~~

The project owns its profile in `.ai/project.json`; without one, bootstrap writes a base starter there. Use the generated .ai/project.json as a starting point. Configure the verified base branch, repository, source_roots, commands as argument arrays, sensitive paths, worktree policy and integrations. Add backend, distributed, web and a design reference as needed. Keep secrets out of profiles. Use a distinct profile name for each repository.

The update command syncs reviewed local sources. Before upgrading a dependency, review its license, diff and hashes, then run the tests. Versions remain pinned between updates. Both Python locks list the sha256 of every file of each pinned release, so one lock works on Windows, Linux and macOS; `--prepare` installs with `--require-hashes`, and the doctor warns about an entry without hashes (FW07). A tool that already runs is not reinstalled, so a `.venv` made before the hashes was not checked against them; recreate it to verify it. When a pin changes, replace its hashes with the ones PyPI publishes for the new release.

## Project-local sources

A project that needs its own skills, role notes or engineering notes keeps them in its repository under `.ai/project/`: `engineering.md`, `skills/<name>/SKILL.md` (listed in the profile's `skills`) and `roles/<role>.md` (appended to that role). Sync renders them into `.ai/engineering.md`, the skill directories and the agent files, and the lock hashes the result. Sync never rewrites `.ai/project.json` or `.ai/project/`. These files are project sources, tracked by the project; the generated copies stay managed by the lock. CrewKit itself contains no project data.

### Table of task types and skills

A project with its own skills can put a short table of task types and matching skills in `.ai/project/engineering.md`. Agents load the skills of the matching rows and record them in the task packet. Start the table with the line "Skip this table for Quick corrections", because Quick work reads the project guidance but not the routing policy. Keep it short, because every task that reads the guidance reads the table too.

## One chat per task

First Mate stays in one small coordinating chat and starts a separate chat for each larger task when you authorized it and the provider can start chats. The task chat does the design, code, tests and review, asks its own questions and returns a short result. The rules are in the Task chats section of `.ai/WORKFLOW.md`, the prompt is in [the chat setup guide](CHAT_SETUP_GUIDE.md). These are instructions, not enforcement, and no token saving has been measured yet.

### Rules on demand and the handover command

Every engineering task reads two short policy files, `routing.md` and `delivery.md`. The rules of one situation each are in `discussion.md`, `code-graph.md`, `model-routing.md` and `workspace.md` in the same folder. A table in `routing.md` says when to read which, and Careful and Critical work names the files it needs.

`python .ai/scripts/coord.py handover OWNER TASK` prepares the review of a large or risky change. It refuses while the task packet lacks the goal, requirements, decisions, skills, check results or next action, so that another session can go on from it. Then it writes the committed change against the base branch as `.ai/artifacts/TASK/handover-N-review-PART.diff`, in parts of about 30,000 characters. The first part starts with the list of all changed paths. Plain prose in `docs/` shows only its changed words. Binary files and files with a secret-like name (`.env`, `*.key` and similar) are listed as not shown; `.json` files such as `appsettings.Production.json` are shown, because they are ordinary committed configuration.

With `--recheck reviewer` or `--recheck security` it writes only what changed after the review recorded in the packet. Changes that came only from the base branch are left out, and a path of the change that only the base moved is listed as `moved_by_base_only`. It also says which reviewer costs less to use: a fresh one when the verdict file is at least 5 minutes old and the full diff has at least 100,000 characters. That is advice about cost, the delivery policy decides. The command calls no model and changes no tracked file. It checks that the packet is filled in, not that its text is true.

For projects that use Codex, `AGENTS.md` also tells Codex to wait for a long command in one call instead of polling it.

## Doctor


The last line, `readiness:`, is deterministic: BLOCKED with any FAIL; READY WITH LIMITATIONS with any warning not marked `(expected)` or `(advice)`; otherwise READY. `(expected)` is a normal fresh-install state (managed files not committed yet), `(advice)` is a recommendation (no `eol=lf` rule). Both stay visible. `--json` adds `readiness` and `notes`.
`doctor` is a read-only, deterministic health check of the framework, the project lock, skills, agents, provider adapters, git tracking policy, graph, claims, worktrees and plugin conflicts. It takes about a second and starts no agents. `--deep` adds optional integrations (local MCP servers) and render determinism and linked-worktree checks. `--json` prints the structured report (id, component, required, status, evidence, expected, actual, remediation, plus summary counts). Each check is PASS, WARN, FAIL or SKIP; only FAIL on required infrastructure gives a non-zero exit code, and optional integrations never do. Doctor never repairs anything: it prints remediation commands for you to run. Checks that cannot run are SKIP, never PASS.

Revision semantics: the lock records the installed framework revision. LK01 ties files to the lock, and LK06 ties the lock to that revision by rendering the installed revision from `git archive` and comparing every hash (skipped, never passed, when the revision is unrecorded or was dirty). FW05 separately reports whether the framework has newer commits than the installed revision and whether they change generated files. Optional integrations (graph, MCP, project tools) can only report PASS, WARN or SKIP; policy violations stay FAIL in required checks.

Line endings: the framework repository uses `* -text` in `.gitattributes`. Vendored and project sources are hash-pinned as installed (132 of them contain CRLF), so git must never convert them; `tests/test.py` proves clones are byte-identical with and without autocrlf and that `text=auto` would break vendor hashes. Generated project files are normalized to LF by the renderer instead.

## Recovery

Record the backup path printed by sync. Pause framework edits and check task ownership before rollback. Leave active worktrees in place. Start with the newest backup for this checkout, then work backward. The installed lock must match the external receipt. Retain the backups.

If a process stopped during a write, compare each file against the before and after hashes in diff.json. Restore the before copy only when the current file matches after. A missing before value identifies a newly created file. Stop for manual reconciliation on an unknown hash. Preserve working changes and reconcile current.json with .ai/crewkit.lock.json.

Locks cover one local Git repository and its linked worktrees. Coordinate separate clones and hosts manually.

## Tests

Run these from the framework root.

~~~powershell
python tests/test.py
python tests/doctor_test.py
python core/templates/test_coord.py
python tests/dashboard_test.py
python tests/worktree.py
python tests/parity.py <checkout>   # needs PyYAML, see Dependencies
~~~

See [the chat setup guide](CHAT_SETUP_GUIDE.md).

## Dependencies

- Core (crewkit.py, dashboard.py, check.py, gate.py, graph.py, infra.py, coord.py): Python 3.11+ standard library only.
- Tests: `requirements.test.lock` (PyYAML). Install with `python -m venv .venv` and `.venv/Scripts/python -m pip install --only-binary :all: --require-hashes -r requirements.test.lock`.
- Windows: CrewKit scripts never run a bare tool name (`git`, or the first word of a profile command) from the current directory. Give a project-local tool in `commands` an explicit path such as `./gradlew.bat`. Absolute `CREWKIT_GRAPHIFY` and `crewkit.graphify` values keep working.
- Code graph selection: only source files are candidates, so `.env`, certificates and key files never enter it. It also leaves out hidden paths, dependencies, build output and generated code; secret storage folders (`secrets/`, `my-secrets/`, `secrets-prod/`, `private-keys/`); files that are the values themselves (`secrets.py`, `prod.credentials.ts`); and any file with a recognizable token or private key. Code about credentials, including a `Credentials/` package, is kept unless it assigns what looks like a secret value. These are heuristics, not a guarantee.
- For a full graph and browser benchmark, set `CREWKIT_TOOLS_HOME` in the launcher and all workers to the absolute path of a trusted installed framework. Keep `CREWKIT_HOME` on the revision under test. After local discovery, matching lock files allow shared Graphify, Playwright and PyYAML probes. The operator must trust the installation. Lock equality checks compatibility only. From each project worktree require zero exits from `python .ai/scripts/tools.py --workflow benchmark --deep --json` and `python <framework>/scripts/crewkit.py doctor . --workflow benchmark --deep` before model use. Verify provider-specific settings and project tests separately.
- Tool inventory: `python .ai/scripts/tools.py [--deep] [--workflow architecture|ui-smoke|delivery|css-only]` (framework: `crewkit.py tools ROOT`) reports each tool's level and fallback, and `doctor --workflow NAME` makes a missing tool a limitation only for the workflow that needs it. `--prepare TOOL --yes` installs pinned Graphify or Playwright CLI into the framework folder after approval. The agent-verified level is never computed: it comes only from a real provider session's tool evidence.
- Optional Graphify: `requirements.graphify.lock` (graphifyy 0.9.130 and its tree-sitter grammars, about 180 MB). Found through `CREWKIT_GRAPHIFY`, `git config crewkit.graphify`, `PATH` or the framework `.venv`. The pinned versions need Python 3.12 or newer, except 3.14.1 (numpy and networkx). Install: `python -m venv .venv` in the framework checkout, then `.venv/Scripts/python -m pip install --only-binary :all: --require-hashes -r requirements.graphify.lock` (`.venv/bin/python` on Linux and macOS); the doctor prints the exact command (GR01). Without it the doctor reports SKIP and agents search source directly and disclose it. The graph is AST only: it sees static type and call edges, not DI registration, routing keys in strings or configuration, reflection or generated code. When the graph is used, reports carry one Graph evidence line (`code-graph.md` policy).
- Optional Playwright CLI: `tools/package.json`, installed on demand for the web profile.
- Backups: `crewkit.py sync` keeps the 3 newest valid backups per checkout, anything with a file named `keep` inside the backup folder, and drops backup keys whose checkout is gone. Tests set `CREWKIT_BACKUPS` to a temporary folder.


## Status

Experimental (v0.2.0). Feature freeze: changes are driven by problems found in real use and benchmarks. Tested on Windows only; see the open issues for what is not yet validated.

## Quick start

```
git clone https://github.com/denblackson/crewkit.git "$HOME/crewkit/crewkit-engine"
mkdir "$HOME/crewkit/projects"
```

`crewkit-engine` is the installation: the CrewKit rules, roles, skills and scripts that your projects use. `projects` holds the worktrees, clones and temporary files of all your projects.

Open your project in Codex, Claude Code or Antigravity CLI and say: "Set up CrewKit from ~/crewkit/crewkit-engine in this project." The assistant follows [SETUP.md](SETUP.md). Nothing is installed without your approval.

## License

CrewKit is released under the [MIT License](LICENSE), Copyright (c) 2026 Denys Chornyi. Bundled third-party skills keep their own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and the license files under `sources/`.
