"""Local shared issue registry. Run with Python 3 from any worktree."""
import argparse
import hashlib
import re
import contextlib
import datetime
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time

os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")  # Windows: never resolve a bare tool name (git) from the current directory


def git(*args):
    return subprocess.check_output(["git", *args], text=True, encoding="utf-8", timeout=60).strip()


def gitc(wt, *args):
    """git -C wt ..., never raising: (exit code, stripped output). UTF-8 on every platform, bounded in time."""
    r = subprocess.run(["git", "-C", str(wt), *args], capture_output=True, text=True, encoding="utf-8", timeout=60)
    return r.returncode, r.stdout.strip()


def shared_root():
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    first = git("worktree", "list", "--porcelain", "-z").split("\0")[0]
    primary = Path(first.removeprefix("worktree ")).resolve()
    if primary == common:
        raise ValueError("Bare repository needs an explicit coordinator")
    actual = Path(git("-C", str(primary), "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    if common != actual:
        raise ValueError("Unverified primary checkout")
    return primary


# The only source of merge truth: the gh found on PATH, asked about the repository named in the tracked project.json.
# Tests patch this line in their own fixture copy of the script. The user's gh login and config are trusted, and so is the
# gh on PATH: a replaced binary or an edited script is outside what a script can defend against; policy and review are
# the control there.
GH = ["gh"]

# Ignored directories that a build recreates, unless they hold something that looks like a secret. This is a best-effort
# name check, not a scan: look at `git status --ignored` yourself before authorizing a deletion.
REGENERABLE = {"bin", "obj", "node_modules", "dist", "__pycache__", "testresults"}
# Names that are secrets whatever their extension.
SECRET_STRONG = re.compile(r"^(\.env(rc|\..+)?|\.npmrc|\.netrc|\.pgpass|\.htpasswd|\.pypirc|id_(rsa|dsa|ecdsa|ed25519).*|"
                           r".+\.(pem|key|pfx|p12|p8|jks|keystore|kdbx|ppk|gpg|tfvars|tfstate|env|local)|appsettings\..+\.json)$", re.I)
# Names that only suggest a secret, and files inside a directory that is named like one.
SECRET_WORD = re.compile(r".*(secret|credential|token|passw).*", re.I)
SECRET_PLACE = re.compile(r"^(secrets?|credentials?|private|keys?)$", re.I)
SECRET_DIR = re.compile(r"^\.(ssh|aws|gnupg)$", re.I)
TEMPLATE_NAME = re.compile(r"\.(example|sample|template)$", re.I)
# Not reported for the weaker hints: compiled output, framework files, and the source or documentation that packages
# ship inside node_modules. A hand-written credentials.xml in bin or dist is not covered by this.
COMPILED = re.compile(r".+\.(dll|pdb|pyc|wasm|node|exe|so)$", re.I)
PACKAGE_SOURCE = re.compile(r".+\.(xml|js|mjs|cjs|jsx|ts|tsx|mts|cts|map|md)$", re.I)


# Machine-local AI state. It is the registry itself or per-task scratch, so it is never an issue scope. Other .ai paths
# (policies, project notes, skills, profile) are ordinary shared files and conflict like any other scope.
LOCAL_AI = {"claims", "tasks", "cache", "artifacts"}


def profile(root):
    path = root / ".ai/project.json"
    return json.loads(path.read_bytes()) if path.exists() else {}


def valid_repo(repo):
    if not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*", repo):
        raise ValueError("project.json repository must look like owner/name")
    return repo


def gh_env():
    return {k: v for k, v in os.environ.items() if k not in ("GH_REPO", "GH_HOST")}


def pr_info(root, pr):
    """State of the recorded PR as GitHub reports it, for the repository and base branch named in project.json."""
    config = profile(root)
    repo = config.get("repository")
    base = str(config.get("base") or "").removeprefix("origin/")
    if not repo or not base:
        raise ValueError("project.json must name the repository and the base branch before a merge can be verified")
    command = [*GH, "pr", "view", str(pr), "-R", valid_repo(repo), "--json", "state,headRefName,headRefOid,baseRefName"]
    info = json.loads(subprocess.check_output(command, cwd=root, timeout=15, text=True, encoding="utf-8", env=gh_env()))
    if info.get("baseRefName") != base:
        info["state"] = "NOT-INTO-" + base
    return info


def local_files(wt, entries):
    """Ignored entries that are not plain build output. A build directory counts as disposable only when nothing in
    it looks like a secret or a local setting. A file that is byte-identical to a tracked file of the same name is a
    build copy (appsettings.Development.json in bin); a different file of that name is not."""
    tracked = {}
    for name in subprocess.check_output(["git", "-C", str(wt), "ls-files", "-z"], text=True, encoding="utf-8").split("\0"):
        if name:
            tracked.setdefault(Path(name).name.casefold(), []).append(wt / name)
    found = []

    def unreadable(error):
        found.append((error.filename or "an unreadable path") + " (unreadable)")

    def build_copy(path):
        try:
            data = path.read_bytes() if path.stat().st_size <= 1_000_000 else None
            return data is not None and any(o.is_file() and o.read_bytes() == data for o in tracked.get(path.name.casefold(), []))
        except OSError:
            return False

    for entry in entries:
        name = entry.rstrip("/")
        if not (entry.endswith("/") and Path(name).name.casefold() in REGENERABLE):
            found.append(entry)
            continue
        for folder, dirs, files in os.walk(wt / name, onerror=unreadable):
            found += [(Path(folder) / d).relative_to(wt).as_posix() + "/" for d in dirs if SECRET_DIR.match(d)]
            for f in files:
                if TEMPLATE_NAME.search(f):
                    continue
                relative = (Path(folder) / f).relative_to(wt)
                parts = [p.casefold() for p in relative.parts]
                harmless = (COMPILED.match(f) or f.startswith(("Microsoft.", "System."))
                            or ("node_modules" in parts and PACKAGE_SOURCE.match(f)))
                hinted = SECRET_WORD.match(f) or any(SECRET_PLACE.match(p) for p in relative.parts[:-1])
                if (SECRET_STRONG.match(f) or (hinted and not harmless)) and not build_copy(Path(folder) / f):
                    found.append(relative.as_posix())
    return found


def registered_worktrees():
    return {Path(x[9:]).resolve() for x in git("worktree", "list", "--porcelain", "-z").split("\0") if x.startswith("worktree ")}


def same_path(a, b):
    return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))


def git_state(record):
    """What Git itself reports for a claim, not what the registry remembers."""
    wt = Path(record["worktree"])
    state = dict(worktree_exists=wt.exists(), registered=False, branch=None, branch_matches=None, dirty=None)
    if wt.exists() and wt.resolve() in registered_worktrees():
        state["registered"] = True
        state["branch"] = gitc(wt, "symbolic-ref", "--short", "-q", "HEAD")[1] or None
        state["branch_matches"] = state["branch"] == record["branch"]
        state["dirty"] = bool(gitc(wt, "--no-optional-locks", "status", "--porcelain")[1])
    return state


def mismatch(record):
    state = git_state(record)
    if state["registered"] and not state["branch_matches"]:
        return (f"Git has {state['branch'] or 'a detached HEAD'} checked out in {record['worktree']} but the claim records "
                f"{record['branch']}. Check which is right, then run update OWNER N --sync-branch")


def protected(root, branch):
    """Branches that are never a task branch: the profile base and the usual long-lived names."""
    base = str(profile(root).get("base") or "").removeprefix("origin/")
    return branch in {base, "main", "master"} - {""}


def activity(wt):
    """(seconds since the newest change, git lock path). Heuristic only: a process that is idle or writes elsewhere is not seen."""
    gitdir = Path(gitc(wt, "rev-parse", "--absolute-git-dir")[1])
    lock = next(iter(sorted(gitdir.glob("*.lock"))), None)      # index.lock, HEAD.lock and the like
    changed = gitc(wt, "--no-optional-locks", "ls-files", "-m", "-d", "-o", "--exclude-standard", "-z")[1].split("\0")
    stamps = []
    for base, names in ((wt, [x for x in changed if x]), (gitdir, ["index", "HEAD", "logs/HEAD"])):
        for name in names:
            try:
                stamps.append((base / name).stat().st_mtime)
            except OSError:
                pass                                           # deleted or replaced while looking
    return (time.time() - max(stamps) if stamps else float("inf")), lock


def audit(directory, **fields):
    """Append-only handoff log, one JSON object per line. The registry record is authoritative; this survives a release."""
    line = json.dumps(dict(at=datetime.datetime.now(datetime.timezone.utc).isoformat(), **fields), ensure_ascii=True)   # one physical line whatever the text
    with (directory / "audit.jsonl").open("a", encoding="utf-8") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())


STAGES = ("design", "develop", "test", "review", "merge")


def current_chat():
    """The chat this command runs in, from the variables the apps set, or None. A person can then find who works on a claim."""
    env = dict(os.environ)
    for app, key in (("antigravity", "ANTIGRAVITY_ROOT_CONVERSATION_ID"), ("claude", "CLAUDE_CODE_SESSION_ID"), ("codex", "CODEX_THREAD_ID")):
        if re.fullmatch(r"[0-9a-f-]{36}", env.get(key, "")):
            window = env.get("CLAUDE_CODE_HOST_SESSION_ID", "") if app == "claude" else ""
            return dict(app=app, id=env[key], **(dict(window=window) if re.fullmatch(r"local_[0-9a-f-]{36}", window) else {}))
    return None


def workspace_root(root):
    # The override is machine-local. Keep the system temporary directory as the portable default.
    code, configured = gitc(root, "config", "--local", "--get", "crewkit.workspace")
    if code not in (0, 1):
        raise ValueError("Cannot read the local crewkit.workspace setting")
    return Path(configured) if configured else Path(tempfile.gettempdir()).resolve() / "crewkit-workspaces"


WORKSPACE_KINDS = ("clones", "worktrees", "ci", "temp")


def project_id(root):
    # shared_root has already tied the primary checkout to Git's common directory.
    location = os.path.normcase(str(root.resolve())).replace(os.sep, "/")
    label = re.sub(r"[^a-z0-9]+", "-", root.name.casefold()).strip("-")[:40].rstrip("-") or "project"
    return f"{label}-{hashlib.sha256(location.encode('utf-8')).hexdigest()[:12]}"


def workspace_category(root, kind):
    workspace = workspace_root(root)
    if (not workspace.is_absolute() or workspace == Path(workspace.anchor)
            or workspace.resolve() != workspace
            or workspace.is_relative_to(root) or root.is_relative_to(workspace)):
        raise ValueError("Configure a dedicated absolute workspace outside the primary checkout")
    return workspace / project_id(root) / kind


def gate_settings_file(root):
    """The local settings of this project, next to its worktrees. They need a permanent folder, not the temporary default."""
    if not gitc(root, "config", "--local", "--get", "crewkit.workspace")[1]:
        raise ValueError("Set the project folder first: git config --local crewkit.workspace ABSOLUTE_PATH")
    return workspace_category(root, "temp").parent / "settings.json"


