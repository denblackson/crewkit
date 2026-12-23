"""Read-only page of a project's claims and reports. Usage: python scripts/crewkit.py dashboard ROOT [--open] [--watch]

It writes projects/<project>/dashboard.html in this CrewKit checkout (ignored by Git) and nothing in the project. <project> is
the name coord.py gives the project's workspaces, so every worktree of a project shares one page. The page has no network
access and holds registry fields only, never the text of a report."""
import base64
import contextlib
import datetime
import hashlib
import html
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from urllib.parse import quote

F = Path(__file__).resolve().parents[1]
sys.path.append(str(F / "core/templates"))      # last: that folder also has a tools.py and a graph.py
import coord  # noqa: E402  (coord.py also stops Windows from finding git in the current directory)

BOARDS = F / "projects"
HEARTBEAT = 20      # seconds between redraws by --watch without a change. The page calls itself old after 60 (see SCRIPT)
PAGE = "dashboard.html"
BUSY = "cannot be read right now"      # a passing failure, not damage: the reader must not restore anything
STATUSES = {"BLOCKED": "Blocked", "IN_PROGRESS": "In progress", "CLAIMED": "Claimed", "COMPLETED": "Completed"}

STYLE = """
:root{color-scheme:light dark;--bg:#fff;--ink:#191919;--soft:#666;--line:#dedede;--link:#1b64be;--wash:#f5f5f5;
--bad:#dc3c3d;--good:#0aac23;--warn:#f18a59;--busy:#257de0}
@media (prefers-color-scheme:dark){:root{--bg:#191919;--ink:#efefef;--soft:#a6a6a6;--line:#383838;--link:#6aabf1;--wash:#242424;--busy:#338ced}}
*{box-sizing:border-box}
body{margin:0 auto;max-width:76rem;padding:1.5rem 1.25rem 3rem;background:var(--bg);color:var(--ink);
font:1rem/1.5 system-ui,"Segoe UI",sans-serif;overflow-wrap:anywhere}
h1,h2,h3,p,ul,dl,dd{margin:0;padding:0}
h1{font-size:1.5rem;line-height:1.25}
h2{font-size:1.125rem;padding-bottom:.5rem;border-bottom:1px solid var(--ink)}
h3,summary{font-size:.875rem;font-weight:600;padding:1rem 0 .25rem}
summary{cursor:pointer}
a{color:var(--link)}
:focus-visible{outline:2px solid var(--link);outline-offset:2px}
bdi{unicode-bidi:isolate}
code{font:.8125rem/1.5 ui-monospace,Consolas,monospace}
.soft,.meta,footer{color:var(--soft);font-size:.875rem}
.times{display:flex;flex-wrap:wrap;gap:0 1.5rem;margin-top:.25rem}
.alert{margin-top:1rem;padding:.75rem 1rem;background:var(--wash);border:1px solid var(--bad);border-radius:4px}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);gap:.5rem;margin:1.25rem 0 2rem}
.tiles a{padding:.75rem 1rem;background:var(--wash);border-radius:4px;color:var(--ink);text-decoration:none}
.tiles a:hover{text-decoration:underline}
.tiles b{display:block;font-size:2rem;line-height:1.2;font-weight:600}
main{display:grid;gap:2rem 3rem}
li{list-style:none;padding:.75rem 0;border-bottom:1px solid var(--line)}
li:last-child{border-bottom:0}
.title{font-weight:600}
.none{padding:.75rem 0}
dl{display:grid;grid-template-columns:4.5rem 1fr;gap:.125rem .75rem;margin-top:.25rem;font-size:.875rem}
dt{color:var(--soft)}
dd code{display:block}
.mark{display:inline-block;width:.625rem;height:.625rem;margin-right:.5rem;border:2px solid var(--soft);border-radius:50%}
.BLOCKED{border-color:var(--bad);background:var(--bad);border-radius:0}
.IN_PROGRESS{border-color:var(--busy);background:var(--busy)}
.COMPLETED{border-color:var(--good);background:var(--good)}
.WAITING{border-color:var(--warn);background:var(--warn)}
footer{margin-top:2.5rem;padding-top:.75rem;border-top:1px solid var(--line)}
@media (min-width:60rem){main{grid-template-columns:3fr 2fr;grid-template-rows:auto 1fr}#claims{grid-column:2;grid-row:1/3}}
@media (max-width:36rem){body{padding:1rem 1rem 2rem}.tiles{grid-template-columns:1fr 1fr}}
"""

