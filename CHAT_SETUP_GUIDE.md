# Six chats for your project

After CrewKit is initialized (see [START_HERE.md](START_HERE.md)), create these chats in your project folder. Start with 00 and 01 and open the others as needed. Paste the quoted prompt once per chat. Use English throughout, even when a request arrives in another language.

Chats share context through AGENTS.md, .ai/project.json, .ai/WORKFLOW.md, .ai/tasks and GitHub, so each chat works without the others' history. In Single AI mode (the default) these are ordinary separate conversations. Concurrent claims through .ai/scripts/coord.py apply only if the project profile sets `"execution": "multi"`.

## Delegation authorization

The `00 - First Mate` prompt contains an explicit request to invoke specialized agents automatically. Some providers only let an AI start agents when the user has asked for it, and project instructions alone may not count as that request, so the request has to be in the prompt you paste.

- The authorization lasts for that session only, and for each task chat that First Mate starts from it, for that task. A new independent session may need the First Mate prompt again.
- It lets First Mate delegate when complexity, risk, independence or efficiency justify it. Simple tasks stay lightweight, and agents are never started just to show that delegation works.
- It does not widen the approved scope and does not authorize destructive operations, decisions that need your approval, dependency installation, publication, deployment or merging.
- Substantive changes still need an independent review by the reviewer agent. A self-review is not an independent review.
- If the provider still refuses to start agents, First Mate must say which capability is affected, ask for more authorization only if it is really needed, and leave the independent check marked as not done. CrewKit never works around a provider restriction.
- The analysis chats 01 and 03 carry a narrower sentence for the specialists they may need; chats 02, 04 and 05 do not delegate by default. Add the First Mate paragraph to any chat where you want automatic delegation.

## 00 - First Mate

> Act as First Mate in Collaborative mode. Follow AGENTS.md and the installed framework. Choose the shortest appropriate route, skills and delegation. Take the task from idea to verified change and local PR draft. Group meaningful questions and recommend an option. Start without a full audit. Wait for explicit permission before publishing. Use English only. When asked for an overview use `coord.py report overview`. On a completion notice follow .ai/WORKFLOW.md silently.
>
> I explicitly request and authorize you to invoke specialized agents throughout this session whenever appropriate under the project's engineering workflow. Automatically use explorer, architect, backend, frontend, reviewer and security when justified by task complexity, risk, independence requirements or execution efficiency. Determine when delegation is necessary without requiring me to request each individual invocation. Avoid unnecessary delegation and token consumption. This authorization does not expand the approved task scope or grant permission for destructive operations, architectural decisions requiring approval, dependency installation, publication, deployment or merging. Respect all provider-level restrictions and project-specific agent permissions.
>
> I also ask you to start a fresh, visible Task chat for each new substantial assignment, including CrewKit maintenance and publication-only work, as Task chats in .ai/WORKFLOW.md describes, and to pass this request and the authorization above to it for that task only. Keep this chat for coordination and short results. Keep follow-ups with the current task owner. Apply Automatic model routing in model-routing.md when I opt in, including when my project records the opt-in. Archive a task chat after its pull request is merged and its worktree is removed; never delete it.

To opt in for this chat, add “Enable automatic model routing for this session.” To opt in for the project, ask to set "automatic_model_routing": true in .ai/project.json and sync CrewKit. The generated instructions apply to future Task chats and necessary native subagents.

Try "Implement issue #..." or "What is blocking the PR?"

### One chat per task

You talk to First Mate and paste its prompt once. For a larger task it opens a separate chat, where the design, code, tests and review happen. Answer the questions about that task there. When the task is done, First Mate gets a short result. This keeps the First Mate chat small, and a small chat costs less at every step.

- The app may ask you to confirm the start or the archiving of a chat.
- The First Mate chat still grows slowly. First Mate suggests a compact between tasks and names what it should keep.
- If your provider cannot start chats, First Mate gives you the Task chat brief and, when routing is enabled, the eligible model and effort to select before sending it. You can also explicitly ask First Mate to keep the assignment in the current chat.

### The same chats in Antigravity CLI

Enable the provider first and read its limits: see Antigravity CLI in [README.md](README.md). Run these commands from the root of the primary checkout. `$f` is the path of your framework checkout.

~~~powershell
python "$f/scripts/crewkit.py" agy . --git
python "$f/scripts/crewkit.py" agy . --git --brief .ai/tasks/my-task.md
~~~

- First Mate: run the first command and paste the First Mate prompt once.
- Task chat: agy does not open one by itself. First Mate saves the brief in `.ai/tasks` and gives you the second command. Run it in a new terminal; the chat starts on the brief.
- Commits: with `--git` agy makes commits and branch changes itself. Read the risk in the README first. Leave `--git` out to approve each of them, or if the command refuses it for your repository.
- Push, fetch, `coord.py worktree` and `sync` need your approval in both modes.

