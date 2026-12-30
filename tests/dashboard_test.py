"""The local dashboard: rendering, escaping, damaged input, atomic write, location and watching."""
from html.parser import HTMLParser
import base64
import contextlib
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

F = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(F / "scripts"))
import dashboard  # noqa: E402

HOSTILE = '</p><script>alert(1)</script><img src=x onerror="alert(2)">\'"&'


def claim(issue, status="IN_PROGRESS", **fields):
    return dict(dict(issue=issue, agent="codex-one", status=status, reserved_at="2026-12-01T10:00:00+00:00", branch=f"codex/issue-{issue}",
                     worktree="C:/w", scopes=["src/orders"], pr=None), **fields)


def report(rid, **fields):
    return dict(dict(id=rid, agent="codex-one", to="first-mate", issue=7, kind="completion", title="Title of " + rid, sha256="0",
                     created_at="2026-12-02T10:00:00+00:00", branch="b", head="h", claim=None, notifications=[], decisions=[]), **fields)


def processed(needs_user):
    return dict(by="first-mate", at="2026-12-03T10:00:00+00:00", route="user: choose a plan", duplicate_of="", needs_user=needs_user)


class Tags(HTMLParser):
    """Tag names and attributes of the page, and the text of each script element by id."""
    def __init__(self, source):
        super().__init__()
        self.tags, self.scripts, self.inside = [], {}, None
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self.inside = dict(attrs).get("id", "code") if tag == "script" else None

    def handle_endtag(self, tag):
        self.inside = None

    def handle_data(self, data):
        if self.inside:
            self.scripts[self.inside] = self.scripts.get(self.inside, "") + data


def shown(source):
    return json.loads(Tags(source).scripts["data"])


class PageFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "home"
        self.root = Path(tmp.name).resolve() / "demo"
        self.claims = self.root / ".ai/claims"
        self.claims.mkdir(parents=True)
        (self.home / ".claude/sessions").mkdir(parents=True)
        self.target = Path(tmp.name).resolve() / "board" / dashboard.PAGE
        patch = mock.patch.object(Path, "home", lambda: self.home)
        patch.start()
        self.addCleanup(patch.stop)

    def put(self, claims=None, reports=None):
        for name, data in (("active.json", claims), ("reports.json", reports)):
            if data is not None:
                raw = data if isinstance(data, bytes) else json.dumps(data).encode()
                (self.claims / name).write_bytes(raw)

    def github(self):
        (self.root / ".ai/project.json").write_text(json.dumps(dict(repository="owner/repo")))

    def draw(self, cache=None):
        source, problems = dashboard.page(self.claims, cache)
        dashboard.write(self.target, source)
        return shown(self.target.read_text(encoding="utf-8")), [p["code"] for p in problems]


