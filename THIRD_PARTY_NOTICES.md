# Third-party notices

AEF vendors the following work under its original licenses. License texts are in `sources/`; pinned revisions and hashes are in `skills.lock.json`.

| Component | Upstream | License | Where |
|---|---|---|---|
| Engineering skills (38 of the local library) | mattpocock/skills | MIT, see `sources/mattpocock/LICENSE` | `core/vendor/local` |
| animate | emilkowalski/skills | MIT, see `sources/emilkowalski/LICENSE` | `core/vendor/web/animate` |
| impeccable | pbakaus/impeccable | Apache-2.0, see `sources/pbakaus/LICENSE` and `NOTICE.md` | `core/vendor/web/impeccable` |
| web-design-guidelines | vercel-labs/agent-skills (revision 18e8440) | MIT, declared only in the upstream README (License section). Upstream has no LICENSE file and names no copyright holder, so none is vendored (checked 2026-12-16) | `core/vendor/web/web-design-guidelines` |

Optional tools are not vendored: Graphify (`requirements.graphify.lock`) and the Playwright CLI (`tools/package.json`) are installed by the user and keep their own licenses.

CrewKit is proprietary for now: all rights reserved on the framework-authored files. No open-source license has been selected, and the notices above cover only the third-party components.

License checks on 2026-12-16 with the GitHub API: mattpocock/skills reports MIT, emilkowalski/skills MIT, pbakaus/impeccable Apache-2.0. The local copies of the mattpocock skills are hash-pinned but not tied to one upstream commit (current upstream head is 0cf239c); treat them as derived from MIT-licensed work.