def gate_setting(root):
    """merge_gate of the project settings: True, False, or None when it is not set."""
    path = gate_settings_file(root)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    except ValueError as error:
        raise ValueError(f"{path} is not valid JSON: {error}") from error
    value = data.get("merge_gate") if isinstance(data, dict) else "invalid"
    if value is not None and not isinstance(value, bool):
        raise ValueError(f"merge_gate in {path} must be true or false")
    return value


def workspace_task(root, kind, task):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,95}", task):
        raise ValueError("Use a lowercase task slug of up to 96 characters")
    target = workspace_category(root, kind) / ("task-" + task)
    validate_workspace_target(root, target)
    return target


def validate_workspace_target(root, target):
    workspace = workspace_root(root)
    if target.resolve() != target:
        raise ValueError("Workspace path resolves through a link or outside its lexical path")
    for part in (target, *target.parents):
        try:
            linked = is_link(part)
        except FileNotFoundError:
            continue
        if linked:
            raise ValueError("Workspace path contains a symbolic link or reparse point")
        if workspace.exists() and part != workspace and part.is_relative_to(workspace):
            if os.path.ismount(part) or part.stat().st_dev != workspace.stat().st_dev:
                raise ValueError("Workspace path crosses a mount or device boundary")


def is_link(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def is_boundary(path, device):
    return is_link(path) or os.path.ismount(path) or path.stat().st_dev != device


def workspace_contains(workspace, path):
    if (not workspace.is_absolute() or workspace == Path(workspace.anchor)
            or not path.is_absolute() or path == workspace or not path.is_relative_to(workspace)):
        return False
    if workspace.resolve() != workspace or path.resolve() != path:
        return False
    if any(is_link(part) for part in (path, *path.parents) if part.exists()):
        return False
    device = workspace.stat().st_dev
    return not any(is_boundary(part, device) for part in (path, *path.parents)
                   if part != workspace and part.is_relative_to(workspace))


def check_automatic_cleanup(root, record, records):
    wt = Path(record["worktree"])
    workspace = workspace_category(root, "worktrees")
    validate_workspace_target(root, wt)
    if (record.get("adopted") or record.get("transfers") or record.get("temporary_workspace") != str(workspace)
            or not wt.is_dir() or not workspace_contains(workspace, wt)):
        raise ValueError("Automatic cleanup needs a task-created worktree in the original temporary workspace")
    if Path.cwd().resolve().is_relative_to(wt):
        raise ValueError("Run automatic cleanup from outside the target worktree")
    for other in records.values():
        if other is record:
            continue
        path = Path(other["worktree"]).resolve()
        if record["branch"] == other["branch"] or wt.is_relative_to(path) or path.is_relative_to(wt):
            raise ValueError("Another claim overlaps the worktree or branch")
    code, git_dir = gitc(wt, "rev-parse", "--absolute-git-dir")
    if code or not git_dir:
        raise ValueError("Cannot verify the worktree Git directory")
    metadata = Path(git_dir)
    operation_markers = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge",
                         "rebase-apply", "sequencer", "BISECT_LOG")
    if any(metadata.glob("*.lock")) or any((metadata / name).exists() for name in operation_markers):
        raise ValueError("The worktree has a Git lock or an unfinished Git operation")
    base = profile(root).get("base")
    if (protected(root, record["branch"]) or not isinstance(base, str) or base.startswith("-")
            or gitc(root, "merge-base", "--is-ancestor", "refs/heads/" + record["branch"], base)[0]):
        raise ValueError("The task branch tip is not verified reachable from the integrated base")

    revisions = set()
    commands = [
        ("reflog", "show", "--format=%H", "HEAD"),
        ("reflog", "show", "--format=%H", "refs/heads/" + record["branch"]),
        ("for-each-ref", "--format=%(objectname)", "refs/worktree", "refs/rewritten", "refs/bisect"),
    ]
    for command in commands:
        code, output = gitc(wt, *command)
        if code:
            raise ValueError("Worktree history could not be verified")
        revisions.update(output.splitlines())
    if any(gitc(root, "merge-base", "--is-ancestor", tip, base)[0] for tip in sorted(revisions)):
        raise ValueError("Worktree history contains commits not verified reachable from the integrated base")

    def unreadable(error):
        raise error

    device = wt.stat().st_dev
    for folder, dirs, files in os.walk(wt, onerror=unreadable):
        if any(is_boundary(Path(folder) / name, device) for name in dirs + files):
            raise ValueError("Automatic cleanup refuses mounts, symbolic links and reparse points in a worktree")

    code, entries = gitc(wt, "ls-files", "-v", "-z")
    if code or any(entry and (entry[0].islower() or entry[0] == "S") for entry in entries.split("\0")):
        raise ValueError("Automatic cleanup refuses hidden index entries or an unreadable index")
    code, ignored = gitc(wt, "--no-optional-locks", "ls-files", "-o", "-i", "--exclude-standard", "-z")
    if code or ignored:
        raise ValueError("Automatic cleanup refuses ignored local files. Preserve evidence and remove only verified task scratch first.")


def check_automatic_stubs(root, actions):
    for cmd in actions:
        if cmd[0] == "unlink":
            stub = Path(cmd[1])
            expected = f"Read and follow {root / stub.name} and {root / '.ai/WORKFLOW.md'} before issue work."
            if is_link(stub) or stub.read_text(encoding="utf-8").splitlines() != [expected]:
                raise ValueError("The untracked instruction file is not the generated worktree stub")


def plan_cleanup(root, record, discard_ignored=False):
    """Return (problems, actions, ignored) for removing a finished task. Nothing is changed here.

    ignored lists the Git-ignored local files in the worktree that removing it would delete."""
    problems, actions, ignored = [], [], []
    wrong = mismatch(record)
    if wrong:
        return [wrong], actions, ignored
    pr = record["pr"]
    info = pr_info(root, pr) if pr else {}
    if info.get("state") != "MERGED" or info.get("headRefName") != record["branch"]:
        return ["The recorded PR is not confirmed merged for this branch"], actions, ignored
    if record["status"] != "COMPLETED":
        problems.append("Status is not COMPLETED")
    wt = Path(record["worktree"])
    registered = {Path(x[9:]).resolve() for x in git("worktree", "list", "--porcelain", "-z").split("\0") if x.startswith("worktree ")}
    if wt.exists():
        if wt.resolve() not in registered:
            problems.append("Worktree path is not a registered worktree")
        else:
            raw = subprocess.check_output(["git", "-C", str(wt), "status", "--porcelain=v1", "-z", "--ignored"], text=True, encoding="utf-8").split("\0")
            status, i = [], 0
            while i < len(raw):
                if raw[i]:
                    status.append(raw[i])
                    i += 2 if set(raw[i][:2]) & set("RC") else 1   # a rename or copy carries its source path as the next field
                else:
                    i += 1
            stubs = {"AGENTS.md", "CLAUDE.md"}
            ignored = local_files(wt, [x[3:] for x in status if x.startswith("!! ")])
            status = [x for x in status if not x.startswith("!! ")]
            unique = [x for x in status if not (x.startswith("?? ") and x[3:] in stubs
                      and (wt / x[3:]).read_text(encoding="utf-8", errors="replace").startswith("Read and follow"))]
            if unique:
                problems.append("Worktree has uncommitted or untracked work")
            if ignored and not discard_ignored:
                problems.append("Worktree has ignored local files that Git cannot restore (" + ", ".join(ignored[:8])
                                + (", ..." if len(ignored) > 8 else "") + "). Save what you need, or after the user authorizes deleting them rerun with --discard-ignored")
            if not unique and (not ignored or discard_ignored):
                actions += [["unlink", str(wt / x[3:])] for x in status]
                actions.append(["git", "worktree", "remove", str(wt)])
    tip = subprocess.run(["git", "rev-parse", "--verify", "-q", "refs/heads/" + record["branch"]], cwd=root, capture_output=True, text=True).stdout.strip()
    if tip:
        if tip != info.get("headRefOid"):
            problems.append("Local branch has commits that are not in the merged PR")
        else:
            actions.append(["git", "branch", "-d", "--", record["branch"]])
    return problems, actions, ignored


@contextlib.contextmanager
def locked(directory):
    # Kernel-owned lock. Closing the handle or process releases it, including on crashes.
    with (directory / "registry.lock").open("a+b") as f:
        deadline = time.monotonic() + 30
        while True:
            try:
                f.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise ValueError("Registry busy or unavailable")
                time.sleep(0.05)
        yield


def scope(root, raw):
    if not isinstance(raw, str):
        raise ValueError(f"Expected a literal repository-relative scope: {raw!r}")
    raw = raw.replace("\\", "/").rstrip("/")
    if not raw or any(c in raw for c in '*?[]:<>|"') or any(
        p in ("", ".", "..") or p.endswith((" ", ".")) for p in raw.split("/")
    ):
        raise ValueError(f"Expected a literal repository-relative scope: {raw!r}")
    path = (root / raw).resolve().relative_to(root).as_posix()
    parts = [p.casefold() for p in path.split("/")]
    if path == "." or parts[0] == ".git":
        raise ValueError("Git metadata is outside issue scope")
    if parts[0] == ".ai" and (len(parts) == 1 or parts[1] in LOCAL_AI):
        raise ValueError("Claim a specific file or folder under .ai (for example .ai/policies or .ai/project/engineering.md), "
                         "never .ai itself or the machine-local claims, tasks, cache and artifacts")
    return path


def overlap(a, b):
    a, b = a.casefold() + "/", b.casefold() + "/"
    return a.startswith(b) or b.startswith(a)


def retrying(action):
    """Windows refuses to replace a file while a reader has it open, and a reader can miss it during the replace. Both pass in milliseconds."""
    for attempt in range(40):
        try:
            return action()
        except (PermissionError, FileNotFoundError):
            if attempt == 39:
                raise
            time.sleep(0.05)


def load(path):
    return retrying(lambda: json.loads(path.read_text(encoding="utf-8"))) if path.exists() else {}