class PageTest(PageFixture):
    def test_a_task_shows_its_stage_question_and_links(self):
        self.github()
        asked = dict(text="Merge it?", at="2026-12-02T10:00:00+00:00")
        self.put({"1": claim(1, stage="review", stage_at="2026-12-02T09:00:00+00:00", ask=asked, pr=41)})
        data, problems = self.draw(dict(items=[], titles={"1": "Closed title"}))
        self.assertEqual(problems, [])
        one = data["tasks"][0]
        self.assertEqual((one["stage"], one["guessed"], one["ask"], one["title"]), (3, False, asked, "Closed title"))
        self.assertEqual((one["url"], one["prUrl"]), ("https://github.com/owner/repo/issues/1", "https://github.com/owner/repo/pull/41"))
        self.assertEqual((one["branch"], one["scopes"]), ("codex/issue-1", ["src/orders"]))

    def test_a_claim_without_a_stage_gets_a_marked_guess(self):
        states = ("CLAIMED", "IN_PROGRESS", "BLOCKED", "COMPLETED", "PAUSED")
        self.put({str(i): claim(i, s, reserved_at=f"2026-12-0{i}") for i, s in enumerate(states, 1)} | {"9": claim(9, stage="lunch", reserved_at="2026-12-09")})
        tasks = self.draw()[0]["tasks"]
        self.assertEqual([t["stage"] for t in tasks], [0, 1, 1, 4, 1, 1])
        self.assertTrue(all(t["guessed"] for t in tasks))
        self.assertEqual([t["issue"] for t in tasks if t["blocked"]], [3])
        self.assertEqual([t["issue"] for t in tasks if t["completed"]], [4])

    def test_the_chat_of_a_task_has_a_name_a_link_and_a_state(self):
        ident, window = "0f" * 4 + "-0000-4000-8000-" + "a" * 12, "local_" + "0f" * 4 + "-0000-4000-8000-" + "b" * 12
        self.put({"1": claim(1, chat=dict(app="claude", id=ident, window=window))})
        chat = lambda: self.draw()[0]["tasks"][0]["chat"]  # noqa: E731
        self.assertEqual(chat(), dict(name=None, url="claude://claude.ai/epitaxy/" + window, state="closed", since=None))
        transcript = self.home / ".claude/projects/p" / (ident + ".jsonl")
        transcript.parent.mkdir(parents=True)
        transcript.write_text('{"customTitle": "Old"}\n{"customTitle": "Saved name"}\n{"text": "SECRET-TALK"}\n{"customTitle": \n', encoding="utf-8")
        self.assertEqual(chat()["name"], "Saved name")
        self.assertNotIn("SECRET-TALK", self.target.read_text(encoding="utf-8"))
        session = self.home / ".claude/sessions/1.json"
        for status, state in (("busy", "busy"), ("idle", "idle")):
            session.write_text(json.dumps(dict(sessionId="other", hostSessionId=window, name="Live name", status=status, statusUpdatedAt=1798140006060)))
            self.assertEqual((chat()["name"], chat()["state"], chat()["since"][:4]), ("Live name", state, "2026"))
        for damage in ("[]", "{", json.dumps(dict(hostSessionId=window, statusUpdatedAt="x")), json.dumps(dict(hostSessionId=window, status="busy"))):
            session.write_text(damage)
            self.assertEqual(chat()["name"], "Saved name")
        (self.home / ".codex").mkdir()
        (self.home / ".codex/session_index.jsonl").write_text(json.dumps(dict(id=[1])) + "\n" + json.dumps(dict(id=ident, thread_name="Codex talk")), encoding="utf-8")
        self.put({"1": claim(1, chat=dict(app="codex", id=ident))})
        self.assertEqual(chat(), dict(name="Codex talk", url=None, state=None, since=None))
        self.put({"1": claim(1, chat=dict(app="antigravity", id=ident))})
        self.assertEqual(chat(), dict(name="Antigravity", url=None, state=None, since=None))
        for bad in ("x", dict(id="../../x"), dict(app="claude", id=ident, window="local_x/../y")):
            self.put({"1": claim(1, chat=bad)})
            self.assertFalse((chat() or {}).get("url"))

    def test_issues_come_from_the_cache_only_for_a_named_repository(self):
        cache = dict(at="2026-12-02T10:00:00+00:00", items=[dict(number=5, title="Five", labels=["bug"]), dict(number="x"), 7, dict(number=6, title="Six", labels=None)], titles={"5": "Five", "x": "y"})
        self.put({"5": claim(5)})
        self.assertEqual(self.draw(cache)[0]["issues"], dict(off=True, items=None, at=cache["at"], failed=False))
        self.github()
        data = self.draw(cache)[0]
        self.assertEqual(data["issues"]["items"], [dict(number=5, title="Five", labels=["bug"], url="https://github.com/owner/repo/issues/5"),
                                                    dict(number=6, title="Six", labels=[], url="https://github.com/owner/repo/issues/6")])
        self.assertEqual(data["tasks"][0]["title"], "Five")
        self.assertIsNone(self.draw({})[0]["issues"]["items"], "not loaded is not an empty list")

    def test_reports_are_sorted_by_whom_they_wait_for(self):
        answered = [dict(at="2026-12-04T10:00:00+00:00", by="first-mate", text="yes", user_authorized=True)]
        note = [dict(at="2026-12-03T10:00:00+00:00", by="first-mate", text="Plan A or B", user_authorized=False)]
        seen = dict(by="first-mate", at="2026-12-03T09:00:00+00:00")
        self.put({}, {r["id"]: r for r in (
            report("R-new"), report("R-read", read=seen),
            report("R-owner", read=seen, processed=processed(True), decisions=note),
            report("R-answered", read=seen, processed=processed(True), decisions=answered),
            report("R-done", processed=processed(False), ack=seen),
            report("R-old", superseded_by="R-new"))})
        data, _ = self.draw()
        self.assertEqual([(r["id"], r["text"]) for r in data["decisions"]], [("R-owner", "user: choose a plan Plan A or B")])
        self.assertEqual([r["id"] for r in data["reports"]], ["R-new", "R-read"])

    def test_report_text_stays_out(self):
        (self.claims / "reports").mkdir()
        (self.claims / "reports/R-1.md").write_text("BODY-TEXT")
        self.put({}, {"R-1": report("R-1")})
        self.draw()
        self.assertNotIn("BODY-TEXT", self.target.read_text(encoding="utf-8"))

    def test_registry_values_cannot_leave_the_data_block(self):
        self.github()
        fields = dict(agent=HOSTILE, to=HOSTILE, issue=HOSTILE, title=HOSTILE, created_at=HOSTILE)
        bad = {k: HOSTILE for k in ("issue", "agent", "status", "reserved_at", "branch", "pr", "stage", "chat")}
        self.put({HOSTILE: dict(bad, scopes=[HOSTILE], ask=dict(text=HOSTILE, at=HOSTILE)), "2": dict(bad, scopes=HOSTILE, ask=HOSTILE)},
                 {"a": report(HOSTILE, **fields), "b": report(HOSTILE, **fields, processed=dict(processed(True), route=HOSTILE))})
        data, _ = self.draw(dict(items=[dict(number=1, title=HOSTILE, labels=[HOSTILE])], titles={"1": HOSTILE}))
        source = self.target.read_text(encoding="utf-8")
        tags = Tags(source).tags
        self.assertEqual([t for t, _ in tags].count("script"), 3)
        self.assertNotIn("img", [t for t, _ in tags])
        self.assertFalse([a for _, a in tags if any(k.startswith("on") or k == "style" for k in a)])
        self.assertEqual(data["tasks"][0]["ask"]["text"], HOSTILE, "the text itself is kept")
        links = [t[k] for t in data["tasks"] for k in ("url", "prUrl")] + [i["url"] for i in data["issues"]["items"]]
        self.assertEqual(links, [None] * 4 + ["https://github.com/owner/repo/issues/1"])

    def test_the_script_adds_text_only(self):
        for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "fetch(", "Function("):
            self.assertNotIn(unsafe, dashboard.SCRIPT)

    def test_every_text_the_script_uses_exists(self):
        for key in re.findall(r"say\('(\w+)'[,)]", dashboard.SCRIPT):
            self.assertIn(key, dashboard.TEXT)
        for code in ("noClaims", "noReports", "busy", "damaged", "malformed"):
            self.assertIn("p_" + code, dashboard.TEXT)

    def test_odd_text_can_be_written(self):
        self.put(b'{"1": {"issue": 1, "status": "BLOCKED", "agent": "\\ud800 \\u202e \\u0416"}}')
        data, problems = self.draw()
        self.assertIn("\u0416", data["tasks"][0]["agent"])
        self.assertEqual(problems, [])

    def test_page_loads_nothing_and_its_policy_matches_its_content(self):
        self.put({"1": claim(1)}, {"R": report("R")})
        source, _ = dashboard.page(self.claims)
        page = Tags(source)
        policy = next(a["content"] for t, a in page.tags if a.get("http-equiv") == "Content-Security-Policy")
        self.assertIn("default-src 'none'", policy)
        for name in ("style", "script"):
            body = re.search(f"<{name}>(.*?)</{name}>", source, re.S).group(1)
            self.assertIn(base64.b64encode(hashlib.sha256(body.encode()).digest()).decode(), policy)
            self.assertNotIn("url(", body)
            self.assertNotIn("import", body.replace("!important", ""))
        self.assertFalse([t for t, a in page.tags if "src" in a or t in ("link", "iframe", "object", "form")])

    def test_empty_and_missing_registry(self):
        data, problems = self.draw()
        self.assertEqual((problems, data["known"]["claims"]), (["noClaims"], False), "a missing reports.json is normal before the first report")
        self.put({}, {})
        data, problems = self.draw()
        self.assertEqual((problems, data["known"], data["tasks"]), ([], dict(claims=True, reports=True), []))

    def test_damaged_registry_is_an_error_and_never_an_empty_list(self):
        for raw in (b'{"1": ', b"[]", b"\xff\xfe", b"\xef\xbb\xbf{}", b"", b"[" * 200000):
            with self.subTest(raw=raw[:8]):
                self.put(raw, {"R-1": report("R-1")})
                data, problems = self.draw()
                self.assertEqual((problems, data["known"]["claims"]), (["damaged"], False))
                self.assertEqual(len(data["reports"]), 1, "the other file is still shown")
                self.put({"1": claim(1)}, raw)
                data, problems = self.draw()
                self.assertEqual((problems, data["known"]["reports"], len(data["tasks"])), (["damaged"], False, 1))

    def test_a_file_that_cannot_be_read_now_is_not_called_damaged(self):
        self.put({"1": claim(1)}, {"R": report("R")})
        busy, replaced = PermissionError("in use"), FileNotFoundError("being replaced")
        for error, methods in ((busy, ("read_bytes", "stat")), (replaced, ("read_bytes",))):
            for method in methods:
                real, calls = getattr(Path, method), []

                def refuse(path, *args, **options):
                    if path.name == "active.json":
                        calls.append(1)
                        if len(calls) <= refuse.times:
                            raise error
                    return real(path, *args, **options)
                with self.subTest(error=error, method=method), mock.patch.object(Path, method, refuse), mock.patch.object(dashboard.time, "sleep"):
                    refuse.times = 2
                    self.assertEqual(dashboard.page(self.claims)[1], [], "a short failure is retried")
                    calls.clear()
                    refuse.times = 99
                    source, problems = dashboard.page(self.claims)
                    self.assertEqual([p["code"] for p in problems], ["busy"])
                    self.assertIn("active.json cannot be read right now", dashboard.explain(problems[0]))
                    self.assertFalse(shown(source)["known"]["claims"])

    def test_a_file_missing_for_a_moment_is_not_called_missing(self):
        self.put({"1": claim(1)}, {"R": report("R")})
        real, calls = Path.stat, []

        def refuse(path, *args, **options):
            if path.name in ("active.json", "reports.json"):
                calls.append(path.name)
                if calls.count(path.name) <= 2:
                    raise FileNotFoundError("being replaced")
            return real(path, *args, **options)
        with mock.patch.object(Path, "stat", refuse), mock.patch.object(dashboard.time, "sleep"):
            source, problems = dashboard.page(self.claims)
        self.assertEqual((problems, len(shown(source)["tasks"])), ([], 1))

    def test_a_lost_report_index_is_not_an_empty_one(self):
        (self.claims / "reports").mkdir()
        (self.claims / "reports/R-1.md").write_text("x")
        self.put({})
        data, problems = self.draw()
        self.assertEqual((problems, data["known"]["reports"]), (["noReports"], False))

    def test_a_deeply_nested_profile_only_costs_the_links(self):
        (self.root / ".ai/project.json").write_text("[" * 200000)
        self.put({"1": claim(1)})
        data, problems = self.draw()
        self.assertEqual((problems, data["tasks"][0]["url"]), ([], None))

    def test_malformed_records_are_counted_and_the_rest_is_shown(self):
        self.put({"1": claim(1), "2": "x", "3": {}}, {"a": report("R-ok"), "b": None, "c": report("R-bad", processed="x"), "d": {}})
        source, problems = dashboard.page(self.claims)
        self.assertEqual([dashboard.explain(p).split(" are ")[0] for p in problems], ["1 record(s) in active.json", "2 record(s) in reports.json"])
        self.assertEqual(len(shown(source)["tasks"]), 2)
        self.assertIn("R-ok", [r["id"] for r in shown(source)["reports"]])

    def test_failed_write_keeps_the_old_page_and_leaves_no_file(self):
        self.put({})
        self.draw()
        before = self.target.read_bytes()
        self.put({"1": claim(1)})
        with mock.patch.object(dashboard.os, "replace", side_effect=PermissionError("open elsewhere")):
            with self.assertRaises(PermissionError):
                self.draw()
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual([p.name for p in self.target.parent.iterdir()], [dashboard.PAGE])

    def test_a_watched_page_is_never_called_old(self):
        self.assertIn("<60000", dashboard.SCRIPT)
        self.assertLess(dashboard.HEARTBEAT + 15 + 5, 60)
        self.assertLess(20 + 1 + 15 + 5, 60, "a slow answer from GitHub (20 s limit) holds the next page up")