# Ages are worked out in the browser, so they stay right when the registry, and so the page, has not changed for hours.
# A reload waits while the reader is selecting text or using the keyboard, but for two minutes at most.
SCRIPT = """
const times=[...document.querySelectorAll('time')].map(t=>[t,t.textContent]);
const old=document.getElementById('old');
const show=(t,text)=>{if(t.textContent!==text)t.textContent=text};
const age=()=>{
  for(const [t,full] of times){
    const s=Math.max(0,(Date.now()-new Date(t.dateTime))/1000);
    const ago=s<60?'just now':s<3600?Math.floor(s/60)+' min ago':s<172800?Math.floor(s/3600)+' h ago':Math.floor(s/86400)+' days ago';
    if(t.className)show(t,full+' ('+ago+')');else{show(t,ago);t.title=full}
  }
  if(old)old.hidden=Date.now()-new Date(old.querySelector('time').dateTime)<60000;
};
age();
setInterval(age,5000);
const more=document.querySelector('details');
try{if(more){more.open=sessionStorage.more==='1';more.addEventListener('toggle',()=>{sessionStorage.more=more.open?'1':'0'})}}catch{}
let held=0;
const busy=()=>(String(getSelection())||document.activeElement!==document.body)&&++held<8;
setInterval(()=>{if(!document.hidden&&!busy())location.reload()},15000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)location.reload()});
"""


def esc(value):
    return html.escape(str(value), quote=True)


def text(value):
    """A registry value as page text. It is untrusted: escaped, and isolated so right-to-left marks cannot reorder the page."""
    return f"<bdi>{esc(value)}</bdi>" if value not in (None, "") else '<span class="soft">not recorded</span>'


def when(value, full=False):
    """A timestamp in local time. The page script turns it into an age, or adds the age when full."""
    try:
        moment = datetime.datetime.fromisoformat(value).astimezone()
    except (ValueError, TypeError, OverflowError, OSError):
        return text(value)
    return f'<time datetime="{esc(moment.isoformat())}"{" class=full" if full else ""}>{moment:%Y-%m-%d %H:%M}</time>'


def briefly(action):
    """coord.retrying with a shorter limit: a watcher tries again a second later anyway."""
    for _ in range(4):
        try:
            return action()
        except (PermissionError, FileNotFoundError):
            time.sleep(0.02)
    return action()


def read(path):
    """(records or None, problem, modification time) of one registry file."""
    changed = None
    try:
        try:
            found = briefly(path.stat)
        except FileNotFoundError:       # still absent after the retries, so not a file being replaced
            return None, "missing", None
        changed = datetime.datetime.fromtimestamp(found.st_mtime, datetime.timezone.utc).isoformat()
        data = json.loads(briefly(path.read_bytes).decode("utf-8"))     # as strict as coord.py: no other encoding, no BOM
        if isinstance(data, dict):
            return data, None, changed
        return None, "it is not a JSON object", changed
    except OSError as error:
        return None, f"{BUSY} ({type(error).__name__}: {error})", changed
    except (ValueError, RecursionError) as error:
        return None, f"{type(error).__name__}: {error}", changed


def github(root):
    """Link to an issue or pull request of the repository named in project.json, or plain text without one."""
    try:
        base = "https://github.com/" + coord.valid_repo(coord.profile(root).get("repository"))
    except (OSError, ValueError, AttributeError, RecursionError):
        base = None

    def link(kind, number):
        if base and type(number) is int and number > 0:
            return f'<a href="{esc(base)}/{kind}/{number}" rel="noreferrer">#{number}</a>'
        return text(f"#{number}")
    return link


def claim_item(claim, link):
    scopes = claim.get("scopes")
    scopes = scopes if isinstance(scopes, list) else [scopes]
    pr = link("pull", claim["pr"]) if claim.get("pr") else '<span class="soft">none yet</span>'
    return (f'<li><p class="title">{link("issues", claim.get("issue"))} {text(claim.get("agent"))}</p><dl>'
            f'<dt>Branch</dt><dd><code>{text(claim.get("branch"))}</code></dd>'
            f'<dt>Scope</dt><dd>{"".join(f"<code>{text(s)}</code>" for s in scopes)}</dd>'
            f'<dt>Reserved</dt><dd>{when(claim.get("reserved_at"))}</dd><dt>PR</dt><dd>{pr}</dd></dl></li>')


def report_item(report, link, waiting):
    issue = link("issues", report["issue"]) + " " if report.get("issue") else ""
    route = (report.get("processed") or {}).get("route") if waiting == "you" else ""
    note = f'<p>{text(route)}</p>' if route else ""
    tail = "" if waiting == "you" else f" Waiting for {text(waiting)}."
    return (f'<li><p class="title">{issue}{text(report.get("title"))}</p>{note}'
            f'<p class="meta">{text(report.get("kind"))} from {text(report.get("agent"))}, {when(report.get("created_at"))}.{tail}</p>'
            f'<code>{text(report.get("id"))}</code></li>')