def save(path, records):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
            tmp = Path(f.name)
            json.dump(records, f, indent=2, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        retrying(lambda: os.replace(tmp, path))
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


# Engineering reports between sessions. Full report text lives in .ai/claims/reports/<id>.md (never rewritten), its state in
# .ai/claims/reports.json, both under the registry lock and next to the claims. A notification only says where to look.
REPORT_SECTIONS = ("Objective and scope", "Current state", "Findings", "Evidence and tests", "Tools and verification", "Next actions", "Decisions requiring authorization")
REPORT_TEMPLATE = """# <title>
Report ID is assigned on create. Source session: <your session slug>. Task or issue: <#N or id>.

## Objective and scope
## Current state
Completed work, commits, branches, issues and PRs, exact status.
## Findings
Each with severity, confidence, root cause and the evidence for it.
## Evidence and tests
Commands run with exact results, independent review and security findings, file and code references.
## Tools and verification
One line per important tool: expected yes/no; available yes/no; used yes/no; level reached (configured, installed, discoverable, executable, functional, agent-verified); result and limits; fallback. "none relevant" when no tool mattered. Name a tool as used only with execution evidence.
## Next actions
Recommended steps, dependencies, blockers, possible duplicates or conflicts, remaining risks and limitations.
## Decisions requiring authorization
What only the user can approve, or "none".
"""


def report_sections(text):
    """{lowercase heading: body} for the ## sections of a report."""
    out, name = {}, None
    for line in text.splitlines():
        if line.startswith("## "):
            name = line[3:].strip().casefold()
            out[name] = ""
        elif name is not None:
            out[name] += line + "\n"
    return out


def report_problems(text):
    sections = report_sections(text)
    problems = [f"missing section '## {x}'" for x in REPORT_SECTIONS if x.casefold() not in sections]
    problems += [f"section '## {x}' is empty or a placeholder" for x in REPORT_SECTIONS
                 if x.casefold() in sections and (len(sections[x.casefold()].strip()) < 12 or sections[x.casefold()].strip().upper() in ("TBD", "TODO"))]
    return problems


def strings(value):
    """Every text inside a JSON value, without recursion."""
    out, todo = [], [value]
    while todo:
        item = todo.pop()
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, (list, dict)):
            todo.extend(item.values() if isinstance(item, dict) else item)
    return out


def stored_result(check, roots):
    """Whether a verification entry names a non-empty file in .ai/artifacts of the checkout or of the claim's worktree."""
    names = set()
    for text in strings(check):
        text = text.replace("\\", "/")
        names.update(re.findall(r"""\.ai/artifacts/[^\s"'`<>|,;()\[\]{}]+""", text))
        names.update(re.findall(r"\.ai/artifacts/.+", text))        # a path with spaces that ends the text
    for name in (n for n in names if len(n) < 1000):
        name = re.sub(r":\d+$", "", name.rstrip(" \t.:)]}\"'`"))
        for base in roots:
            path = Path(os.path.normpath(base / name))
            try:
                if path.is_relative_to(base / ".ai/artifacts") and path.is_file() and path.stat().st_size:
                    return True
            except (OSError, ValueError):       # not a usable path
                continue
    return False


def skipped(check):
    """Whether an entry says 'not run' and why, as text or as the result of an object."""
    said = [check.get("result"), check.get("status")] if isinstance(check, dict) else [check]
    return any(isinstance(x, str) and re.match(r"\s*not run\W+\w", x, re.I) for x in said)


def skills_recorded(skills):
    """Whether the packet says which domain skills apply. It is the session's own word: nothing here can prove a skill was read."""
    entry = re.compile(r"\s*(none\s*:\s*\w|[^\s:]\S{0,99}\s*:\s*(loaded\b|not loaded\s*:\s*\w))", re.I)
    return isinstance(skills, list) and bool(skills) and all(isinstance(x, str) and entry.match(x) for x in skills)


def latest_packet(root, record):
    """Refuse to call a claim finished while its task packet is behind. The packet changed last is the live one.
    Packets are untrusted text: bounded, and no path in them is opened outside .ai/artifacts."""
    def spelled(path):
        return os.path.normcase(os.path.normpath(path))

    roots, issue, found = [root, Path(record["worktree"])], record["issue"], []
    for base in roots:
        for directory in (base / ".ai", base / ".ai/tasks"):
            if os.path.lexists(directory) and is_boundary(directory, base.stat().st_dev):
                raise ValueError("Unsafe task directory")
    for path in {p for base in roots for p in (base / ".ai/tasks").glob("*.json")}:
        changed = float("inf")              # a matching packet that cannot be read decides, and refuses
        try:
            info = path.lstat()
            if is_link(path) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("Unsafe packet")
            changed = info.st_mtime_ns
            data = json.loads(path.read_text(encoding="utf-8-sig")) if info.st_size <= 1_000_000 else None
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RecursionError):
            data = None
        fields = data if isinstance(data, dict) else {}
        worktree = fields.get("worktree")
        if (path.stem in (str(issue), f"issue-{issue}", f"task-{issue}") or str(fields.get("issue")).lstrip("#") == str(issue)
                or isinstance(worktree, str) and worktree and spelled(worktree) == spelled(record["worktree"])):
            found.append((changed, path, data))
    return max(found, key=lambda x: x[:2]) if found else None


def packet_check(root, record):
    issue = record["issue"]
    latest = latest_packet(root, record)
    if not latest:
        print(f"warning: no task packet for issue #{issue} in .ai/tasks, so its verification was not checked", file=sys.stderr)
        return
    roots = [root, Path(record["worktree"])]
    _, path, data = latest
    if isinstance(data, dict) and not skills_recorded(data.get("skills")):
        print(f"warning: the task packet {path.as_posix()!r} does not record in skills which domain skills apply. Each entry reads "
              "'NAME: loaded' or 'NAME: not loaded: REASON', or one reads 'none: REASON'", file=sys.stderr)
    checks = data.get("verification") if isinstance(data, dict) else None
    if not isinstance(data, dict):
        why = "it is not a readable JSON object of at most 1 MB"
    elif not isinstance(checks, list) or not checks:
        why = "verification is empty" if not checks else "verification is not a list"
    else:
        bare = [c for c in checks if not skipped(c) and not stored_result(c, roots)]
        if not bare:
            return
        why = "no stored result for " + "; ".join(repr(" ".join(strings(c))[:120]) for c in bare[:5])
    raise ValueError(f"The task packet {path.as_posix()!r} is behind the work: {why}. Bring its stages, verification and next_action up to date. "
                     "Each verification entry names its result file as .ai/artifacts/PATH, or starts with 'not run: REASON', "
                     "for example 'not run: GitHub Actions, the account has no credits'")


GATE = "crewkit/gate"
VERDICT = re.compile(r"\s*(approved?|pass(ed)?)(\s+with\s+(notes|comments))?\s*\.?\s*", re.I)
NOT_NEEDED = re.compile(r"\s*not needed\s*:\s*(?!reason\W*$)\w", re.I)      # the REASON of the sample is no reason
# Documentation is Markdown in docs/ and the root README. Files that steer agents are configuration wherever they are.
DOCS = re.compile(r"(docs/.+|README)\.md", re.I)
STEERING = re.compile(r"(^|/)(\.[^/]+/|(AGENTS|CLAUDE|GEMINI|SKILL)(\.[^/]*)?\.md$)", re.I)


def changes(wt, base, commit, dots="..."):
    """Every path a commit changes against the base branch, with modes and exact content on both sides. Two dots compare the commits directly."""
    r = subprocess.run(["git", "--no-replace-objects", "-C", str(wt), "diff", "--raw", "-z", "--no-abbrev", "--no-renames", "--no-ext-diff", "--ignore-submodules=none", f"{base}{dots}{commit}", "--"],
                       capture_output=True, timeout=60)
    if r.returncode:
        raise ValueError(f"Git cannot compare {commit[:12]} with {base}. Fetch, then retry")
    parts = r.stdout.decode("utf-8", "surrogateescape").split("\0")       # bytes, so that no name is folded into another
    return dict(zip(parts[1::2], parts[0::2]))


def is_documentation(files):
    """Only plain documentation files: a link or a submodule can carry the same name."""
    return bool(files) and all(DOCS.fullmatch(name) and not STEERING.search(name) and {*entry.lstrip(":").split()[:2]} <= {"000000", "100644"}
                               for name, entry in files.items())


def rule_path(path):
    """A path of change_checks as (excluded, pattern), or None when it could never match as meant."""
    if not isinstance(path, str):
        return None
    name = path.removeprefix("!").removesuffix("/")
    if name != name.strip() or name.startswith(":") or "\\" in name or {"", ".", ".."} & set(name.split("/")):
        return None
    return path.startswith("!"), name


def under(name, pattern):
    """Whether a changed path is the file or lies in the folder that a pattern names. Only * is special: any text, also across folders."""
    escaped = re.escape("/" + pattern).replace(r"/\*\*/", "/(?:.*/)?").replace(r"\*", ".*")
    return bool(re.fullmatch(escaped + "(?:/.*)?", "/" + name, re.S))


def below(module, pattern):
    """Whether a pattern can name something inside a submodule: then it names the submodule when cut at a folder or after a *."""
    return any(under(module, pattern[:i + (c == "*")]) for i, c in enumerate(pattern) if c in "/*")


def change_needs(root, files):
    """What change_checks in the project's own profile ask for these changed paths: ({check: path}, path that needs security or None).
    The profile comes from the primary checkout, so a task in a worktree cannot drop a rule on its own branch."""
    rules, checks, security = (profile(root) or {}).get("change_checks"), {}, None
    wrong = ValueError("change_checks in .ai/project.json must be a list of {\"paths\": [PATH], \"check\": NAME} or {\"paths\": [PATH], \"security\": true}, "
                       "with paths from the repository root such as src/auth")
    if rules is None:
        return checks, security
    if not isinstance(rules, list):
        raise wrong
    for rule in rules:
        if not isinstance(rule, dict) or not {"paths"} < rule.keys() <= {"paths", "check", "security"} or not isinstance(rule["paths"], list):
            raise wrong
        paths, check = [rule_path(p) for p in rule["paths"]], rule.get("check")
        if (None in paths or all(out for out, _ in paths) or rule.get("security", True) is not True
                or "check" in rule and not (isinstance(check, str) and check.strip() and ": " not in check)):
            raise wrong
        for name, entry in sorted(files.items()):
            # An update of a submodule can change anything below it.
            module = "160000" in entry.lstrip(":").split()[:2]
            if (any(not out and (under(name.casefold(), p.casefold()) or module and below(name.casefold(), p.casefold())) for out, p in paths)
                    and not any(out and under(name, p) for out, p in paths)):
                if check:
                    checks.setdefault(check.strip(), name)
                if rule.get("security"):
                    security = security or name
                break
    return checks, security


def names_check(text, check):
    return bool(re.search(r"(?<![\w-])" + re.escape(check) + r"(?![\w-])", text, re.I))


def passed(entry, check):
    """Whether an entry is about this check by its label and gives exit code 0: 'NAME: exit 0, PATH', or an object with name, check or command and exit.
    Words such as passed do not count, because text like 'did not pass' or '10 of 12 passed' has them too."""
    if isinstance(entry, dict):
        codes = [entry[k] for k in ("exit", "exit_code", "exitCode") if k in entry]
        label = " ".join(entry[k] for k in ("name", "check", "command") if isinstance(entry.get(k), str))
        good = bool(codes) and all(type(c) in (int, str) and str(c) == "0" for c in codes)
    else:
        label, _, said = entry.partition(": ") if isinstance(entry, str) else ("", "", "")
        good = bool(re.match(r"\s*exit(\s+code)?\s+0(?![\w.])", said, re.I))
    return good and names_check(label, check) and not failed(entry)