class IssuesTest(unittest.TestCase):
    def ask(self, cache, **run):
        with mock.patch.object(dashboard, "repository", lambda _: "owner/repo"), mock.patch.object(dashboard.subprocess, "run", **run) as called:
            return dashboard.fetch_issues(Path("."), cache), called

    def test_an_answer_replaces_the_list_and_keeps_old_titles(self):
        answer = json.dumps([dict(number=2, title="Two", labels=[dict(name="bug", color="x")])])
        cache, called = self.ask(dict(titles={"1": "One"}, failed=True), return_value=mock.Mock(stdout=answer))
        self.assertEqual((cache["items"], cache["titles"]), ([dict(number=2, title="Two", labels=["bug"])], {"1": "One", "2": "Two"}))
        self.assertNotIn("failed", cache)
        self.assertEqual(called.call_args.args[0][:5], ["gh", "issue", "list", "-R", "owner/repo"])

    def test_no_answer_keeps_the_old_list_and_says_so(self):
        old = dict(at="then", items=[dict(number=1)], titles={})
        for run in (dict(side_effect=FileNotFoundError("gh")), dict(side_effect=subprocess.TimeoutExpired("gh", 20)),
                    dict(side_effect=subprocess.CalledProcessError(4, "gh")), dict(return_value=mock.Mock(stdout="{")), dict(return_value=mock.Mock(stdout='[{"number": 1}]'))):
            self.assertEqual(self.ask(old, **run)[0], dict(old, failed=True))

    def test_a_project_without_a_repository_asks_nothing(self):
        with mock.patch.object(dashboard, "repository", lambda _: None), mock.patch.object(dashboard.subprocess, "run") as run:
            self.assertEqual(dashboard.fetch_issues(Path("."), dict(items=[])), {})
        run.assert_not_called()


