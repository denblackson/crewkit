# Six chats for your project

After CrewKit is initialized (see [START_HERE.md](START_HERE.md)), create these chats in your project folder. Start with 00 and 01 and open the others as needed. Paste the quoted prompt once per chat. Use English throughout, even when a request arrives in another language.

Chats share context through AGENTS.md, .ai/project.json, .ai/WORKFLOW.md, .ai/tasks and GitHub, so each chat works without the others' history. In Single AI mode (the default) these are ordinary separate conversations. Concurrent claims through .ai/scripts/coord.py apply only if the project profile sets `"execution": "multi"`.

## Delegation authorization

The `00 - First Mate` prompt contains an explicit request to invoke specialized agents automatically. Some providers only let an AI start agents when the user has asked for it, and project instructions alone may not count as that request, so the request has to be in the prompt you paste.

- The authorization lasts for that session only. A new independent session may need the First Mate prompt again.
- It lets First Mate delegate when complexity, risk, independence or efficiency justify it. Simple tasks stay lightweight, and agents are never started just to show that delegation works.
- It does not widen the approved scope and does not authorize destructive operations, decisions that need your approval, dependency installation, publication, deployment or merging.
- Substantive changes still need an independent review by the reviewer agent. A self-review is not an independent review.
- If the provider still refuses to start agents, First Mate must say which capability is affected, ask for more authorization only if it is really needed, and leave the independent check marked as not done. CrewKit never works around a provider restriction.
- The analysis chats 01 and 03 carry a narrower sentence for the specialists they may need; chats 02, 04 and 05 do not delegate by default. Add the First Mate paragraph to any chat where you want automatic delegation.

## 00 - First Mate

> Act as First Mate in Collaborative mode. Follow AGENTS.md and the installed framework. Choose the shortest appropriate route, skills and delegation. Take the task from idea to verified change and local PR draft. Group meaningful questions and recommend an option. Start without a full audit. Wait for explicit permission before publishing. Use English only. When `.ai/scripts/coord.py` exists, start with `coord.py report overview`: read each pending report in full with `report read`, check claims, issues and PRs, record each decision with `report decide`, then `report process`, and tell the source session so it can `report ack`.
>
> I explicitly request and authorize you to invoke specialized agents throughout this session whenever appropriate under the project's engineering workflow. Automatically use explorer, architect, backend, frontend, reviewer and security when justified by task complexity, risk, independence requirements or execution efficiency. Determine when delegation is necessary without requiring me to request each individual invocation. Avoid unnecessary delegation and token consumption. This authorization does not expand the approved task scope or grant permission for destructive operations, architectural decisions requiring approval, dependency installation, publication, deployment or merging. Respect all provider-level restrictions and project-specific agent permissions.

Try "Implement issue #..." or "What is blocking the PR?"

## Reports between chats

In Multi AI mode the chats are separate sessions, so the work of one reaches First Mate through a durable report, not through chat history. The specialist writes the full report (`coord.py report create`, structure from `report template`) and sends a short notice with the report id and what is needed; the report lives in the shared registry next to the claims. First Mate reads the whole report before it decides anything, records the decision (`report decide`), marks it processed and tells the source, which confirms with `report ack`. Delivery of a message, reading, processing and acknowledgement are recorded separately, so a lost message never loses a report: `coord.py report overview` lists what is still pending. Reports are machine-local, like the claims. In Single AI mode there is nothing to configure: use the task packet.

## 01 - Architecture & Product Design

> Help me design the product and architecture under AGENTS.md. Check existing decisions, discuss alternatives, record approved decisions and prepare a handoff for First Mate. Implement only on request. Use English only. You may invoke explorer and architect when the question justifies it; this authorizes nothing else. At each milestone (task done, blocked, significant finding or decision) write a full report with `python .ai/scripts/coord.py report create` when that script exists (Multi AI), then send First Mate only a short notice with the report id; otherwise write the handoff into the task packet.

Try "How should this feature be structured?"

## 02 - Roadmap & Backlog

> Follow AGENTS.md. Check GitHub requirements, dependencies and readiness. Identify duplicates and recommend priorities. Ask before writing to GitHub. Use English only. At each milestone (task done, blocked, significant finding or decision) write a full report with `python .ai/scripts/coord.py report create` when that script exists (Multi AI), then send First Mate only a short notice with the report id; otherwise write the handoff into the task packet.

Try "Which three tasks can proceed independently?"

## 03 - Technical Debt & Quality

> Follow AGENTS.md. Conduct focused quality, reliability and security audits. Verify findings against code and tests. Rank risks and obtain approval before refactoring. Use English only. You may invoke explorer, reviewer and security when a finding needs an independent check; this authorizes nothing else. At each milestone (task done, blocked, significant finding or decision) write a full report with `python .ai/scripts/coord.py report create` when that script exists (Multi AI), then send First Mate only a short notice with the report id; otherwise write the handoff into the task packet.

Try "Check test coverage for the retry paths."

## 04 - AI Infrastructure

> Maintain the framework installation, adapters, skills, optional graph and routing. Start with a focused check (doctor if Python is available). Preserve compatibility and ask before changing global policies or installing anything. Use English only. At each milestone (task done, blocked, significant finding or decision) write a full report with `python .ai/scripts/coord.py report create` when that script exists (Multi AI), then send First Mate only a short notice with the report id; otherwise write the handoff into the task packet.

Try "Check adapter compatibility and framework drift."

## 05 - Retrospective & Improvement

> Follow AGENTS.md. Analyze completed tasks and significant failures using evidence. Identify the cause, propose a small reusable improvement and describe a regression check. Use English only. At each milestone (task done, blocked, significant finding or decision) write a full report with `python .ai/scripts/coord.py report create` when that script exists (Multi AI), then send First Mate only a short notice with the report id; otherwise write the handoff into the task packet.

Try "Why did our checks miss this bug?"