def failed(check):
    """Whether an entry itself says that the check failed."""
    if not isinstance(check, dict):
        return isinstance(check, str) and bool(re.match(r"\s*([^:]{1,100}:\s*)?(failed|failure|error|blocked)\b", check, re.I))
    codes = [check.get(k) for k in ("exit", "exit_code", "exitCode")]
    return any(isinstance(c, int) and c for c in codes) or any(failed(check.get(k)) for k in ("result", "status") if isinstance(check.get(k), str))


def review_problem(name, entry, wt, base, head, roots, docs_only):
    """Why a recorded review does not cover the head commit, or None."""
    if isinstance(entry, str) and NOT_NEEDED.match(entry):
        if name == "security" or docs_only:
            return None
        return "the reviewer can be 'not needed: REASON' only when the change is documentation"
    if not isinstance(entry, dict):
        return f"reviews.{name} is missing"
    if not isinstance(entry.get("verdict"), str) or len(entry["verdict"]) > 100 or not VERDICT.fullmatch(entry["verdict"]):
        return f"reviews.{name}.verdict is not 'approve' or 'approve with notes'"
    if not stored_result(entry.get("result"), roots):
        return f"reviews.{name}.result does not name a stored file in .ai/artifacts"
    reviewed = entry.get("commit")
    if not isinstance(reviewed, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", reviewed) or gitc(wt, "cat-file", "-e", reviewed + "^{commit}")[0]:
        return f"reviews.{name}.commit is not the full SHA of a commit in this repository"
    before, after = changes(wt, base, reviewed), changes(wt, base, head)
    moved = sorted(p for p in before.keys() | after.keys() if before.get(p) != after.get(p))
    if moved:
        return f"{len(moved)} file(s) changed after the {name} review of {reviewed[:12]}, for example {moved[0]!r}: ask the same reviewer to recheck them. If only the base moved, fetch it first"
    return None


def gate_evidence(root, record, head):
    """Refuse unless the packet's skills, results and reviews cover this commit. Returns what the caller must be told."""
    wt = Path(record["worktree"])
    latest = latest_packet(root, record)
    if not latest or not isinstance(latest[2], dict):
        raise ValueError(f"No readable task packet for issue #{record['issue']} in .ai/tasks")
    _, path, data = latest
    packet_check(root, record)
    base = str(profile(root)["base"])
    if base.startswith("-"):
        raise ValueError("Configure a verified base")
    roots, files = [root, wt], changes(wt, base, head)
    docs_only, ran = is_documentation(files), [c for c in data["verification"] if not skipped(c)]
    reviews = data.get("reviews") if isinstance(data.get("reviews"), dict) else {}
    problems = [review_problem(n, reviews.get(n), wt, base, head, roots, docs_only) for n in ("reviewer", "security")]
    checks, sensitive = change_needs(root, files)
    problems += [f"{path!r} changed, so verification needs a passed {check!r}, for example '{check}: exit 0, .ai/artifacts/PATH'" for check, path in checks.items()
                 if not any(passed(c, check) for c in ran)]
    if sensitive and isinstance(reviews.get("security"), str):
        problems.append(f"{sensitive!r} changed, so reviews.security cannot be 'not needed'")
    if not files:
        problems.append("the PR changes nothing")
    if not skills_recorded(data.get("skills")):
        problems.append("skills does not say which domain skills were loaded")
    if not docs_only and all(failed(c) for c in ran):
        problems.append("verification has no check that ran and passed")
    problems = [p for p in problems if p]
    if problems:
        raise ValueError(f"Not ready to merge: {'; '.join(problems)}. Fix the work or {path.as_posix()!r}, then rerun gate")
    notes = [f"{n} {' '.join(reviews[n].split())[:200]}" for n in ("reviewer", "security") if isinstance(reviews[n], str)]
    return notes + [f"recorded as failed: {' '.join(strings(c))[:120]}" for c in ran if failed(c)][:5]


def gate(root, directory, records, args):
    """Mark the head commit of a pull request as ready to merge, only with a claim, reviews and results that cover it."""
    def mark(state, said):
        repo = valid_repo(profile(root)["repository"])
        subprocess.run([*GH, "api", "--method", "POST", f"repos/{repo}/statuses/{head}", "-f", f"state={state}", "-f", f"context={GATE}",
                        "-f", f"description={said[:140]}", "--silent"], cwd=root, check=True, timeout=30, env=gh_env())
        audit(directory, event="gate", state=state, pr=int(args.pr), head=head, agent=args.agent, issue=args.issue,
              human_authorized=args.human_authorized, reason=args.reason[:500], notes=notes)

    notes = []
    if gitc(root, "config", "--local", "--get", "crewkit.workspace")[1] and gate_setting(root) is False:
        raise ValueError("The merge gate is off for this project, so no status was set and none is needed. If GitHub still asks for it, tell the user to run crewkit.py gate PROJECT apply")
    if not args.pr.isdecimal() or int(args.pr) < 1:
        raise ValueError("Use the numeric PR reference in this repository")
    info = pr_info(root, args.pr)
    head = info.get("headRefOid")
    if info.get("state") != "OPEN" or not isinstance(head, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head):
        raise ValueError(f"PR {args.pr} is not open against the base branch: {info.get('state')}")
    if args.human_authorized:
        reason = " ".join(args.reason.split())
        if not reason:
            raise ValueError("--human-authorized needs --reason: what the user approved and why no review is recorded")
        said = f"Authorized by the user: {reason}"
    else:
        record = records.get(str(args.issue))
        if not record or record["agent"] != args.agent:
            raise ValueError("No matching reservation for this owner. Reserve the issue first, or ask the user and use --human-authorized --reason TEXT")
        wt, state = Path(record["worktree"]), git_state(record)
        if info.get("headRefName") != record["branch"] or not state["branch_matches"]:
            raise ValueError("The PR, the claim and the worktree are not on the same branch")
        if state["dirty"] or gitc(wt, "rev-parse", "HEAD")[1] != head:
            raise ValueError("Commit and push the work first: the PR head must equal the clean worktree")
        try:
            notes = gate_evidence(root, record, head)
        except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
            # An earlier success on this commit must not outlive a refusal.
            try:
                mark("failure", f"Evidence for issue {args.issue} is incomplete")
            except (OSError, subprocess.SubprocessError) as error:
                print(f"warning: the refusal could not be shown on the PR, an older pass may still be there: {error}", file=sys.stderr)
            raise
        said = f"Review and results recorded for issue {args.issue}" + (", security not needed" if any(n.startswith("security") for n in notes) else "")
    mark("success", said)
    for note in notes:
        print(f"note: {note!r}")
    print(f"{GATE} passed for PR {args.pr} at {head[:12]}. A new commit needs a new gate. Merge with --match-head-commit {head}")


def user_open(entry):
    """A processed report that needs the user stays open until a user-authorized decision follows the processing."""
    done = entry.get("processed")
    return bool(done and done.get("needs_user") and not any(d.get("user_authorized") and d["at"] >= done["at"] for d in entry.get("decisions", [])))


def report_state(entry):
    for name, key in (("acknowledged", "ack"), ("processed", "processed"), ("read", "read")):
        if entry.get(key):
            return name
    notes = entry.get("notifications", [])
    return "notified" if notes and notes[-1].get("ok") else "created"      # the latest attempt decides; earlier ones stay in the history


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def report_commands(commands):
    r = commands.add_parser("report", help="Engineering reports between sessions")
    sub = r.add_subparsers(dest="rcmd", required=True)
    sub.add_parser("template")
    p = sub.add_parser("create")
    p.add_argument("agent")
    p.add_argument("--file", required=True, help="Markdown report with the required sections (see report template)")
    p.add_argument("--title", required=True)
    p.add_argument("--issue", type=int, default=0)
    p.add_argument("--to", default="first-mate", help="Session slug of the coordinator that must read it")
    p.add_argument("--kind", choices=("completion", "blocked", "finding", "decision"), default="completion")
    p = sub.add_parser("notify")
    p.add_argument("agent")
    p.add_argument("id")
    p.add_argument("--via", required=True, help="How the notification was sent, for example claude-session-message")
    p.add_argument("--ref", default="", help="Message id the transport returned")
    p.add_argument("--failed", action="store_true", help="The notification could not be delivered; the report stays pending for the coordinator")
    p = sub.add_parser("list")
    p.add_argument("--state", choices=("created", "notified", "read", "processed", "acknowledged", "pending"))
    p.add_argument("--all", action="store_true", help="Include superseded reports")
    p = sub.add_parser("show")
    p.add_argument("id")
    p = sub.add_parser("read")
    p.add_argument("agent")
    p.add_argument("id")
    p = sub.add_parser("review")
    p.add_argument("id")
    p.add_argument("--gh", action="store_true", help="Also ask GitHub (read only) about the issue and the branch's PRs")
    p = sub.add_parser("decide")
    p.add_argument("agent")
    p.add_argument("id")
    p.add_argument("--decision", required=True)
    p.add_argument("--user-authorized", action="store_true", help="The user made or approved this decision")
    p = sub.add_parser("process")
    p.add_argument("agent")
    p.add_argument("id")
    p.add_argument("--route", default="", help="Where the follow-up work goes")
    p.add_argument("--duplicate-of", default="")
    p.add_argument("--needs-user", action="store_true", help="A decision only the user can make is still open")
    p = sub.add_parser("ack")
    p.add_argument("agent")
    p.add_argument("id")
    p = sub.add_parser("overview")
    p.add_argument("--stale-hours", type=float, default=24)
    p.add_argument("--json", action="store_true")


def report_main(args, root, directory, records):
    index_path = directory / "reports.json"
    folder = directory / "reports"

    def load_index():
        return load(index_path)

    def entry_for(index, rid):
        if rid not in index:
            raise ValueError(f"No report {rid}")
        return index[rid]

    def content(entry):
        if not re.fullmatch(r"R-[A-Za-z0-9-]+", entry["id"]) or index.get(entry["id"]) is not entry:
            raise ValueError("Report index entry has an invalid id")
        path = folder / (entry["id"] + ".md")
        data = path.read_bytes() if path.is_file() else None
        if data is None or hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError(f"The text of report {entry['id']} is missing or was changed after it was created")
        return data.decode("utf-8")

    def need_recipient(entry, agent):
        if agent != entry["to"]:
            raise ValueError(f"Report {entry['id']} is addressed to {entry['to']}, not {agent}")

    def stale(entry, hours):
        if entry.get("superseded_by"):
            return True
        if entry.get("processed"):
            return False
        return (now() - datetime.datetime.fromisoformat(entry["created_at"])).total_seconds() > hours * 3600

    def row(e):
        return dict(id=e["id"], state=report_state(e), kind=e["kind"], issue=e["issue"], agent=e["agent"], to=e["to"], title=e["title"],
                    created_at=e["created_at"], decisions=len(e.get("decisions", [])), needs_user=user_open(e),
                    superseded_by=e.get("superseded_by"), duplicate_of=(e.get("processed") or {}).get("duplicate_of"))

    cmd = args.rcmd
    if cmd == "template":
        print(REPORT_TEMPLATE)
        return
    if cmd in ("list", "show", "review", "overview"):       # lock-free: the index is replaced atomically
        index = load_index()
        if cmd == "list":
            rows = [row(e) for e in index.values() if args.all or not e.get("superseded_by")]
            if args.state == "pending":
                rows = [r for r in rows if r["state"] in ("created", "notified")]
            elif args.state:
                rows = [r for r in rows if r["state"] == args.state]
            print(json.dumps(rows, indent=2, ensure_ascii=False))
        elif cmd == "show":
            print(json.dumps(entry_for(index, args.id), indent=2, ensure_ascii=False))
        elif cmd == "review":
            e = entry_for(index, args.id)
            same_issue = [row(o) for o in index.values() if o["id"] != e["id"] and e["issue"] and o["issue"] == e["issue"]]
            same_text = [o["id"] for o in index.values() if o["id"] != e["id"] and o["sha256"] == e["sha256"]]
            claim = records.get(str(e["issue"]))
            scopes = claim["scopes"] if claim else (e.get("claim") or {}).get("scopes", [])
            overlapping = [dict(issue=r["issue"], agent=r["agent"], status=r["status"], scopes=[x for x in r["scopes"] for y in scopes if overlap(x, y)])
                           for r in records.values() if r["issue"] != e["issue"] and any(overlap(x, y) for x in r["scopes"] for y in scopes)]
            out = dict(report=row(e), claim=claim, other_reports_same_issue=same_issue, identical_text=same_text, claims_overlapping_scopes=overlapping,
                       claims_same_issue=[r for r in records.values() if r["issue"] == e["issue"] and r is not claim] if e["issue"] else [])
            if args.gh:
                repo = profile(root).get("repository")
                lookups = {}
                repo = valid_repo(repo)
                for name, query in (("issue", ["issue", "view", str(e["issue"]), "--json", "number,title,state,assignees"]),
                                    ("pull_requests", ["pr", "list", "--head", e["branch"], "--state", "all", "--json", "number,state,url,title"])):
                    try:
                        lookups[name] = json.loads(subprocess.check_output([*GH, *query, "-R", repo], cwd=root, timeout=20, text=True, encoding="utf-8", env=gh_env()))
                    except (OSError, ValueError, subprocess.SubprocessError, TypeError) as error:
                        lookups[name] = dict(unavailable=str(error)[:200])
                out["github"] = lookups
            print(json.dumps(out, indent=2, ensure_ascii=False))
        else:
            rows = {r["id"]: r for r in (row(e) for e in index.values())}
            live = [r for r in rows.values() if not r["superseded_by"]]
            by_issue = {}
            for r in live:
                if r["issue"]:
                    by_issue.setdefault(r["issue"], set()).add(r["agent"])
            claims = [dict(issue=c["issue"], agent=c["agent"], status=c["status"], branch=c["branch"], scopes=c["scopes"], pr=c["pr"]) for c in records.values()]
            claim_agents = {}
            for c in records.values():
                claim_agents.setdefault(c["issue"], set()).add(c["agent"])
            conflicts = [dict(issue=i, sessions=sorted(a | claim_agents.get(i, set()))) for i, a in by_issue.items() if len(a | claim_agents.get(i, set())) > 1]
            out = dict(
                claims=claims,
                reports={s: [r["id"] for r in live if r["state"] == s] for s in ("created", "notified", "read", "processed", "acknowledged")},
                pending_for_coordinator=[r["id"] for r in live if r["state"] in ("created", "notified")],
                awaiting_source_ack=[r["id"] for r in live if r["state"] == "processed"],
                stale=[e["id"] for e in index.values() if stale(e, args.stale_hours)],
                superseded=[r["id"] for r in rows.values() if r["superseded_by"]],
                open_user_decisions=[r["id"] for r in live if r["needs_user"]],
                blocked=[c["issue"] for c in claims if c["status"] == "BLOCKED"] + [r["id"] for r in live if r["kind"] == "blocked" and r["state"] != "acknowledged"],
                duplicates=[r["id"] for r in rows.values() if r["duplicate_of"]],
                conflicts=conflicts)
            if args.json:
                print(json.dumps(out, indent=2, ensure_ascii=False))
            else:
                print(f"Claims: {len(claims)}  " + "  ".join(f"{k}={len(v)}" for k, v in out["reports"].items()))
                for k in ("pending_for_coordinator", "awaiting_source_ack", "open_user_decisions", "blocked", "stale", "duplicates"):
                    print(f"{k}: {', '.join(map(str, out[k])) or 'none'}")
                print("conflicts: " + ("; ".join(f"#{c['issue']} {','.join(c['sessions'])}" for c in conflicts) or "none"))
        return

    text = None
    if cmd == "create":                       # read before taking the registry lock, and bounded
        source = Path(args.file)
        if not source.is_file() or source.stat().st_size > 1_000_000:
            raise ValueError("--file must be a regular file of at most 1 MB")
        text = source.read_text(encoding="utf-8-sig")
        for label, value in (("title", args.title), ("--to", args.to)):
            if len(value) > 200:
                raise ValueError(f"{label} is too long")
    for label in ("decision", "route", "via", "ref", "duplicate_of"):
        if len(getattr(args, label, "") or "") > 1000:
            raise ValueError(f"--{label.replace('_', '-')} is too long")
    with locked(directory):
        records = load(directory / "active.json")
        index = load_index()
        folder.mkdir(exist_ok=True)
        if cmd == "create":
            if not re.fullmatch("[a-z][a-z0-9-]{0,62}", args.to):
                raise ValueError("Use a lowercase session slug for --to")
            if args.to == args.agent:
                raise ValueError("A report must go to another session than its author")
            if args.issue < 0:
                raise ValueError("--issue must not be negative")
            problems = report_problems(text)
            if problems:
                raise ValueError("Report is not complete: " + "; ".join(problems) + ". Run 'report template' for the structure")
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            # A stable completion title survives a restart even if the evidence was reworded.
            # Ordinary titles keep the existing correction and supersession rules.
            final = args.kind == "completion" and args.title.startswith("completion/") and len(args.title) > len("completion/")
            twin = next((e for e in index.values()
                         if e["agent"] == args.agent and e["issue"] == args.issue and not e.get("superseded_by")
                         and (e["sha256"] == digest or
                              (final and e["kind"] == args.kind and e["title"] == args.title and e["to"] == args.to))), None)
            if twin:
                print(json.dumps(dict(id=twin["id"], duplicate=True, state=report_state(twin))))
                return
            rid = f"R-{now().strftime('%Y%m%dT%H%M%S')}-{args.agent}-{args.issue}-{digest[:6]}"
            claim = records.get(str(args.issue)) if args.issue else None
            if claim and claim["agent"] == args.agent and args.kind == "completion":
                packet_check(root, claim)
            head = subprocess.run(["git", "rev-parse", "-q", "--verify", "HEAD"], capture_output=True, text=True, encoding="utf-8").stdout.strip()
            branch = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True, encoding="utf-8").stdout.strip()
            entry = dict(id=rid, agent=args.agent, to=args.to, issue=args.issue, kind=args.kind, title=args.title, sha256=digest, created_at=now().isoformat(),
                         branch=branch, head=head, claim=dict(agent=claim["agent"], status=claim["status"], scopes=claim["scopes"], branch=claim["branch"]) if claim else None,
                         notifications=[], decisions=[])
            for old in index.values():
                if (old["agent"] == args.agent and old["issue"] == args.issue and old["title"].casefold() == args.title.casefold() and not old.get("superseded_by")
                        and not old.get("decisions") and not old.get("processed")):       # a report that already has decisions stays on record
                    old["superseded_by"] = rid
                    entry["supersedes"] = old["id"]
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=folder, delete=False) as f:
                tmp = Path(f.name)
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            try:
                retrying(lambda: os.replace(tmp, folder / (rid + ".md")))
            finally:
                tmp.unlink(missing_ok=True)
            index[rid] = entry
            save(index_path, index)
            audit(directory, event="report-created", id=rid, agent=args.agent, to=args.to, issue=args.issue, sha256=digest)
            print(json.dumps(dict(id=rid, location=str(folder / (rid + ".md")), to=args.to, state="created")))
            return
        entry = entry_for(index, args.id)
        if cmd == "notify":
            if args.agent != entry["agent"]:
                raise ValueError("Only the session that wrote the report records its notification")
            # A transport receipt can be replayed after a restart. Keep explicit failure corrections.
            last = entry["notifications"][-1] if entry["notifications"] else None
            if (last and last["ok"] and not args.failed and last["via"] == args.via
                    and last.get("ref") == args.ref):
                print(json.dumps(row(entry)))
                return
            entry["notifications"].append(dict(at=now().isoformat(), via=args.via, ref=args.ref, ok=not args.failed))
            event = dict(event="report-notified", id=entry["id"], via=args.via, ok=not args.failed, ref=args.ref)
        elif cmd == "read":
            need_recipient(entry, args.agent)
            text = content(entry)
            entry["read"] = dict(by=args.agent, at=now().isoformat(), sha256=entry["sha256"])
            save(index_path, index)
            audit(directory, event="report-read", id=entry["id"], by=args.agent)
            print(text)
            return
        elif cmd == "decide":
            need_recipient(entry, args.agent)
            if not entry.get("read"):
                raise ValueError("Read the full report (report read) before recording a decision")
            content(entry)                                          # the stored text must still be the text that was read
            if entry.get("processed") and not args.user_authorized:
                raise ValueError("The report is already processed; only the user's answer (--user-authorized) can be added now")
            entry["decisions"].append(dict(at=now().isoformat(), by=args.agent, text=args.decision, user_authorized=args.user_authorized))
            event = dict(event="report-decision", id=entry["id"], by=args.agent, user_authorized=args.user_authorized, text=args.decision[:500])
        elif cmd == "process":
            need_recipient(entry, args.agent)
            if not entry.get("read"):
                raise ValueError("Read the full report (report read) before processing it")
            content(entry)
            if entry.get("processed"):
                raise ValueError("The report is already processed")
            if args.duplicate_of:
                twin = index.get(args.duplicate_of)
                if twin is None or twin["id"] == entry["id"]:
                    raise ValueError("--duplicate-of must name another existing report")
                if (twin.get("processed") or {}).get("duplicate_of"):
                    raise ValueError("The original is itself marked as a duplicate; point at the canonical report")
                if not (entry["issue"] and twin["issue"] == entry["issue"]) and twin["sha256"] != entry["sha256"]:
                    raise ValueError("A duplicate must concern the same issue or carry the same text")
                if not entry["decisions"]:
                    entry["decisions"].append(dict(at=now().isoformat(), by=args.agent, text=f"Duplicate of {twin['id']}", user_authorized=False))
            elif not entry["decisions"]:
                raise ValueError("Record the triage decision first (report decide), or mark it --duplicate-of another report")
            entry["processed"] = dict(by=args.agent, at=now().isoformat(), route=args.route, duplicate_of=args.duplicate_of, needs_user=args.needs_user)
            event = dict(event="report-processed", id=entry["id"], by=args.agent, route=args.route, duplicate_of=args.duplicate_of, needs_user=args.needs_user)
        elif cmd == "ack":
            if args.agent != entry["agent"]:
                raise ValueError("Only the source session acknowledges the decision on its report")
            if not entry.get("processed"):
                raise ValueError("The report has not been processed yet")
            if user_open(entry):
                raise ValueError("A decision only the user can make is still open on this report; record it with report decide --user-authorized")
            entry["ack"] = dict(by=args.agent, at=now().isoformat())
            event = dict(event="report-acknowledged", id=entry["id"], by=args.agent)
        save(index_path, index)
        audit(directory, **event)
        print(json.dumps(row(entry)))