class WatchTest(unittest.TestCase):
    """The loop with a false clock: each round is one second."""
    def run_watch(self, rounds, step, **patches):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.claims, self.target, clock = Path(tmp.name) / "app/.ai/claims", Path(tmp.name) / "boards/one" / dashboard.PAGE, [100.0]
        self.claims.mkdir(parents=True)
        self.target.parent.mkdir(parents=True)
        self.active = self.claims / "active.json"
        self.active.write_text("{}")

        def sleep(seconds):
            if seconds < 1:         # a short retry of one file, not a round of the watcher
                return
            clock[0] += 1
            self.round = int(clock[0]) - 100
            step(self.round)
            if self.round >= rounds:
                (self.target.parent / "watch.stop").touch()
        self.round = 0
        fake = mock.Mock(monotonic=lambda: clock[0], sleep=sleep)
        patches.setdefault("fetch_issues", lambda root, cache: {})
        with mock.patch.multiple(dashboard, time=fake, **patches), mock.patch.object(sys, "stderr"), mock.patch.object(Path, "home", lambda: Path(tmp.name)):
            dashboard.watch(self.claims, self.target)

    def test_draws_on_change_and_heartbeat_and_survives_errors(self):
        drawn, real = [], dashboard.write

        def write(path, content):
            if path.name == dashboard.PAGE:
                drawn.append((self.round, "issue-8" in content, '"code": "noClaims"' in content))
                if len(drawn) == 3:
                    raise PermissionError("open elsewhere")
            real(path, content)

        def step(n):
            if n == 3:
                self.active.write_text(json.dumps({"8": claim(8)}))
            if n == 30:
                self.active.unlink()
        self.run_watch(32, step, write=write)
        self.assertEqual([d[0] for d in drawn], [0, 1, 3, 4, 24, 30], "start, issues, change (refused), retry, heartbeat, file gone")
        self.assertTrue(drawn[3][1])
        self.assertEqual([d[2] for d in drawn[-2:]], [False, True])

    def test_asks_github_every_five_minutes_and_shows_the_answer(self):
        asked, seen = [], []

        def fetch(root, cache):
            asked.append((self.round, root.name))
            return dict(cache, failed=True)
        self.run_watch(301, lambda n: seen.append('"failed": true' in self.target.read_text(encoding="utf-8")) if n < 3 else None, fetch_issues=fetch)
        self.assertEqual(asked, [(0, "app"), (300, "app")])
        self.assertEqual(seen, [False, True])
        self.assertEqual(json.loads((self.target.parent / dashboard.ISSUES).read_text()), dict(failed=True))

    def test_an_unexpected_error_never_ends_the_watcher(self):
        found, real = [], dashboard.page

        def page(directory, cache):
            if self.round < 5:
                raise KeyError("a format nobody expected")
            return real(directory, cache)
        self.run_watch(24, lambda n: found.append(self.target.exists()), page=page, traceback=mock.Mock())
        self.assertEqual((found[5], found[-1]), (False, True), "the next heartbeat draws it")

    def test_retries_a_busy_file_and_restores_a_deleted_folder(self):
        results, found = iter([("busy", [dict(code="busy")]), ("good", []), ("late", [])]), []

        def step(n):
            found.append(self.target.read_text(encoding="utf-8"))
            if n == 2:
                shutil.rmtree(self.target.parent.parent)
                self.active.write_text(json.dumps({"8": claim(8)}))
        self.run_watch(3, step, page=lambda *_: next(results))
        self.assertEqual(found, ["busy", "good", "late"])
        self.assertTrue((self.target.parent.parent / "index.html").exists())


