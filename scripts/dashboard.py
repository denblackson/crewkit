"""Read-only page of a project's tasks. Usage: python scripts/crewkit.py dashboard ROOT [--open] [--watch | --stop | --shortcut FOLDER]

It shows the claims by stage, the chat of each one, what waits for the user, and the open GitHub issues. It writes
<project>/dashboard.html into the CrewKit projects folder (crewkit.workspace, or projects/ in this checkout) and nothing in the
project. <project> is the name coord.py gives the project's workspaces, so every worktree of a project shares one page. Only this
script uses the network, to read the issue list with gh. The page itself loads nothing, and never holds the text of a report."""
import base64
import contextlib
import datetime
import hashlib
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.parse import quote

F = Path(__file__).resolve().parents[1]
sys.path.append(str(F / "core/templates"))      # last: that folder also has a tools.py and a graph.py
import coord  # noqa: E402  (coord.py also stops Windows from finding git in the current directory)

HEARTBEAT = 20      # seconds between redraws by --watch without a change. The page calls itself old after 60 (see page.js)
ISSUES_EVERY = 300  # seconds between two questions to GitHub
PAGE, ISSUES = "dashboard.html", "github.json"
UI = Path(__file__).resolve().parent / "dashboard_ui"
STYLE, SCRIPT = ((UI / name).read_text(encoding="utf-8") for name in ("page.css", "page.js"))
TEXT = json.loads((UI / "text.json").read_text(encoding="utf-8"))
# What a claim's status says about its stage while its owner has not recorded one.
GUESS = {"CLAIMED": "design", "IN_PROGRESS": "develop", "BLOCKED": "develop", "COMPLETED": "merge"}
MADE = "# Made by CrewKit: crewkit.py dashboard --shortcut\n"


def plain(value):
    """A registry value as text, or None. It is untrusted: the page only ever adds it as text."""
    return None if value in (None, "") else str(value)


def number(value):
    return value if type(value) is int and value > 0 else None


def mapping(value):
    return value if isinstance(value, dict) else {}


def briefly(action):
    """coord.retrying with a shorter limit: a watcher tries again a second later anyway."""
    for _ in range(4):
        try:
            return action()
        except (PermissionError, FileNotFoundError):
            time.sleep(0.02)
    return action()


def read(path):
    """(records or None, problem code or None, its detail) of one registry file."""
    try:
        try:
            briefly(path.stat)
        except FileNotFoundError:       # still absent after the retries, so not a file being replaced
            return None, "missing", ""
        data = json.loads(briefly(path.read_bytes).decode("utf-8"))     # as strict as coord.py: no other encoding, no BOM
        return (data, None, "") if isinstance(data, dict) else (None, "damaged", "it is not a JSON object")
    except OSError as error:
        return None, "busy", f"{type(error).__name__}: {error}"
    except (ValueError, RecursionError) as error:
        return None, "damaged", f"{type(error).__name__}: {error}"


def repository(root):
    try:
        return coord.valid_repo(coord.profile(root).get("repository"))
    except (OSError, ValueError, AttributeError, RecursionError):
        return None


def json_file(path):
    """A JSON object from a file that another program owns, or {}. Its format may change, so nothing here is required."""
    try:
        return mapping(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError):
        return {}