TASK_NAME = r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}"


def own_packet(wt, agent, task):
    """The task packet of this checkout as bytes and as an object, only when it names this owner, task and checkout."""
    folder = wt / ".ai/tasks"
    source = folder / (task + ".json")
    for directory in (wt / ".ai", folder):
        if is_boundary(directory, wt.stat().st_dev):
            raise ValueError("Unsafe task directory")
    if os.path.lexists(source) and (is_link(source) or not source.is_file() or source.stat().st_nlink != 1):
        raise ValueError("Unsafe packet file")
    if gitc(wt, "check-ignore", "-q", "--", source.relative_to(wt).as_posix())[0] != 0:
        raise ValueError("Packet and checkpoint must be ignored and untracked")
    if source.stat().st_size > 1_000_000:
        raise ValueError("Oversize packet")
    raw = source.read_bytes()
    packet = json.loads(raw)
    if not isinstance(packet, dict) or packet.get("owner") != agent:
        raise ValueError("Packet owner mismatch")
    if packet.get("task_id") is None or str(packet["task_id"]) != task or str(packet.get("issue", task)).lstrip("#") != task:
        raise ValueError("Packet task mismatch")
    checkout = packet.get("worktree")
    if (not isinstance(checkout, str) or not Path(checkout).is_absolute()
            or os.path.normcase(os.path.normpath(checkout)) != os.path.normcase(str(wt))):
        raise ValueError("Packet belongs to another checkout")
    return raw, packet


