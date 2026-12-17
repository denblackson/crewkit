"""Local shared issue registry. Run with Python 3 from any worktree."""
import argparse
import re
import contextlib
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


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


def pr_info(root, pr):
    """State of the recorded PR as GitHub reports it, for the repository and base branch named in project.json."""
    config = profile(root)
    repo = config.get("repository")
    base = str(config.get("base") or "").removeprefix("origin/")
    if not repo or not base:
        raise ValueError("project.json must name the repository and the base branch before a merge can be verified")
    command = [*GH, "pr", "view", str(pr), "-R", repo, "--json", "state,headRefName,headRefOid,baseRefName"]
    env = {k: v for k, v in os.environ.items() if k not in ("GH_REPO", "GH_HOST")}
    info = json.loads(subprocess.check_output(command, cwd=root, timeout=15, text=True, encoding="utf-8", env=env))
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


def main():
    for stream in (sys.stdout, sys.stderr):
        getattr(stream, "reconfigure", lambda **_: None)(encoding="utf-8", errors="replace")      # paths and branch names are UTF-8 whatever the console code page
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("list").add_argument("--verify", action="store_true", help="Add what Git reports for each claim (checked-out branch, dirty state)")
    for action in ("reserve", "update", "release", "worktree", "cleanup", "transfer"):
        p = commands.add_parser(action)
        p.add_argument("agent")
        if action == "reserve":
            p.add_argument("spec", help="JSON file containing an array of issue/worktree/scopes objects")
        else:
            p.add_argument("issue", type=int)
        if action == "update":
            p.add_argument("--add-scope", action="append", default=[])
            p.add_argument("--status", choices=("CLAIMED", "IN_PROGRESS", "BLOCKED", "COMPLETED"))
            p.add_argument("--pr")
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
            p.add_argument("--force-branch", action="store_true", help="Authorized force delete, only after the plan verified the tip equals the merged PR head")
            p.add_argument("--discard-ignored", action="store_true", help="Authorized: also delete the worktree's Git-ignored local files (settings, packets, secrets) listed in the plan")
    args = parser.parse_args()
    if args.cmd != "list" and not re.fullmatch("[a-z][a-z0-9-]{0,62}", args.agent):
        raise ValueError("Use a lowercase session slug")
    root = shared_root()
    if (root / ".ai/claims").resolve() != root / ".ai/claims":
        raise ValueError("Unsafe registry path")
    directory = root / ".ai/claims"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "active.json"
    if args.cmd == "list":
        # No lock: the registry is replaced atomically, so a read is always whole, and git work never holds up other agents.
        records = load(path)
        if args.verify:
            def verified(record):
                try:
                    return dict(record, git=git_state(record))
                except (OSError, subprocess.SubprocessError, KeyError) as error:
                    return dict(record, git=dict(error=str(error)))
            records = {k: verified(v) for k, v in records.items()}
        print(json.dumps(records, indent=2, ensure_ascii=False))
        return
    with locked(directory):
        records = load(path)
        begin, finish, notes = None, None, []
        if args.cmd == "reserve":
            batch = json.loads(Path(args.spec).read_text(encoding="utf-8-sig"))
            if not isinstance(batch, list) or not batch:
                raise ValueError("Expected at least one reservation")
            for entry in batch:
                n = entry["issue"]
                wt = Path(entry["worktree"])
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
                    if not wt.is_absolute() or wt.exists():
                        raise ValueError("Choose a new absolute worktree path")
                    wt = wt.resolve()
                    for other in [root, *registered_worktrees(), *(Path(r["worktree"]) for r in records.values())]:
                        if wt.is_relative_to(other) or other.is_relative_to(wt):
                            raise ValueError(f"Worktree path overlaps {other}")
                scopes = entry["scopes"]
                if not isinstance(scopes, list) or not scopes:
                    raise ValueError("Provide at least one file or directory scope")
                records[str(n)] = dict(issue=n, agent=args.agent, status="CLAIMED",
                    reserved_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    branch=branch, worktree=str(wt),
                    scopes=[scope(root, s) for s in scopes], pr=None, **(dict(adopted=True) if existing else {}))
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
                record.setdefault("transfers", []).append(dict(at=datetime.datetime.now(datetime.timezone.utc).isoformat(), **{k: fact[k] for k in ("from", "to", "head", "reason", "verified")}))
                begin = lambda: audit(directory, event="transfer-begin", **fact)
                finish = lambda: audit(directory, event="transfer-done", **fact)
            elif args.cmd == "worktree":
                base = profile(root).get("base")
                if not base or base.startswith("-"):
                    raise ValueError("Configure a verified base")
                sha = git("rev-parse", "--verify", base + "^{commit}")
                git("worktree", "add", "--no-track", "-b", record["branch"], record["worktree"], sha)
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
                problems, actions, ignored = plan_cleanup(root, record, args.discard_ignored)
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
                if args.status:
                    record["status"] = args.status
                if args.pr:
                    if not args.pr.isdecimal() or int(args.pr) < 1:
                        raise ValueError("Use the numeric PR reference in this repository")
                    record["pr"] = int(args.pr)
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
                print(f"warning: the transfer is recorded in the registry but the audit log could not be written: {error}", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