def sort_reports(index):
    """Open reports by what they wait for, with the meaning coord.py gives each state, and the number of unusable records."""
    groups, broken = dict(owner=[], unread=[], read=[], processed=[]), 0
    for report in index.values():
        try:
            if report.get("superseded_by"):
                continue
            state = coord.report_state(report)
            name = "owner" if coord.user_open(report) else "unread" if state in ("created", "notified") else state
            if name != "acknowledged":
                groups[name].append(report)
        except (AttributeError, KeyError, TypeError):
            broken += 1
    for rows in groups.values():
        rows.sort(key=lambda r: str(r.get("created_at")))       # longest waiting first
    return groups, broken


def document(title, body):
    """A complete page. The policy allows this exact style and script and nothing else, so no registry text can run or load."""
    style, script = (base64.b64encode(hashlib.sha256(s.encode()).digest()).decode() for s in (STYLE, SCRIPT))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'sha256-{style}'; script-src 'sha256-{script}'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title>
<style>{STYLE}</style>
</head>
<body>
{body}
<script>{SCRIPT}</script>
</body>
</html>
"""


def page(directory):
    """(HTML, problems) for a registry folder. It never raises for bad registry content: the page says what is wrong."""
    root = directory.parents[1]
    link = github(root)
    claims, claims_problem, claims_changed = read(directory / "active.json")
    index, index_problem, index_changed = read(directory / "reports.json")
    problems = []
    if index_problem == "missing" and any((directory / "reports").glob("*.md")):
        problems.append(f"There are report files but no {directory / 'reports.json'}, so reports and decisions cannot be shown. Restore the file.")
        index_problem = None
    elif index_problem == "missing":            # normal until the first report
        index, index_problem = {}, None
    if claims_problem == "missing":
        problems.append(f"There is no claims registry at {directory / 'active.json'}. That is normal before the first reservation. "
                        "Otherwise restore the file.")
    elif claims_problem and claims_problem.startswith(BUSY):
        problems.append(f"active.json {claims_problem}. Claims are not shown until it can be read again.")
    elif claims_problem:
        problems.append(f"active.json is damaged, so claims cannot be shown ({claims_problem}). Restore it, do not edit it by hand.")
    if index_problem and index_problem.startswith(BUSY):
        problems.append(f"reports.json {index_problem}. Reports and decisions are not shown until it can be read again.")
    elif index_problem:
        problems.append(f"reports.json is damaged, so reports and decisions cannot be shown ({index_problem}). Restore it, do not edit it by hand.")

    rows = [c for c in (claims or {}).values() if isinstance(c, dict)]
    groups, broken = sort_reports(index or {})
    for name, count in (("active.json", len(claims or {}) - len(rows)), ("reports.json", broken)):
        if count:
            problems.append(f"{count} record(s) in {name} are malformed and not shown.")

    by_status = {}
    for claim in sorted(rows, key=lambda c: str(c.get("reserved_at"))):
        by_status.setdefault(str(claim.get("status")), []).append(claim)

    def listing(items, unknown, empty):
        return f"<ul>{''.join(items)}</ul>" if items else f'<p class="none soft">{"Not available, see the error above." if unknown else empty}</p>'

    claim_html = "".join(
        f'<h3><span class="mark {s if s in STATUSES else ""}"></span>{STATUSES.get(s) or text(s)} ({len(by_status[s])})</h3>'
        f'<ul>{"".join(claim_item(c, link) for c in by_status[s])}</ul>'
        for s in [*(s for s in STATUSES if s in by_status), *sorted(set(by_status) - set(STATUSES))]
    ) or listing([], claims is None, "No claims. Nobody has reserved an issue.")

    report_html = ""
    for name, heading, field in (("unread", "Not read yet", "to"), ("read", "Read, not processed", "to")):
        if groups[name]:
            items = "".join(report_item(r, link, r.get(field)) for r in groups[name])
            report_html += f"<h3>{heading} ({len(groups[name])})</h3><ul>{items}</ul>"
    report_html = report_html or listing([], index is None, "No reports to read or process.")
    if groups["processed"]:
        items = "".join(report_item(r, link, r.get("agent")) for r in groups["processed"])
        report_html += f'<details><summary>Processed, not acknowledged by the author ({len(groups["processed"])})</summary><ul>{items}</ul></details>'

    def tile(target, count, label, known, mark):
        shown = f'<span class="mark {mark}"></span>' if known and count and mark else ""
        return f'<a href="#{target}"><b>{count if known else "?"}</b>{shown}{label}</a>'

    known_claims, known_reports = claims is not None, index is not None
    drawn = when(coord.now().isoformat(), True)
    command = f'python "{F / "scripts/crewkit.py"}" dashboard "{root}" --watch'
    return document(f"{root.name} coordination", f"""<header>