PART = 30_000           # characters that one read returns whole in every provider, also under a 10,000 token output limit
CACHE_MINUTES = 5       # how long a provider keeps a finished reviewer's context cheap to continue
LARGE_REVIEW = 100_000  # characters of a full diff from which its reviewer's context is expensive to load again
# Prose shrinks to its changed words. Commands, examples, security text and text that looks like the word marks stay a normal diff.
NOT_PROSE = re.compile(r"`|~~~|<pre|\[-|-\]|\{\+|\+\}|^[-+ ](\t|    )|secur|auth|threat|privacy|permission|secret|token|passw", re.I | re.M)


def packet_gaps(packet, roots):
    """What another session would miss if it had to go on from this packet alone."""
    def said(key):
        return any(s.strip() for s in strings(packet.get(key)))

    gaps = [f"{k} is empty" for k in ("objective", "requirements_refs", "next_action") if not said(k)]
    if not said("approved_decisions"):
        gaps.append("approved_decisions is empty (write 'none: REASON' if nothing was decided)")
    if not skills_recorded(packet.get("skills")):
        gaps.append("skills does not say 'NAME: loaded', 'NAME: not loaded: REASON' or 'none: REASON'")
    checks = packet.get("verification")
    if not isinstance(checks, list) or not checks:
        return gaps + ["verification is empty"]
    gaps += [f"verification has no stored .ai/artifacts result and no 'not run: REASON' for {' '.join(strings(c))[:80]!r}"
             for c in checks if not skipped(c) and not stored_result(c, roots)][:5]
    ran = [c for c in checks if not skipped(c)]
    if ran and all(failed(c) for c in ran):
        gaps.append("verification has no check that ran and passed")
    return gaps


def review_parts(wt, start, end, only=None):
    """The change between two commits, with the list of its paths first, in parts that one read returns whole.
    Every path is listed, and one whose content is left out says so."""
    show = ("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=none", "-M")

    def run(*args):
        r = subprocess.run(["git", "--no-replace-objects", "-c", "core.quotepath=false", "-C", str(wt), *show, *args], capture_output=True, timeout=60)
        if r.returncode:
            raise ValueError("Git cannot build the review diff: " + r.stderr.decode("utf-8", "replace").strip()[:200])
        return r.stdout.decode("utf-8", "surrogateescape")

    fields, entries = iter(run("--name-status", "-z", start, end, "--").split("\0")), []
    for status in fields:
        if status:
            entries.append((status, [next(fields) for _ in range(2 if status[0] in "RC" else 1)]))
    listed, blocks = [], []
    for status, names in entries:
        if only is not None and not only & set(names):
            continue
        name, spec, note = names[-1], [":(literal,top)" + n for n in names], ""
        text = run(start, end, "--", *spec)
        if not text or re.search(r"^(Binary files .* differ|GIT binary patch)$", text, re.M) and "\n@@ " not in text:
            note = " (CONTENT NOT SHOWN: binary, or marked as binary)"
        elif any(SECRET_STRONG.match(Path(n).name) and not TEMPLATE_NAME.search(n) and not n.endswith(".json") for n in names):
            note = " (CONTENT NOT SHOWN: the name looks like a secret)"
        elif DOCS.fullmatch(name) and not STEERING.search(name) and not NOT_PROSE.search(name + "\n" + text.partition("\n@@")[2]):
            text, note = run("-U0", "--word-diff=plain", start, end, "--", *spec), " (changed words only)"
        listed.append(" ".join(f"{status} {' -> '.join(names)}{note}".splitlines()))
        if "NOT SHOWN" not in note:
            blocks.append(text)
    parts = [""]
    for text in ["".join(f"# {x}\n" for x in listed) + "\n", *blocks]:
        if parts[-1] and len(parts[-1]) + len(text) > PART:
            parts.append("")
        for line in text.splitlines(keepends=True):
            if parts[-1] and len(parts[-1]) + len(line) > PART:
                parts.append("")
            while len(line) > PART:
                parts[-1] += line[:PART]
                parts.append("")
                line = line[PART:]
            parts[-1] += line
    return listed, [x for x in parts if x]