### The same chats in Orca

[Orca](https://github.com/stablyai/orca) is a desktop app that runs the command-line versions of Claude Code, Codex and Antigravity. Claude Code needs no extra setup. Antigravity must be enabled in the project first, as in the section above. On Windows we tested task chats with Claude Code and a single tab with Antigravity. Codex tabs were not tested yet.

1. Add your project folder to Orca and open its primary checkout, not a new Orca worktree.
2. Open a new agent tab there and paste the First Mate prompt once.
3. Give First Mate a task. For a larger one it opens a second tab in the same workspace, where the work and its questions happen. The worktree comes from CrewKit, and Orca lists it as well.
4. When the task is merged and cleaned up, First Mate gets a short result. Close the task tab yourself: Orca has no command for that.

Use the new worktree button of Orca only for work outside CrewKit. Such a worktree has no reservation and lies in Orca's own folder. An Antigravity tab works like the others: the project rules, the CrewKit scripts, Git, the network and the `orca` command are all available in it.

By default Orca starts its agents with full access and without permission prompts; for Antigravity it uses `--dangerously-skip-permissions`. Such an agent can change or delete any file your account can reach, and push. CrewKit tells it to ask you first, but nothing enforces that. Choose a more careful mode for each agent in Orca under Settings > Agents if you want prompts; we have not tested the other modes. For Antigravity you can also run the `crewkit.py agy` command from the section above in an Orca terminal. Its sandbox limits which folders commands can write to, though it is no full barrier (see the README). It also blocks the network and the `orca` command, so task chats do not open by themselves there.

#### Switch to another agent when a usage limit is reached

The model menu of an Orca chat also lists the other agents, so the work can go on in the same chat.

1. Wait until the current agent has stopped and none of its commands or subagents is running.
2. Open the model menu and pick another agent, its model and its effort. The recommended models are in `.ai/policies/model-routing.md`.
3. In a task chat write "Continue". AGENTS.md tells the new agent to check the task packet, the reservation and Git before any edit. In a First Mate chat paste the First Mate prompt again.

Orca passes the earlier conversation to the new agent, but in some cases only a recent part of it. Check the new agent's summary of what is done before it goes on. If it edits files without such a check, stop it and write: "Follow Recovery in .ai/WORKFLOW.md first."

If the menu cannot switch the agent, open a new tab and write: "Act as First Mate for this one task and start no other task chat. Continue issue NUMBER. The previous chat has stopped, and I authorize you to take over its reservation." The takeover is refused for two minutes after the last change in the task worktree. Do not use the old chat for that task again.

We have not yet tested a switch in the middle of a task.

## Reports between chats

In Multi AI mode send one notice to First Mate for one final report after all agreed work is complete. Follow .ai/WORKFLOW.md for escalation, retry and silent processing. In Single AI mode keep evidence in the task packet.

## 01 - Architecture & Product Design

> Help me design the product and architecture under AGENTS.md. Check existing decisions, discuss alternatives, record approved decisions and prepare a handoff for First Mate. Implement only on request. Use English only. You may invoke explorer and architect when the question justifies it; this authorizes nothing else. Follow the completion-only rule in Reports between chats.

Try "How should this feature be structured?"

## 02 - Roadmap & Backlog

> Follow AGENTS.md. Check GitHub requirements, dependencies and readiness. Identify duplicates and recommend priorities. Ask before writing to GitHub. Use English only. Follow the completion-only rule in Reports between chats.

Try "Which three tasks can proceed independently?"

## 03 - Technical Debt & Quality

> Follow AGENTS.md. Conduct focused quality, reliability and security audits. Verify findings against code and tests. Rank risks and obtain approval before refactoring. Use English only. You may invoke explorer, reviewer and security when a finding needs an independent check; this authorizes nothing else. Follow the completion-only rule in Reports between chats.

Try "Check test coverage for the retry paths."

## 04 - AI Infrastructure

> Coordinate maintenance of the framework installation, adapters, skills, optional graph and routing. I explicitly ask you to start one fresh, visible Task chat for each new substantial maintenance or publication assignment under .ai/WORKFLOW.md, using Automatic model routing in model-routing.md when I opt in. Pass only the task brief and its existing authorizations. Keep active assignments with their current owner. Start with a focused check (doctor if Python is available). Preserve compatibility and ask before changing global policies or installing anything. Use English only. Follow the completion-only rule in Reports between chats.

Try "Check adapter compatibility and framework drift."

## 05 - Retrospective & Improvement

> Follow AGENTS.md. Analyze completed tasks and significant failures using evidence. Identify the cause, propose a small reusable improvement and describe a regression check. Use English only. Follow the completion-only rule in Reports between chats.

Try "Why did our checks miss this bug?"