<h1>{text(root.name)} coordination</h1>
<p class="times soft"><span>Claims changed {when(claims_changed, True) if claims_changed else "never"}</span>
<span>Reports changed {when(index_changed, True) if index_changed else "never"}</span>
<span>Page drawn {drawn}</span></p>
<p class="alert" id="old">This page is old. It was drawn {drawn} and the registry may have changed since then, because nothing is watching it.
To keep the page current, run <code>{esc(command)}</code></p>
{"".join(f'<p class="alert" role="alert">{esc(p)}</p>' for p in problems)}
</header>
<nav class="tiles" aria-label="Summary">
{tile("decisions", len(groups["owner"]), "Your decisions", known_reports, "WAITING")}
{tile("reports", len(groups["unread"]) + len(groups["read"]), "Reports to handle", known_reports, "")}
{tile("claims", len(by_status.get("BLOCKED", [])), "Blocked claims", known_claims, "BLOCKED")}
{tile("claims", len(rows), "All claims", known_claims, "")}
</nav>
<main>
<section id="decisions"><h2>Decisions waiting for you</h2>
{listing([report_item(r, link, "you") for r in groups["owner"]], index is None, "No decisions are waiting for you.")}</section>
<section id="claims"><h2>Claims</h2>
{claim_html}</section>
<section id="reports"><h2>Reports waiting for someone</h2>
{report_html}</section>
</main>
<footer><p>Read only. The page reloads every 15 seconds. While the watch command runs, it follows the registry: <code>{esc(command)}</code></p>
<p>To read a report, run <code>python .ai/scripts/coord.py report show ID</code> in the project. Its text is in <code>.ai/claims/reports/ID.md</code></p></footer>"""), problems


def write(path, content):
    """Replace the page in one step, so a browser never loads half of it."""
    tmp = None
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix="dashboard-", suffix=".tmp", delete=False) as f:
            tmp = Path(f.name)
            f.write(content.encode("utf-8", "replace"))         # JSON can carry lone surrogates
        briefly(lambda: os.replace(tmp, path))
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def stamp(directory):
    return [(s.st_mtime_ns, s.st_size, s.st_ino) for s in
            (p.stat() for p in (directory / "active.json", directory / "reports.json") if p.exists())]


def write_index():
    """projects/index.html: a link to every board in this checkout."""
    names = sorted(p.parent.name for p in BOARDS.glob("*/" + PAGE))
    links = "".join(f'<li><a href="{quote(n)}/{PAGE}">{esc(n)}</a></li>' for n in names)
    write(BOARDS / "index.html", document("CrewKit projects", f"<h1>CrewKit projects</h1><ul>{links}</ul>"))


def watch(directory, target, index=False):
    """Redraw on every registry change, and every HEARTBEAT seconds so an open page can tell that the watcher is alive."""
    seen, drawn = None, 0
    while True:
        try:
            found = stamp(directory)        # taken before drawing: a change during the draw is seen on the next round
            if found != seen or time.monotonic() - drawn >= HEARTBEAT:
                content, problems = page(directory)
                write(target, content)
                if index:
                    write_index()
                seen, drawn = None if any(BUSY in p for p in problems) else found, time.monotonic()
        except OSError as error:            # a file being replaced, or a full disk: keep watching
            print(f"warning: not redrawn, trying again: {error}", file=sys.stderr, flush=True)
        time.sleep(1)


def main(project, watching=False, opening=False):
    for stream in (sys.stdout, sys.stderr):
        getattr(stream, "reconfigure", lambda **_: None)(encoding="utf-8", errors="replace")
    try:
        with contextlib.chdir(project):     # only while asking Git, so a watcher never keeps a worktree folder in use
            root = coord.shared_root()
        directory = root / ".ai/claims"
        if directory.resolve() != directory:
            raise ValueError("Unsafe registry path")
        target = BOARDS / coord.project_id(root) / PAGE
        content, problems = page(directory)
        try:
            write(target, content)
            write_index()
        except OSError as error:
            if not watching:
                raise
            problems.append(f"warning: not drawn, trying again: {error}")
        print(target, flush=True)
        for problem in problems:
            print(problem, file=sys.stderr, flush=True)
        if opening:
            import webbrowser
            webbrowser.open(target.as_uri())
        if watching:
            print("Watching the registry. Press Ctrl+C to stop.", flush=True)
            watch(directory, target, index=True)
        return 1 if problems else 0
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError, coord.subprocess.SubprocessError) as error:
        print(error, file=sys.stderr)
        return 1