def handover(root, records, args):
    """Check that the packet can carry the task on, then write the review files of the committed change."""
    wt, task = Path(git("rev-parse", "--show-toplevel")).resolve(), args.task
    if not re.fullmatch(TASK_NAME, task):
        raise ValueError("Invalid task filename")
    os.environ.update(GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")       # local objects only, and the index stays as it is
    roots = [wt, root]
    raw, packet = own_packet(wt, args.agent, task)
    for claim in (r for r in records.values() if same_path(r["worktree"], wt) or str(r["issue"]) == task):
        if (claim["agent"] != args.agent or str(claim["issue"]) != task or not same_path(claim["worktree"], wt)
                or git("branch", "--show-current") != claim["branch"]):
            raise ValueError("Handover owner, issue, checkout or branch differs from the claim")
        latest = latest_packet(root, claim)
        if not latest or latest[2] is None or latest[1].read_bytes() != raw:
            raise ValueError("Reconcile the latest task packet in the task checkout first")
    gaps = packet_gaps(packet, roots)
    if gaps:
        raise ValueError(f"The packet .ai/tasks/{task}.json cannot carry this task on yet: {'; '.join(gaps)}. Complete it, then rerun handover")
    code, dirty = gitc(wt, "-c", "core.fsmonitor=false", "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none")[:2]
    if code:
        raise ValueError("Git cannot tell whether the checkout is clean")
    if dirty:
        raise ValueError("Commit the change first: the review files show commits only. If you may not commit, hand over the diff as delivery.md describes")
    folder = wt / ".ai/artifacts" / task
    for directory in (folder.parent, folder):
        if os.path.lexists(directory) and is_boundary(directory, wt.stat().st_dev):
            raise ValueError("Unsafe artifact directory")
    if gitc(wt, "check-ignore", "-q", "--", (folder / "x").relative_to(wt).as_posix())[0] != 0:
        raise ValueError(".ai/artifacts must be ignored by Git")

    head = git("rev-parse", "HEAD")
    base = (profile(root) or {}).get("base") or packet.get("base_sha")
    start = "" if not isinstance(base, str) or base.startswith("-") else gitc(wt, "merge-base", base, "HEAD")[1].strip()
    if not start:
        raise ValueError(f"The base {base!r} is no commit here. Fetch it, or set base in .ai/project.json")
    listed, full = review_parts(wt, start, head)
    if not listed:
        raise ValueError("There is no change to review")
    checks, sensitive = change_needs(root, changes(wt, start, head))
    missing = [f"{check!r} (because of {path!r})" for check, path in checks.items() if not any(names_check(" ".join(strings(c)), check) for c in packet["verification"])]
    if missing:
        raise ValueError(f"This change needs more checks: {', '.join(missing)}. Run them and record each in verification as 'NAME: exit 0, .ai/artifacts/PATH', or as 'not run: NAME, REASON'")
    answer, written = dict(head=head, base=start, security_review="required" if sensitive else "decide by delivery.md"), [("review", start, full)]
    hidden = [x for x in listed if "NOT SHOWN" in x]
    if args.recheck:
        entry = (packet.get("reviews") or {}).get(args.recheck) if isinstance(packet.get("reviews"), dict) else None
        where = f"reviews.{args.recheck}"
        if not isinstance(entry, dict) or not isinstance(entry.get("commit"), str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", entry["commit"]):
            raise ValueError(f"{where} in the packet needs the verdict, the full SHA the reviewer read as commit, and the saved verdict as result")
        since = entry["commit"]
        if gitc(wt, "cat-file", "-e", since + "^{commit}")[0]:
            raise ValueError(f"{where}.commit is no commit here. Run handover without --recheck for a new review")
        name = entry.get("result")
        saved = [r / name for r in roots if isinstance(name, str) and re.fullmatch(r"\.ai/artifacts/[^:]+", name) and ".." not in Path(name).parts and stored_result(name, [r])]
        if not saved or not saved[0].is_file():
            raise ValueError(f"{where}.result does not name a stored file as .ai/artifacts/PATH")
        before, after = changes(wt, base, since), changes(wt, base, head)
        moved = {p for p in before.keys() | after.keys() if before.get(p) != after.get(p)}
        names, hunks = review_parts(wt, since, head, moved)
        if not moved:
            raise ValueError(f"Nothing changed after {where}.commit")
        # The gate also asks for a recheck of a path that only the base changed. It has no lines here, so name it.
        unseen = moved - changes(wt, since, head, "..").keys()
        base_only = sorted(p.encode("utf-8", "backslashreplace").decode() for p in unseen)
        minutes, size = max(0, int((now().timestamp() - saved[0].stat().st_mtime) / 60)), sum(map(len, full))
        fresh = minutes >= CACHE_MINUTES and size >= LARGE_REVIEW
        answer.update(since=since, moved_by_base_only=base_only, cheaper="fresh reviewer" if fresh else "same reviewer",
                      note=f"By cost only: verdict saved {minutes} min ago, full diff {size} characters. Where delivery.md requires a fresh reviewer, use one")
        written = [("changes", since, hunks)] + (written if fresh else [])
        hidden = [x for x in names + (listed if fresh else []) if "NOT SHOWN" in x]
        listed = names
    folder.mkdir(parents=True, exist_ok=True)
    cycle = 1 + max((int(m[1]) for p in folder.iterdir() if (m := re.match(r"handover-(\d+)-", p.name))), default=0)
    files = []
    for kind, origin, parts in written:
        for number, text in enumerate(parts, 1):
            path = folder / f"handover-{cycle}-{kind}-{number}.diff"
            with open(path, "x", encoding="utf-8", errors="backslashreplace", newline="\n") as handle:
                handle.write(f"# {kind} of {task}, part {number} of {len(parts)}, {origin} to {head}\n{text}")
            files.append(path.relative_to(wt).as_posix())
    answer.update(files=files, changed_paths=len(listed), not_shown=sorted(set(hidden)),
                  failed_checks=[" ".join(strings(c))[:120] for c in packet["verification"] if failed(c)][:5])
    print(json.dumps(answer, indent=2))


def checkpoint(root, records, args):
    """Render only owner-curated notes. The JSON packet remains authoritative."""
    wt = Path(git("rev-parse", "--show-toplevel")).resolve()
    task = args.task
    if not re.fullmatch(TASK_NAME, task):
        raise ValueError("Invalid task filename")
    claims = [r for r in records.values() if same_path(r["worktree"], wt)]
    config = profile(root)
    if not config or config.get("execution", "single") not in ("single", "multi"):
        raise ValueError("Invalid project profile")
    if claims or task in records or config.get("execution") == "multi":
        if len(claims) != 1 or wt not in registered_worktrees():
            raise ValueError("Expected one claim for this worktree")
        claim = claims[0]
        if (claim["agent"] != args.agent or str(claim["issue"]) != task
                or git("branch", "--show-current") != claim["branch"]):
            raise ValueError("Checkpoint owner, issue or branch differs from claim")

    folder = wt / ".ai/tasks"
    source, target = folder / (task + ".json"), folder / (task + ".compact.md")
    if os.path.lexists(target):
        if is_link(target) or not target.is_file() or target.stat().st_nlink != 1 or target.stat().st_size > 32_000:
            raise ValueError("Unsafe or oversize checkpoint file")
    if gitc(wt, "check-ignore", "-q", "--", target.relative_to(wt).as_posix())[0] != 0:
        raise ValueError("Packet and checkpoint must be ignored and untracked")
    raw, packet = own_packet(wt, args.agent, task)
    if claims:
        latest = latest_packet(root, claim)
        if not latest or (latest[1] != source and (latest[2] is None or latest[1].read_bytes() != raw)):
            raise ValueError("Reconcile the latest task packet in the task checkout first")
    notes = packet.get("compact_notes")
    if not isinstance(notes, str) or not notes.strip() or len(notes) > 4000:
        raise ValueError("Provide 1 to 4000 characters of sanitized compact_notes in the packet")
    head = git("rev-parse", "HEAD")
    body = (f"# Recovery for {task}\n\nOwner {args.agent} | HEAD {head}\n\n"
            f"Packet SHA-256 {hashlib.sha256(raw).hexdigest()}\n\n"
            "Verify current instructions, claim, working changes and pending checks before resuming.\n\n"
            + "\n".join("    " + line for line in notes.splitlines()) + "\n").encode()
    prefix = f"<!-- CrewKit checkpoint {task} {args.agent} ".encode()
    def render(data):
        return prefix + hashlib.sha256(data).hexdigest().encode() + b" -->\n" + data
    expected = render(body)
    prior = target.read_bytes() if target.exists() else None
    if args.check and prior != expected:
        raise ValueError("Missing or stale checkpoint. Reconcile from packet and source.")
    if prior != expected:
        if prior is not None and prior != render(prior.partition(b"\n")[2]):
            raise ValueError("Refusing to overwrite an edited or unrelated file")
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as handle:
            tmp = Path(handle.name)
            try:
                handle.write(expected)
                handle.flush()
                os.fsync(handle.fileno())
            except OSError:
                handle.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            if source.read_bytes() != raw or (target.read_bytes() if target.exists() else None) != prior:
                raise ValueError("Checkpoint inputs changed during save")
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    print(target.relative_to(wt).as_posix())


def main():
    for stream in (sys.stdout, sys.stderr):
        getattr(stream, "reconfigure", lambda **_: None)(encoding="utf-8", errors="replace")      # paths and branch names are UTF-8 whatever the console code page
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    report_commands(commands)
    note = commands.add_parser("checkpoint", help="Save or check an ignored task recovery note")
    note.add_argument("agent")
    note.add_argument("task", help="Packet filename stem, issue number for a claimed task")
    note.add_argument("--check", action="store_true", help="Verify note against packet and HEAD")
    p = commands.add_parser("handover", help="Check the packet and write the review files before a review")
    p.add_argument("agent")
    p.add_argument("task", help="Packet filename stem")
    p.add_argument("--recheck", choices=("reviewer", "security"), help="Later cycle: write what changed after the review recorded in the packet")
    workspace = commands.add_parser("workspace", help="Resolve or allocate a project-scoped temporary directory")
    workspace.add_argument("kind", choices=WORKSPACE_KINDS)
    workspace.add_argument("task", nargs="?")
    workspace.add_argument("--create", action="store_true", help="Create the task directory exclusively")
    commands.add_parser("list").add_argument("--verify", action="store_true", help="Add what Git reports for each claim (checked-out branch, dirty state)")
    p = commands.add_parser("gate", help="Mark a PR as ready to merge after checking its claim, reviews and results")
    p.add_argument("agent")
    p.add_argument("issue", type=int, nargs="?")
    p.add_argument("--pr", required=True)
    p.add_argument("--human-authorized", action="store_true", help="The user approved this PR without the recorded evidence, for example a framework sync")
    p.add_argument("--reason", default="", help="Shown on the pull request")
    for action in ("reserve", "update", "release", "worktree", "cleanup", "transfer"):
        p = commands.add_parser(action)
        p.add_argument("agent")
        if action == "reserve":
            p.add_argument("spec", help="JSON array of issue and scopes objects. Omit worktree for the managed path.")
        else:
            p.add_argument("issue", type=int)
        if action == "update":
            p.add_argument("--add-scope", action="append", default=[])
            p.add_argument("--status", choices=("CLAIMED", "IN_PROGRESS", "BLOCKED", "COMPLETED"))
            p.add_argument("--pr")
            p.add_argument("--stage", choices=STAGES, help="Where the work is now, for the user to follow")
            p.add_argument("--ask", help="A question only the user can answer, in English. It stays open until --answered")
            p.add_argument("--answered", action="store_true", help="The user answered the open question")
            p.add_argument("--sync-branch", action="store_true", help="Record the branch Git actually has checked out in the claim's worktree")
        if action == "release":
            p.add_argument("--human-authorized", action="store_true")
        if action == "transfer":
            p.add_argument("--to", required=True, help="Session slug of the new owner")
            p.add_argument("--human-authorized", action="store_true", help="The user explicitly handed this issue to the new owner")
            p.add_argument("--quiet-seconds", type=int, default=120, help="Refuse while the worktree changed more recently than this")
            p.add_argument("--reason", default="")
        if action == "cleanup":
            p.add_argument("--apply", action="store_true", help="Without it only the plan is printed")
            p.add_argument("--automatic", action="store_true", help="Apply the task-owned workspace safety checks")
            p.add_argument("--force-branch", action="store_true", help="Authorized force delete, only after the plan verified the tip equals the merged PR head")
            p.add_argument("--discard-ignored", action="store_true", help="Authorized: also delete the worktree's Git-ignored local files (settings, packets, secrets) listed in the plan")
    args = parser.parse_args()
    if args.cmd not in ("list", "report", "workspace") and not re.fullmatch("[a-z][a-z0-9-]{0,62}", args.agent):
        raise ValueError("Use a lowercase session slug")
    if args.cmd in ("report", "checkpoint") and getattr(args, "agent", None) and not re.fullmatch("[a-z][a-z0-9-]{0,62}", args.agent):
        raise ValueError("Use a lowercase session slug")
    root = shared_root()
    if args.cmd == "workspace":
        category = workspace_category(root, args.kind)
        target = workspace_task(root, args.kind, args.task) if args.task else category
        validate_workspace_target(root, target)
        if args.create:
            if not args.task or args.kind == "worktrees":
                raise ValueError("Create a named task directory, or use reserve and worktree for a linked worktree")
            target.mkdir(parents=True, exist_ok=False)
        print(json.dumps(dict(project_id=project_id(root), path=str(target), created=args.create)))
        return
    if (root / ".ai/claims").resolve() != root / ".ai/claims":
        raise ValueError("Unsafe registry path")
    directory = root / ".ai/claims"
    path = directory / "active.json"
    if args.cmd == "checkpoint" and not directory.exists():
        return checkpoint(root, {}, args)
    if args.cmd == "handover":
        return handover(root, load(path) if path.exists() else {}, args)
    if args.cmd == "list":
        # Registry replacements are atomic. A lookup needs neither a lock nor write access.
        try:
            records = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            records = {}
        if args.verify:
            def verified(record):
                try:
                    return dict(record, git=git_state(record))
                except (OSError, subprocess.SubprocessError, KeyError) as error:
                    return dict(record, git=dict(error=str(error)))
            records = {k: verified(v) for k, v in records.items()}
        print(json.dumps(records, indent=2, ensure_ascii=False))
        return
    directory.mkdir(parents=True, exist_ok=True)
    if args.cmd == "report":
        return report_main(args, root, directory, load(path))
    if args.cmd == "gate":
        return gate(root, directory, load(path), args)
    with locked(directory):
        records = load(path)
        if args.cmd == "checkpoint":
            return checkpoint(root, records, args)
        begin, finish, notes = None, None, []
        if args.cmd == "reserve":
            batch = json.loads(Path(args.spec).read_text(encoding="utf-8-sig"))
            if not isinstance(batch, list) or not batch:
                raise ValueError("Expected at least one reservation")
            for entry in batch:
                n = entry["issue"]
                supplied = entry.get("worktree")
                wt = Path(supplied) if supplied is not None else workspace_task(
                    root, "worktrees", f"{args.agent}-issue-{n}")
                if type(n) is not int or n < 1 or str(n) in records:
                    raise ValueError(f"Invalid or reserved issue: {n}")
                if not isinstance(entry.get("existing", False), bool):
                    raise ValueError('"existing" must be true or false')
                existing = entry.get("existing", False)
                branch = f"{args.agent.split('-')[0]}/{args.agent}/issue-{n}"
                if existing:
                    # Adopt a checkout that already exists: nothing is created or moved, and the branch is whatever Git says.
                    if not wt.is_absolute() or not wt.is_dir():
                        raise ValueError("An existing worktree must be an absolute path to a checkout that exists")
                    wt = wt.resolve()
                    common = Path(git("-C", str(wt), "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
                    if wt == root or wt not in registered_worktrees() or common != Path(git("rev-parse", "--path-format=absolute", "--git-common-dir")).resolve():
                        raise ValueError(f"{wt} is not a linked worktree of this repository")
                    branch = gitc(wt, "symbolic-ref", "--short", "-q", "HEAD")[1]
                    if not branch or protected(root, branch):
                        raise ValueError("The existing worktree must be on its own task branch: not detached, not the base branch, not main or master")
                    for r in records.values():
                        if r["branch"] == branch or same_path(r["worktree"], wt) or wt.is_relative_to(Path(r["worktree"]).resolve()) or Path(r["worktree"]).resolve().is_relative_to(wt):
                            raise ValueError(f"Issue #{r['issue']} already claims this worktree or branch")
                    notes.append(dict(issue=n, adopted=str(wt), branch=branch, dirty=git_state(dict(worktree=str(wt), branch=branch))["dirty"]))
                else:
                    expected = workspace_task(root, "worktrees", f"{args.agent}-issue-{n}")
                    if wt != expected or wt.exists():
                        raise ValueError(f"Omit worktree or use the designated task path: {expected}")
                    for other in [root, *registered_worktrees(), *(Path(r["worktree"]) for r in records.values())]:
                        if wt.is_relative_to(other) or other.is_relative_to(wt):
                            raise ValueError(f"Worktree path overlaps {other}")
                scopes = entry["scopes"]
                if not isinstance(scopes, list) or not scopes:
                    raise ValueError("Provide at least one file or directory scope")
                records[str(n)] = dict(issue=n, agent=args.agent, status="CLAIMED",
                    reserved_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    branch=branch, worktree=str(wt),
                    scopes=[scope(root, s) for s in scopes], pr=None,
                    **(dict(chat=chat) if (chat := current_chat()) else {}),
                    **(dict(adopted=True) if existing else dict(project_workspace=project_id(root))))
        else:
            record = records.get(str(args.issue))
            if not record or record["agent"] != args.agent:
                raise ValueError("No matching reservation for this owner")
            if args.cmd == "worktree" and record.get("adopted"):
                wrong = mismatch(record)
                if wrong or not git_state(record)["registered"]:
                    raise ValueError(wrong or "The adopted worktree is missing or no longer registered")
                print("adopted worktree verified, nothing to create")
                return
            if args.cmd == "transfer":
                if not args.human_authorized:
                    raise ValueError("Handing a claim to another agent needs the user's explicit authorization: rerun with --human-authorized")
                if not re.fullmatch("[a-z][a-z0-9-]{0,62}", args.to) or args.to == args.agent:
                    raise ValueError("Use a different lowercase session slug for the new owner")
                wrong = mismatch(record)
                if wrong:
                    raise ValueError(wrong)
                state = git_state(record)
                if state["worktree_exists"] and not state["registered"]:
                    raise ValueError(f"{record['worktree']} exists but is not a registered worktree of this repository, so nothing about it can be verified")
                if state["registered"]:
                    age, lock = activity(Path(record["worktree"]))
                    if lock:
                        raise ValueError(f"{lock} exists: a Git command is running in the worktree. Wait for it, then retry")
                    if age < max(0, args.quiet_seconds):
                        raise ValueError(f"The worktree changed {int(age)} s ago, so the previous owner may still be writing. Stop that session, "
                                         f"wait {args.quiet_seconds} s or rerun with a smaller --quiet-seconds once you are sure it is idle")
                head = gitc(record["worktree"], "rev-parse", "-q", "--verify", "HEAD")[1] if state["registered"] else ""
                fact = {"from": record["agent"], "to": args.to, "issue": record["issue"], "branch": record["branch"],
                        "worktree": record["worktree"], "head": head, "reason": args.reason[:500], "verified": state["registered"],
                        "authorized_by": "flag"}
                record["agent"] = args.to
                record.pop("chat", None)        # the new owner's first update records its own
                record.setdefault("transfers", []).append(dict(at=datetime.datetime.now(datetime.timezone.utc).isoformat(), **{k: fact[k] for k in ("from", "to", "head", "reason", "verified")}))
                begin = lambda: audit(directory, event="transfer-begin", **fact)
                finish = lambda: audit(directory, event="transfer-done", **fact)
            elif args.cmd == "worktree":
                base = profile(root).get("base")
                if not base or base.startswith("-"):
                    raise ValueError("Configure a verified base")
                sha = git("rev-parse", "--verify", base + "^{commit}")
                wt = Path(record["worktree"])
                workspace = workspace_category(root, "worktrees")
                if not record.get("project_workspace"):
                    raise ValueError("Legacy reservation cannot create a new worktree. Coordinate a new managed reservation.")
                validate_workspace_target(root, wt)
                if record["project_workspace"] != project_id(root) or wt.parent != workspace:
                    raise ValueError("Project workspace changed after reservation")
                try:
                    wt.lstat()
                except FileNotFoundError:
                    pass
                else:
                    raise ValueError("Reserved worktree destination already exists")
                git("worktree", "add", "--no-track", "-b", record["branch"], str(wt), sha)
                if workspace_contains(workspace, wt):
                    record["temporary_workspace"] = str(workspace)
                    save(path, records)
                if (root / ".ai/scripts/bootstrap.py").is_file():
                    subprocess.run([sys.executable, root / ".ai/scripts/bootstrap.py", record["worktree"]], check=True)
                    return
                # Local entry points, never overwrite a checked-out instruction file.
                for name in ("AGENTS.md", "CLAUDE.md"):
                    destination = Path(record["worktree"]) / name
                    with destination.open("x", encoding="utf-8") as f:
                        f.write(f"Read and follow {root / name} and {root / '.ai/WORKFLOW.md'} before issue work.\n")
                return
            elif args.cmd == "release":
                if not args.human_authorized:
                    wrong = mismatch(record)
                    if wrong:
                        raise ValueError(wrong)
                    pr = record["pr"]
                    info = pr_info(root, pr) if pr else {}
                    if info.get("state") != "MERGED" or info.get("headRefName") != record["branch"]:
                        raise ValueError("Merge the recorded PR or obtain explicit human release")
                del records[str(args.issue)]
            elif args.cmd == "cleanup":
                if args.automatic and (args.discard_ignored or args.force_branch):
                    raise ValueError("Automatic cleanup cannot discard ignored files or force-delete a branch")
                if args.automatic:
                    check_automatic_cleanup(root, record, records)
                problems, actions, ignored = plan_cleanup(root, record, args.discard_ignored)
                if args.automatic and not problems:
                    check_automatic_stubs(root, actions)
                print(json.dumps(dict(issue=args.issue, problems=problems, actions=actions, ignored_files=ignored,
                                      discard_ignored=args.discard_ignored, release_claim=not problems), indent=2))
                if problems:
                    raise ValueError("Cleanup refused: " + "; ".join(problems))
                if not args.apply:
                    return
                kept = None
                for cmd in actions:
                    if cmd[0] == "unlink":
                        Path(cmd[1]).unlink()
                        continue
                    if cmd[:3] == ["git", "branch", "-d"]:
                        if subprocess.run(cmd, cwd=root).returncode:
                            if not args.force_branch:
                                kept = record["branch"]
                                continue
                            # Squash merge: the tip equals the merged PR head (checked in the plan) and the user authorized it.
                            cmd = ["git", "branch", "-D", "--", record["branch"]]
                        else:
                            continue
                    subprocess.run(cmd, cwd=root, check=True)
                if kept:
                    raise ValueError(f"Branch {kept} was not deleted by Git (not an ancestor, for example after a squash merge). "
                                     "The claim is kept. After the user authorizes it, rerun with --apply --force-branch.")
                del records[str(args.issue)]
                if args.automatic:
                    finish = lambda: audit(directory, event="automatic-cleanup", issue=args.issue,
                                           agent=args.agent, worktree=record["worktree"], branch=record["branch"])
            else:
                if args.sync_branch:
                    state = git_state(record)
                    if not state["registered"] or not state["branch"]:
                        raise ValueError("The claim's worktree must exist, be registered and have a branch checked out")
                    if protected(root, state["branch"]):
                        raise ValueError(f"{state['branch']} is the base or a long-lived branch, not a task branch")
                    if any(r["branch"] == state["branch"] for r in records.values() if r is not record):
                        raise ValueError(f"{state['branch']} belongs to another claim")
                    record["branch"] = state["branch"]
                record["scopes"] = sorted(set(record["scopes"] + [scope(root, s) for s in args.add_scope]))
                if args.status == "COMPLETED":
                    packet_check(root, record)
                if args.status:
                    record["status"] = args.status
                if args.pr:
                    if not args.pr.isdecimal() or int(args.pr) < 1:
                        raise ValueError("Use the numeric PR reference in this repository")
                    record["pr"] = int(args.pr)
                moment = now().isoformat()
                if args.stage and args.stage != record.get("stage"):
                    record.update(stage=args.stage, stage_at=moment)
                if args.ask is not None:
                    question = " ".join(args.ask.split())
                    if args.answered or not 1 <= len(question) <= 300:
                        raise ValueError("--ask takes one question of up to 300 characters, without --answered")
                    record["ask"] = dict(text=question, at=moment)
                if args.answered:
                    record.pop("ask", None)
                chat = current_chat()
                if chat:
                    record["chat"] = chat
        rows = list(records.values())
        for i, a in enumerate(rows):
            for b in rows[i + 1:]:
                for x in a["scopes"]:
                    for y in b["scopes"]:
                        if overlap(x, y):
                            raise ValueError(f"Scope conflict #{a['issue']} {x} / #{b['issue']} {y}")
        if begin:
            begin()     # intent first: a crash before the replace below leaves the old owner in charge
        save(path, records)
        for note in notes:
            print(json.dumps(note))
        if finish:
            try:
                finish()
            except OSError as error:
                print(f"warning: the operation is recorded in the registry but the audit log could not be written: {error}", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