def last_title(path, key):
    """The newest value of key in the last part of a JSON lines file."""
    try:
        with path.open("rb") as f:
            f.seek(max(0, path.stat().st_size - 200_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        if f'"{key}"' in line:
            with contextlib.suppress(ValueError, RecursionError):
                if title := plain(mapping(json.loads(line)).get(key)):
                    return title
    return None


def claude_sessions():
    """Running Claude Code sessions by chat window and by session id. The .key files next to them are never read."""
    found = {}
    for path in (Path.home() / ".claude/sessions").glob("*.json"):
        data = json_file(path)
        for key in ("sessionId", "hostSessionId"):
            if isinstance(data.get(key), str):
                found[data[key]] = data
    return found


def chat(record, sessions):
    """Name, link and state of the chat that a claim records, or None. Only the title is taken from a transcript."""
    record = mapping(record)
    app, ident, window = record.get("app"), str(record.get("id")), str(record.get("window"))
    if not re.fullmatch(r"[0-9a-f-]{36}", ident):
        return None
    if app == "antigravity":
        return dict(name="Antigravity", url=None, state=None, since=None)
    if app == "codex":
        names = {}
        with contextlib.suppress(OSError, ValueError, RecursionError):
            for line in (Path.home() / ".codex/session_index.jsonl").read_text(encoding="utf-8").splitlines():
                row = mapping(json.loads(line))
                names[str(row.get("id"))] = plain(row.get("thread_name"))
        return dict(name=names.get(ident) or "Codex", url=None, state=None, since=None)
    window = window if re.fullmatch(r"local_[0-9a-f-]{36}", window) else None
    live = sessions.get(window) or sessions.get(ident)
    since = None
    if live:
        with contextlib.suppress(TypeError, ValueError, OverflowError, OSError):
            since = datetime.datetime.fromtimestamp(live.get("statusUpdatedAt") / 1000, datetime.timezone.utc).isoformat()
    name = plain((live or {}).get("name"))
    if not name:
        name = next((t for p in (Path.home() / ".claude/projects").glob(f"*/{ident}.jsonl") if (t := last_title(p, "customTitle"))), None)
    state = ("busy" if live.get("status") == "busy" else "idle" if since else None) if live else "closed"
    return dict(name=name, url=f"claude://claude.ai/epitaxy/{window}" if window else None, state=state, since=since)


def task(claim, sessions, titles, base):
    issue, status = number(claim.get("issue")), plain(claim.get("status"))
    stage, ask, scopes, pr = claim.get("stage"), mapping(claim.get("ask")), claim.get("scopes"), number(claim.get("pr"))
    guessed = stage not in coord.STAGES
    return dict(
        issue=issue or plain(claim.get("issue")) or "?", title=titles.get(issue), agent=plain(claim.get("agent")) or "?", branch=plain(claim.get("branch")),
        url=f"{base}/issues/{issue}" if base and issue else None, pr=pr, prUrl=f"{base}/pull/{pr}" if base and pr else None,
        scopes=[str(s) for s in scopes] if isinstance(scopes, list) else [], reserved=plain(claim.get("reserved_at")),
        stage=coord.STAGES.index(GUESS.get(status, "develop") if guessed else stage), guessed=guessed, stageAt=plain(claim.get("stage_at")),
        blocked=status == "BLOCKED", completed=status == "COMPLETED",
        ask=dict(text=plain(ask["text"]), at=plain(ask.get("at"))) if plain(ask.get("text")) else None, chat=chat(claim.get("chat"), sessions))


def sort_reports(index):
    """(reports that wait for the user, reports that wait for an agent, number of unusable records), with coord.py's meaning."""
    owner, agents, broken = [], [], 0
    for report in index.values():
        try:
            if report.get("superseded_by"):
                continue
            row = dict(id=plain(report.get("id")) or "?", title=plain(report.get("title")) or "?", agent=plain(report.get("agent")) or "?",
                       to=plain(report.get("to")) or "?", at=plain(report.get("created_at")), text=None)
            state = coord.report_state(report)
            if coord.user_open(report):
                notes = [plain(d.get("text")) for d in report.get("decisions", [])]
                owner.append(dict(row, text=" ".join(filter(None, [plain(report["processed"].get("route")), *notes[-1:]]))))
            elif state in ("created", "notified", "read"):
                agents.append(row)
        except (AttributeError, KeyError, TypeError):
            broken += 1
    for rows in (owner, agents):
        rows.sort(key=lambda r: str(r["at"]))       # longest waiting first
    return owner, agents, broken


def board(directory, cache=None):
    """Everything the page shows, as plain data. It never raises for bad registry content: problems say what is wrong."""
    root = directory.parents[1]
    repo = repository(root)
    base = "https://github.com/" + repo if repo else None
    claims, claims_problem, claims_detail = read(directory / "active.json")
    index, index_problem, index_detail = read(directory / "reports.json")
    problems = []

    def problem(code, file, detail=""):
        problems.append(dict(code=code, file=file, detail=str(detail)))
    if claims_problem == "missing":
        problem("noClaims", str(directory / "active.json"))
    elif claims_problem:
        problem(claims_problem, "active.json", claims_detail)
    if index_problem == "missing" and any((directory / "reports").glob("*.md")):
        problem("noReports", str(directory / "reports.json"))
    elif index_problem == "missing":            # normal until the first report
        index = {}
    elif index_problem:
        problem(index_problem, "reports.json", index_detail)

    cache = mapping(cache)
    items = None
    if isinstance(cache.get("items"), list):
        items = [dict(number=i["number"], title=str(i.get("title")), labels=[str(x) for x in i["labels"]] if isinstance(i.get("labels"), list) else [], url=f"{base}/issues/{i['number']}")
                 for i in cache["items"] if isinstance(i, dict) and number(i.get("number"))] if base else None
    titles = {number(int(k)): plain(v) for k, v in mapping(cache.get("titles")).items() if k.isdecimal()}
    rows = [c for c in (claims or {}).values() if isinstance(c, dict)]
    owner, agents, broken = sort_reports(index or {})
    for name, count in (("active.json", len(claims or {}) - len(rows)), ("reports.json", broken)):
        if count:
            problem("malformed", name, count)
    sessions = claude_sessions() if rows else {}
    return dict(
        name=root.name, drawn=coord.now().isoformat(), known=dict(claims=claims is not None, reports=index is not None), problems=problems,
        tasks=[task(c, sessions, titles, base) for c in sorted(rows, key=lambda c: str(c.get("reserved_at")))], decisions=owner, reports=agents,
        issues=dict(off=not repo, items=items, at=plain(cache.get("at")), failed=bool(cache.get("failed"))),
        command=f'python "{F / "scripts/crewkit.py"}" dashboard "{root}" --watch --open')


def explain(problem):
    return TEXT["p_" + problem["code"]].format(**problem)


def document(title, body, script=""):
    """A complete page. The policy allows this exact style and script and nothing else, so no registry text can run or load."""
    style_hash, script_hash = (base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() for s in (STYLE, script))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'sha256-{style_hash}'; script-src 'sha256-{script_hash}'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<style>{STYLE}</style>
</head>
<body>
{body}
{f"<script>{script}</script>" if script else ""}
</body>
</html>
"""


def page(directory, cache=None):
    """(HTML, problems) for a registry folder."""
    data = board(directory, cache)

    def block(name, value):         # ASCII JSON without "<" cannot leave its element, whatever the text is
        return f'<script type="application/json" id="{name}">{json.dumps(value).replace("<", chr(92) + "u003c")}</script>'
    body = f'<div id="app"><noscript>This page needs JavaScript.</noscript></div>\n{block("data", data)}\n{block("text", TEXT)}'
    return document(data["name"], body, SCRIPT), data["problems"]


def write(path, content):
    """Replace a file in one step, so a browser never loads half of it."""
    tmp = None
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix="dashboard-", suffix=".tmp", delete=False) as f:
            tmp = Path(f.name)
            f.write(content.encode("utf-8", "replace"))
        briefly(lambda: os.replace(tmp, path))
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def fetch_issues(root, cache):
    """The new issue cache. When GitHub does not answer the old list stays and is marked. Titles of closed issues are kept."""
    repo = repository(root)
    if not repo:
        return {}
    command = [*coord.GH, "issue", "list", "-R", repo, "--state", "open", "--limit", "1000", "--json", "number,title,labels"]
    try:
        found = json.loads(subprocess.run(command, cwd=root, timeout=20, check=True, capture_output=True, text=True, encoding="utf-8", env=coord.gh_env()).stdout)
        items = [dict(number=i["number"], title=i["title"], labels=[x["name"] for x in i["labels"]]) for i in found]
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return dict(cache, failed=True)
    return dict(at=coord.now().isoformat(), items=items, titles={**mapping(cache.get("titles")), **{str(i["number"]): i["title"] for i in items}})


def stamp(directory):
    return [(s.st_mtime_ns, s.st_size, s.st_ino) for s in
            (p.stat() for p in (directory / "active.json", directory / "reports.json") if p.exists())]


def write_index(boards):
    """index.html in the projects folder: a link to every board there."""
    names = sorted(p.parent.name for p in boards.glob("*/" + PAGE))
    links = "".join(f'<li><a href="{quote(n)}/{PAGE}">{html.escape(n)}</a></li>' for n in names)
    write(boards / "index.html", document("CrewKit projects", f'<div id="app"><h1>CrewKit projects</h1><ul>{links}</ul></div>'))


def watch(directory, target):
    """Redraw on every registry change, and every HEARTBEAT seconds so an open page can tell that the watcher is alive.
    It asks GitHub every ISSUES_EVERY seconds and ends when --stop leaves its file."""
    found, seen, drawn, asked, cache, stop = None, None, None, None, json_file(target.parent / ISSUES), target.parent / "watch.stop"
    while True:
        try:
            if stop.exists():
                break
            found = stamp(directory)        # taken before drawing: a change during the draw is seen on the next round
            if drawn is None or found != seen or time.monotonic() - drawn >= HEARTBEAT:
                content, problems = page(directory, cache)
                write(target, content)
                write_index(target.parent.parent)
                seen, drawn = None if any(p["code"] == "busy" for p in problems) else found, time.monotonic()
            if asked is None or time.monotonic() - asked >= ISSUES_EVERY:
                asked = time.monotonic()
                cache = fetch_issues(directory.parents[1], cache)
                seen = None                 # show the answer on the next round
                write(target.parent / ISSUES, json.dumps(cache))
        except OSError as error:            # a file being replaced, or a full disk: keep watching
            print(f"warning: not redrawn, trying again: {error}", file=sys.stderr, flush=True)
        except Exception:                   # nobody sees a hidden watcher end, so one bad input must not end it
            seen, drawn = found, time.monotonic()       # try again on the next change or heartbeat
            traceback.print_exc()
        time.sleep(1)       # the stop file stays: the next start removes it once it holds the lock


def only_watcher(folder):
    """An open file that holds the project's watcher lock, or None while another process holds it. The system frees it on exit."""
    folder.mkdir(parents=True, exist_ok=True)
    f = (folder / "watch.lock").open("a+b")
    try:
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def start_watching(folder):
    """only_watcher, but a watcher that was just told to stop gets the time to finish a question to GitHub."""
    for _ in range(60):
        lock = only_watcher(folder)
        if lock or not (folder / "watch.stop").exists():
            break
        time.sleep(0.5)
    return lock


def boards_folder(root):
    """The CrewKit projects folder of this machine, or projects/ in this checkout when none is configured."""
    configured = coord.gitc(root, "config", "--local", "--get", "crewkit.workspace")[1]
    return coord.workspace_category(root, "temp").parents[1] if configured else F / "projects"


def shortcut(root, folder):
    """A file that starts the dashboard without a console window and opens the page. On Windows a double click runs it."""
    if not folder.is_dir():
        raise ValueError(f"{folder} is not a folder")
    path = folder / f"{root.name} dashboard.pyw"
    if path.exists() and not path.read_text(encoding="utf-8", errors="replace").startswith(MADE):
        raise ValueError(f"{path} exists and was not made by this command")
    write(path, MADE + f'''import os
from pathlib import Path
import subprocess
import sys
import tempfile

command = [{str(F / "scripts/crewkit.py")!r}, "dashboard", {str(root)!r}, "--watch", "--open"]
python = Path(sys.executable)
if os.name == "nt":
    python = python.with_name("python.exe")         # with a hidden console, so git and gh open no windows either
with tempfile.TemporaryFile() as errors:
    if not python.is_file():
        python = Path(sys.executable)
    watcher = subprocess.Popen([str(python), "-X", "utf8", *command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors,
                               cwd=Path.home(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        failed = watcher.wait(10)
    except subprocess.TimeoutExpired:               # it runs
        failed = 0
    if failed:
        errors.seek(0)
        message = "The dashboard did not start.\\n\\n" + errors.read().decode("utf-8", "replace")[-1500:]
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "CrewKit dashboard", 0x10)
        sys.exit(message)
''')
    return path


def main(project, watching=False, opening=False, stopping=False, shortcut_folder=None):
    for stream in (sys.stdout, sys.stderr):
        getattr(stream, "reconfigure", lambda **_: None)(encoding="utf-8", errors="replace")
    try:
        with contextlib.chdir(project):     # only while asking Git, so a watcher never keeps a worktree folder in use
            root = coord.shared_root()
        directory = root / ".ai/claims"
        if directory.resolve() != directory:
            raise ValueError("Unsafe registry path")
        if shortcut_folder:
            print(shortcut(root, Path(shortcut_folder).resolve()))
            return 0
        boards = boards_folder(root)
        target = boards / coord.project_id(root) / PAGE
        lock = start_watching(target.parent) if watching else only_watcher(target.parent) if stopping else None
        if stopping:
            if not lock:
                (target.parent / "watch.stop").touch()
            print("No dashboard is running." if lock else "The dashboard stops within half a minute.")
            return 0
        problems = []
        if watching and not lock:
            print("The dashboard is already running for this project.", flush=True)
        else:
            if lock:
                (target.parent / "watch.stop").unlink(missing_ok=True)
            cache = json_file(target.parent / ISSUES)
            if not watching:                # a watcher asks right after the first page, so the page opens at once
                cache = fetch_issues(root, cache)
            try:
                write(target.parent / ISSUES, json.dumps(cache))
                content, problems = page(directory, cache)
                write(target, content)
                write_index(boards)
            except Exception as error:
                if not watching:
                    raise
                print(f"warning: not drawn, trying again: {type(error).__name__}: {error}", file=sys.stderr, flush=True)
        print(target, flush=True)
        for problem in problems:
            print(explain(problem), file=sys.stderr, flush=True)
        if opening:
            import webbrowser
            for _ in range(20):             # another process may be drawing the first page right now
                if lock or target.exists():
                    break
                time.sleep(0.5)
            webbrowser.open(target.as_uri())
        if lock:
            print("Watching the registry. Press Ctrl+C to stop.", flush=True)
            watch(directory, target)
            return 0
        return 1 if problems else 0
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError, RecursionError, subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1