class CommandTest(unittest.TestCase):
    """The real command from a small copy of the framework, on a repository with a linked worktree."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home, self.root, self.peer = self.base / "crewkit", self.base / "one/app", self.base / "peer"
        for name in ("scripts/crewkit.py", "scripts/dashboard.py", "core/templates/coord.py", ".gitignore", *(f"scripts/dashboard_ui/{p.name}" for p in dashboard.UI.iterdir())):
            (self.home / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(F / name, self.home / name)
        self.repository(self.root)
        self.git(self.root, "worktree", "add", "-q", "--detach", str(self.peer))

    def git(self, cwd, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd, check=True,
                              capture_output=True, text=True).stdout

    def repository(self, root):
        (root / ".ai/claims").mkdir(parents=True)
        (root / ".ai/claims/active.json").write_text(json.dumps({"5": claim(5)}))
        self.git(root, "init", "-q")
        self.git(root, "commit", "-q", "--allow-empty", "-m", "x")

    def command(self, root, *args, **options):
        return subprocess.run([sys.executable, self.home / "scripts/crewkit.py", "dashboard", root, *args],
                              cwd=self.base, capture_output=True, text=True, encoding="utf-8", **options)

    def test_one_board_per_project_inside_crewkit_and_nothing_in_the_project(self):
        self.git(self.home, "init", "-q")
        self.git(self.home, "add", "-A")
        self.git(self.home, "commit", "-q", "-m", "framework")
        before = sorted(self.root.rglob("*"))
        first, peer = self.command(self.root), self.command(self.peer)
        self.assertEqual((first.returncode, first.stderr), (0, ""))
        self.assertEqual(first.stdout, peer.stdout, "worktrees share one board")
        board = Path(first.stdout.strip())
        workspace = subprocess.run([sys.executable, F / "core/templates/coord.py", "workspace", "temp"], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(board, self.home / "projects" / json.loads(workspace.stdout)["project_id"] / "dashboard.html")
        self.assertIn("codex/issue-5", board.read_text(encoding="utf-8"))
        self.assertEqual([p for p in sorted(self.root.rglob("*")) if p not in before], [])
        self.assertFalse((self.peer / ".ai").exists())
        self.assertEqual(self.git(self.home, "status", "--porcelain"), "", "boards keep the CrewKit checkout clean")
        self.repository(self.base / "two/app")
        other = Path(self.command(self.base / "two/app").stdout.strip())
        self.assertNotEqual(other, board, "projects with the same folder name do not collide")
        index = (self.home / "projects/index.html").read_text(encoding="utf-8")
        for b in (board, other):
            self.assertIn(f'href="{b.parent.name}/dashboard.html"', index)

    def test_watch_follows_the_registry(self):
        watcher = subprocess.Popen([sys.executable, self.home / "scripts/crewkit.py", "dashboard", self.root, "--watch"],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
        try:
            board = Path(watcher.stdout.readline().strip())
            (self.root / ".ai/claims/active.json").write_text(json.dumps({"6": claim(6)}))
            again = self.command(self.root, "--watch")
            self.assertEqual(again.returncode, 0, again.stderr)
            self.assertIn("already running", again.stdout, "a second start only shows the page")
            deadline = time.monotonic() + 15
            seen = ""
            while "codex/issue-6" not in seen and time.monotonic() < deadline:
                time.sleep(0.2)
                with contextlib.suppress(PermissionError):      # Windows, while the watcher replaces the page
                    seen = board.read_text(encoding="utf-8")
            self.assertIn("codex/issue-6", seen)
            self.assertIsNone(watcher.poll())
            self.assertIn("stops", self.command(self.root, "--stop").stdout)
            self.command(self.root)
            self.assertEqual(watcher.wait(15), 0, "drawing once does not take the stop back")
            self.assertIn("No dashboard is running", self.command(self.root, "--stop").stdout)
            restarted = subprocess.Popen([sys.executable, self.home / "scripts/crewkit.py", "dashboard", self.root, "--watch"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(3)
            self.assertIsNone(restarted.poll(), "the old stop file does not end the next watcher")
            self.command(self.root, "--stop")
            self.assertEqual(restarted.wait(15), 0)
        finally:
            watcher.kill()
            watcher.communicate()

    def test_a_start_right_after_a_stop_waits_for_the_old_watcher(self):
        folder = self.home / "projects/one"
        old = dashboard.only_watcher(folder)
        self.assertIsNone(dashboard.start_watching(folder), "a running watcher is not waited for")
        (folder / "watch.stop").touch()
        waited = []
        with mock.patch.object(dashboard.time, "sleep", lambda _: waited.append(1) or (len(waited) == 3 and old.close())):
            new = dashboard.start_watching(folder)
        self.assertEqual((bool(new), len(waited)), (True, 3))
        new.close()

    def test_the_board_goes_to_the_configured_projects_folder(self):
        self.git(self.root, "config", "crewkit.workspace", str(self.base / "all"))
        board = Path(self.command(self.root).stdout.strip())
        self.assertEqual((board.parent.parent, board.is_file()), (self.base / "all", True))
        self.assertFalse((self.home / "projects").exists())
        self.git(self.root, "config", "crewkit.workspace", str(self.root / "inside"))
        r = self.command(self.root)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertIn("workspace", r.stderr)

    def test_the_start_file_runs_the_dashboard_and_reports_a_failure(self):
        folder = self.base / "desk \u0416"
        folder.mkdir()
        made = Path(self.command(self.root, "--shortcut", folder).stdout.strip())
        self.assertEqual(made, folder / "app dashboard.pyw")
        source = made.read_text(encoding="utf-8")
        self.assertIn('"--watch", "--open"]', source)
        self.assertEqual(self.command(self.root, "--shortcut", folder).returncode, 0, "its own file is replaced")
        # Without --open the test starts no browser. Without the message box a failure ends in an exit code.
        made.write_text(source.replace(', "--open"]', "]").replace('if os.name == "nt":\n            import ctypes', 'if False:\n            import ctypes'), encoding="utf-8")
        started = subprocess.Popen([sys.executable, made], stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 15
            while not list(self.home.glob("projects/*/dashboard.html")) and time.monotonic() < deadline:
                time.sleep(0.2)
            self.assertTrue(list(self.home.glob("projects/*/dashboard.html")))
        finally:
            self.assertIn("stops", self.command(self.root, "--stop").stdout)
            started.communicate(timeout=20)
        self.assertEqual(started.returncode, 0)
        shutil.move(self.home / "scripts/crewkit.py", self.home / "gone.py")
        failed = subprocess.run([sys.executable, made], capture_output=True, text=True)
        self.assertEqual(failed.returncode, 1)
        self.assertIn("The dashboard did not start", failed.stderr)

    def test_the_start_file_never_replaces_a_foreign_file(self):
        (self.base / "app dashboard.pyw").write_text("mine")
        self.assertEqual(self.command(self.root, "--shortcut", self.base).returncode, 1)
        self.assertEqual((self.base / "app dashboard.pyw").read_text(), "mine")
        self.assertEqual(self.command(self.root, "--shortcut", self.base / "nowhere").returncode, 1)

    def test_missing_and_damaged_registry_and_not_a_repository(self):
        active = self.root / ".ai/claims/active.json"
        for prepare, message in ((lambda: active.write_text("{"), "damaged"), (active.unlink, "no claims registry")):
            prepare()
            r = self.command(self.root)
            self.assertEqual(r.returncode, 1)
            self.assertIn(message, r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertTrue(Path(r.stdout.strip()).is_file(), "the page is still written and explains the problem")
        self.assertFalse(active.exists())
        for bad in (self.base, self.base / "nowhere"):
            r = self.command(bad)
            self.assertEqual((r.returncode, r.stdout), (1, ""))
            self.assertNotIn("Traceback", r.stderr)

    def test_planted_git_is_not_run(self):
        if os.name != "nt":
            self.skipTest("only Windows searches the current directory for a bare name")
        shutil.copy(Path(os.environ["SystemRoot"]) / "System32/hostname.exe", self.root / "git.exe")
        env = {k: v for k, v in os.environ.items() if k.upper() != "NODEFAULTCURRENTDIRECTORYINEXEPATH"}
        r = self.command(self.root, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)


def browser():
    """A Chromium that can run without a window: the one Playwright keeps, or an installed one."""
    cache = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".cache")) / "ms-playwright"
    shells = [p for p in cache.glob("chromium_headless_shell-*/*/*") if p.stem in ("chrome-headless-shell", "headless_shell")]
    return next(iter(map(str, shells)), None) or next(filter(None, map(shutil.which, ("chrome", "google-chrome", "chromium"))), None)


# Runs after the page's own script and leaves its results as the text of the page.
STEPS = """
const R={},B=t=>[...document.querySelectorAll('button')].find(b=>b.textContent.startsWith(t)),Q=s=>document.querySelectorAll(s).length,T=s=>document.querySelector(s)?.textContent;
B('Board').click();
R.board=[Q('.column'),Q('.need.card'),document.title,T('.question'),T('.need .go'),Q('.backlog .card')];
R.text=[Q('img'),document.body.textContent.includes('<img')];
B('Route').click();R.route=[Q('.ask'),Q('.rows details'),Q('.issues li'),Q('.board')];
B('Bugs').click();R.bugs=Q('.issues li');
document.getElementById('find').value='#5';document.getElementById('find').oninput();R.found=Q('.issues li');
held=1;D.drawn='2026-01-01T00:00:00Z';age();R.held=old.hidden;fresh=false;age();R.dead=old.hidden;held=0;age();R.old=old.hidden;
R.none=span(null);
D.tasks=[];draw();R.decisions=T('section .soft');D.decisions=[];draw();R.nothing=T('section .soft');D.known.reports=false;draw();R.unknown=T('section .soft');
B('Board').click();document.querySelector('.list').style.height='20px';document.querySelector('.list').scrollTop=30;document.getElementById('find').focus();
dispatchEvent(new Event('pagehide'));draw();document.querySelector('.list').style.height='20px';resume();R.place=[document.querySelector('.list').scrollTop,document.activeElement.id];
document.body.replaceChildren('RESULT'+JSON.stringify(R)+'END');
"""


class BrowserTest(PageFixture):
    """The page's own script in a real browser."""
    def test_views_search_and_warnings(self):
        program = browser()
        if not program:
            self.skipTest("no Chromium found")
        self.github()
        self.put({"1": claim(1, stage="merge", ask=dict(text="Merge it? <img src=x>", at="2026-12-02T10:00:00+00:00"),
                             chat=dict(app="claude", id="0" * 36, window="local_" + "0" * 36)), "2": claim(2)},
                 {"R": report("R", processed=processed(True))})
        cache = dict(at="2026-12-02T10:00:00+00:00", items=[dict(number=n, title="Issue %d" % n, labels=["bug"] * (n % 2)) for n in (1, 3, 4, 5, 6)])
        with mock.patch.object(dashboard, "SCRIPT", dashboard.SCRIPT + STEPS):
            dashboard.write(self.target, dashboard.page(self.claims, cache)[0])
        dom = subprocess.run([program, "--headless", "--disable-gpu", "--no-sandbox", f"--user-data-dir={self.home / 'browser'}", "--virtual-time-budget=2000",
                              "--dump-dom", self.target.as_uri()], capture_output=True, text=True, encoding="utf-8", timeout=60).stdout
        found = re.search("RESULT(.*)END", dom)
        self.assertTrue(found, dom[-500:])
        got = json.loads(html.unescape(found.group(1)))
        self.assertEqual(got["board"], [6, 1, "(1) demo dashboard", "Merge it? <img src=x>", "Answer", 4], "an issue in progress is not listed twice")
        self.assertEqual(got["text"], [0, True])
        self.assertEqual((got["route"], got["bugs"], got["found"]), ([1, 2, 5, 0], 3, 1))
        self.assertEqual((got["held"], got["dead"], got["old"], got["none"]), (True, False, False, "?"))
        self.assertIn("Open decisions from reports: 1", got["decisions"])
        self.assertEqual((got["nothing"], got["unknown"]), ("Nothing is waiting for you.", "Not available, see the error above."))
        self.assertEqual(got["place"], [30, "find"])


class IndependenceTest(unittest.TestCase):
    def test_nothing_about_the_dashboard_is_installed_into_projects(self):
        import crewkit
        profile = crewkit.default_profile("p")
        rendered = crewkit.render(Path("no-such-folder"), profile)
        self.assertFalse([k for k in rendered if "dashboard" in k])
        self.assertNotIn(b"dashboard", rendered[".ai/scripts/coord.py"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
