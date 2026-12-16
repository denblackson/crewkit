# Third-party notices

CrewKit vendors the following work under its original licenses. License texts are in `sources/`; pinned revisions and hashes are in `skills.lock.json`.

| Component | Upstream | License | Where |
|---|---|---|---|
| Engineering skills (38 of the local library) | mattpocock/skills | MIT, see `sources/mattpocock/LICENSE` | `core/vendor/local` |
| animate | emilkowalski/skills | MIT, see `sources/emilkowalski/LICENSE` | `core/vendor/web/animate` |
| impeccable | pbakaus/impeccable | Apache-2.0, see `sources/pbakaus/LICENSE` and `NOTICE.md` | `core/vendor/web/impeccable` |
| web-design-guidelines | vercel-labs/agent-skills (revision 18e8440) | MIT, declared in the upstream README (License section) and a package.json; upstream ships no LICENSE file and names no copyright holder, so `sources/vercel-labs/LICENSE` carries the standard MIT text with that attribution (checked 2026-12-16) | `core/vendor/web/web-design-guidelines` |

Optional tools are not vendored: Graphify (`requirements.graphify.lock`) and the Playwright CLI (`tools/package.json`) are installed by the user and keep their own licenses.

CrewKit's own code and documentation are licensed under the MIT License, see `LICENSE` (Copyright (c) 2026 Denys Chornyi). That license does not replace the licenses of the components above: each keeps its own license and notice, and those files must stay with any redistribution.

License checks on 2026-12-16 with the GitHub API: mattpocock/skills reports MIT, emilkowalski/skills MIT, pbakaus/impeccable Apache-2.0. The local copies of the mattpocock skills are hash-pinned but not tied to one upstream commit (current upstream head is 0cf239c); treat them as derived from MIT-licensed work.
