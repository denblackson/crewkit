"""The local dashboard: rendering, escaping, damaged input, atomic write, location and watching."""
from html.parser import HTMLParser
import base64
import contextlib
import hashlib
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
    """Tag names, attributes and the text of each section of the page."""
    def __init__(self, source):
        super().__init__()
        self.tags, self.sections, self.inside = [], {}, None
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag == "section":
            self.inside = dict(attrs)["id"]

    def handle_endtag(self, tag):
        if tag == "section":
            self.inside = None

    def handle_data(self, data):
        if self.inside:
            self.sections[self.inside] = self.sections.get(self.inside, "") + data


class PageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "demo"
        self.claims = self.root / ".ai/claims"
        self.claims.mkdir(parents=True)
        self.target = Path(tmp.name).resolve() / "board" / dashboard.PAGE
        self.target.parent.mkdir()

    def put(self, claims=None, reports=None):
        for name, data in (("active.json", claims), ("reports.json", reports)):
            if data is not None:
                raw = data if isinstance(data, bytes) else json.dumps(data).encode()
                (self.claims / name).write_bytes(raw)

    def draw(self):
        source, problems = dashboard.page(self.claims)
        dashboard.write(self.target, source)
        return self.target.read_text(encoding="utf-8"), problems

    def test_claims_are_grouped_by_status_with_their_fields(self):
        (self.root / ".ai/project.json").write_text(json.dumps(dict(repository="owner/repo")))
        self.put({"1": claim(1, "COMPLETED", pr=41), "2": claim(2, "BLOCKED", scopes=["docs", "src/pay"]), "3": claim(3, "PAUSED")})
        source, problems = self.draw()
        text = Tags(source).sections["claims"]
        self.assertEqual(problems, [])
        self.assertLess(text.index("Blocked (1)"), text.index("Completed (1)"))
        self.assertLess(text.index("Completed (1)"), text.index("PAUSED (1)"), "an unknown status is still shown")
        for need in ("#2", "codex-one", "codex/issue-2", "docs", "src/pay", "none yet"):
            self.assertIn(need, text)
        self.assertIn('href="https://github.com/owner/repo/pull/41"', source)
        self.assertIn('datetime="', source)

    def test_reports_are_sorted_by_whom_they_wait_for(self):
        answered = [dict(at="2026-12-04T10:00:00+00:00", by="first-mate", text="yes", user_authorized=True)]
        seen = dict(by="first-mate", at="2026-12-03T09:00:00+00:00")
        self.put({}, {r["id"]: r for r in (
            report("R-new"), report("R-read", read=seen),
            report("R-owner", read=seen, processed=processed(True)),
            report("R-answered", read=seen, processed=processed(True), decisions=answered),
            report("R-done", processed=processed(False), ack=seen),
            report("R-old", superseded_by="R-new"))})
        source, _ = self.draw()
        text = Tags(source).sections
        self.assertIn("R-owner", text["decisions"])
        self.assertIn("user: choose a plan", text["decisions"])
        self.assertNotIn("R-answered", text["decisions"])
        self.assertLess(text["reports"].index("Not read yet (1)"), text["reports"].index("Read, not processed (1)"))
        self.assertLess(text["reports"].index("not acknowledged by the author (1)"), text["reports"].index("R-answered"))
        for gone in ("R-owner", "R-done", "R-old"):
            self.assertNotIn(gone, text["reports"])

    def test_decision_text_and_report_text_stay_out(self):
        (self.claims / "reports").mkdir()
        (self.claims / "reports/R-1.md").write_text("BODY-TEXT")
        self.put({}, {"R-1": report("R-1", decisions=[dict(at="2026-12-03T10:00:00+00:00", by="x", text="DECISION-TEXT", user_authorized=False)])})
        source, _ = self.draw()
        self.assertNotIn("BODY-TEXT", source)
        self.assertNotIn("DECISION-TEXT", source)

    def test_every_registry_value_is_escaped(self):
        bad = {k: HOSTILE for k in ("issue", "agent", "status", "reserved_at", "branch", "pr")}
        done = dict(processed(True), route=HOSTILE)
        fields = dict(agent=HOSTILE, to=HOSTILE, issue=HOSTILE, kind=HOSTILE, title=HOSTILE, created_at=HOSTILE)
        self.put({HOSTILE: dict(bad, scopes=[HOSTILE])},
                 {"a": report(HOSTILE, **fields), "b": report(HOSTILE, **fields, processed=done), "c": report(HOSTILE, **fields, processed=processed(False))})
        source, _ = self.draw()
        page = Tags(source)
        self.assertEqual([t for t, _ in page.tags].count("script"), 1)
        self.assertNotIn("img", [t for t, _ in page.tags])
        self.assertFalse([a for _, a in page.tags if any(k.startswith("on") or k == "style" for k in a)])
        self.assertGreaterEqual(source.count("&lt;script&gt;alert(1)"), 20)

    def test_odd_text_can_be_written(self):
        self.put(b'{"1": {"issue": 1, "status": "BLOCKED", "agent": "\\ud800 \\u202e \\u0416"}}')
        source, problems = self.draw()
        self.assertIn("\u0416", source)
        self.assertEqual(problems, [])

    def test_page_loads_nothing_and_its_policy_matches_its_content(self):
        self.put({"1": claim(1)}, {"R": report("R")})
        source, _ = self.draw()
        page = Tags(source)
        policy = next(a["content"] for t, a in page.tags if a.get("http-equiv") == "Content-Security-Policy")
        self.assertIn("default-src 'none'", policy)
        for name in ("style", "script"):
            body = re.search(f"<{name}>(.*?)</{name}>", source, re.S).group(1)
            self.assertIn(base64.b64encode(hashlib.sha256(body.encode()).digest()).decode(), policy)
            self.assertNotIn("url(", body)
            self.assertNotIn("import", body)
        self.assertFalse([t for t, a in page.tags if "src" in a or t in ("link", "iframe", "object", "form")])

    def test_empty_registry(self):
        self.put({}, {})
        source, problems = self.draw()
        text = Tags(source).sections
        self.assertEqual(problems, [])
        self.assertNotIn('role="alert"', source)
        self.assertIn("No claims", text["claims"])
        self.assertIn("No decisions are waiting", text["decisions"])
        self.assertIn("No reports to read", text["reports"])

    def test_missing_registry(self):
        source, problems = self.draw()
        self.assertEqual(len(problems), 1, "a missing reports.json is normal before the first report")
        self.assertIn("no claims registry", problems[0])
        self.assertIn('role="alert"', source)
        self.assertNotIn("Nobody has reserved", source)

    def test_damaged_registry_is_an_error_and_never_an_empty_list(self):
        for raw in (b'{"1": ', b"[]", b"\xff\xfe", b"\xef\xbb\xbf{}", b"", b"[" * 200000):
            with self.subTest(raw=raw[:8]):
                self.put(raw, {"R-1": report("R-1")})
                source, problems = self.draw()
                self.assertIn("active.json is damaged", problems[0])
                self.assertNotIn("Nobody has reserved", source)
                self.assertIn("<b>?</b>All claims", source)
                self.assertIn("R-1", Tags(source).sections["reports"], "the other file is still shown")
                self.put({"1": claim(1)}, raw)
                source, problems = self.draw()
                self.assertIn("reports.json is damaged", problems[0])
                self.assertNotIn("No decisions are waiting", source)
                self.assertIn("codex/issue-1", Tags(source).sections["claims"])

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
                    self.assertIn("active.json cannot be read right now", problems[0])
                    self.assertNotIn("damaged", source)
                    self.assertNotIn("Restore", source)
                    self.assertNotIn("Nobody has reserved", source)
                    self.assertIn("<b>?</b>All claims", source)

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
        self.assertEqual(problems, [])
        self.assertIn("codex/issue-1", Tags(source).sections["claims"])

    def test_a_lost_report_index_is_not_an_empty_one(self):
        (self.claims / "reports").mkdir()
        (self.claims / "reports/R-1.md").write_text("x")
        self.put({})
        source, problems = self.draw()
        self.assertIn("report files but no", problems[0])
        self.assertNotIn("No decisions are waiting", source)

    def test_a_long_decision_note_is_shown_whole(self):
        self.put({}, {"R": report("R", processed=dict(processed(True), route="a" * 990 + " or plan B"))})
        self.assertIn("or plan B", Tags(self.draw()[0]).sections["decisions"])

    def test_a_deeply_nested_profile_only_costs_the_links(self):
        (self.root / ".ai/project.json").write_text("[" * 200000)
        self.put({"1": claim(1)})
        source, problems = self.draw()
        self.assertEqual(problems, [])
        self.assertNotIn("github.com", source)

    def test_malformed_records_are_counted_and_the_rest_is_shown(self):
        self.put({"1": claim(1), "2": "x", "3": {}}, {"a": report("R-ok"), "b": None, "c": report("R-bad", processed="x"), "d": {}})
        source, problems = self.draw()
        self.assertIn("1 record(s) in active.json", problems[0])
        self.assertIn("2 record(s) in reports.json", problems[1])
        self.assertIn("not recorded", source)
        self.assertIn("R-ok", source)

    def test_failed_write_keeps_the_old_page_and_leaves_no_file(self):
        self.put({})
        before, _ = self.draw()
        self.put({"1": claim(1)})
        with mock.patch.object(dashboard.os, "replace", side_effect=PermissionError("open elsewhere")):
            with self.assertRaises(PermissionError):
                self.draw()
        self.assertEqual(self.target.read_text(encoding="utf-8"), before)
        self.assertEqual([p.name for p in self.target.parent.iterdir()], [dashboard.PAGE])

    def test_page_calls_itself_old_unless_the_script_finds_it_fresh(self):
        self.put({})
        source, _ = self.draw()
        old = next(a for t, a in Tags(source).tags if a.get("id") == "old")
        self.assertNotIn("hidden", old, "without the script the warning stays visible")
        self.assertIn("<60000", dashboard.SCRIPT)
        self.assertIn("setInterval(age,", dashboard.SCRIPT, "the warning must appear while a reload is held")
        self.assertLess(dashboard.HEARTBEAT + 15 + 5, 60, "a watched page is never called old")


class WatchTest(unittest.TestCase):
    def test_draws_on_change_and_heartbeat_and_survives_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            claims, target, clock, drawn = Path(tmp), Path(tmp) / "board.html", [100.0], []
            active = claims / "active.json"
            active.write_text("{}")
            steps = {2: lambda: active.write_text(json.dumps({"8": claim(8)})), 30: active.unlink}

            def sleep(seconds):
                if seconds < 1:         # a short retry of one file, not a round of the watcher
                    return
                clock[0] += 1
                rounds = int(clock[0]) - 100
                steps.get(rounds, lambda: None)()
                if rounds == 32:
                    raise KeyboardInterrupt
            real = dashboard.write

            def write(path, content):
                drawn.append((int(clock[0]) - 100, "issue-8" in content, "no claims registry" in content))
                if len(drawn) == 2:
                    raise PermissionError("open elsewhere")
                real(path, content)
            fake = mock.Mock(monotonic=lambda: clock[0], sleep=sleep)
            with mock.patch.object(dashboard, "time", fake), mock.patch.object(dashboard, "write", write), \
                    mock.patch.object(sys, "stderr"):
                with self.assertRaises(KeyboardInterrupt):
                    dashboard.watch(claims, target)
            self.assertEqual([d[0] for d in drawn], [0, 2, 3, 23, 30], "start, change (refused), retry, heartbeat, file gone")
            self.assertTrue(drawn[2][1])
            self.assertTrue(drawn[4][2])


    def test_retries_a_busy_file_after_a_second_and_restores_a_deleted_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            claims, target, rounds = Path(tmp) / "claims", Path(tmp) / "board/board.html", []
            claims.mkdir()
            (claims / "active.json").write_text(json.dumps({"8": claim(8)}))
            results = iter([("busy", ["active.json " + dashboard.BUSY]), ("good", []), ("late", [])])

            def sleep(seconds):
                if seconds < 1:         # a short retry of one file, not a round of the watcher
                    return
                rounds.append(target.read_text(encoding="utf-8"))
                if len(rounds) == 2:
                    shutil.rmtree(target.parent)
                    (claims / "active.json").write_text("{}")
                if len(rounds) == 3:
                    raise KeyboardInterrupt
            fake = mock.Mock(monotonic=lambda: 100.0, sleep=sleep)
            with mock.patch.object(dashboard, "time", fake), mock.patch.object(dashboard, "page", lambda _: next(results)):
                with self.assertRaises(KeyboardInterrupt):
                    dashboard.watch(claims, target)
            self.assertEqual(rounds, ["busy", "good", "late"])


    def test_writes_the_project_list_again_after_it_was_lost(self):
        with tempfile.TemporaryDirectory() as tmp:
            claims, boards, found = Path(tmp) / "claims", Path(tmp) / "projects", []
            claims.mkdir()
            (claims / "active.json").write_text("{}")

            def sleep(seconds):
                if seconds < 1:         # a short retry of one file, not a round of the watcher
                    return
                found.append((boards / "index.html").exists())
                shutil.rmtree(boards)
                (claims / "active.json").write_text(json.dumps({"8": claim(8)}))
                if len(found) == 2:
                    raise KeyboardInterrupt
            fake = mock.Mock(monotonic=lambda: 100.0, sleep=sleep)
            with mock.patch.object(dashboard, "time", fake), mock.patch.object(dashboard, "BOARDS", boards):
                with self.assertRaises(KeyboardInterrupt):
                    dashboard.watch(claims, boards / "one" / dashboard.PAGE, index=True)
            self.assertEqual(found, [True, True])


class CommandTest(unittest.TestCase):
    """The real command from a small copy of the framework, on a repository with a linked worktree."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home, self.root, self.peer = self.base / "crewkit", self.base / "one/app", self.base / "peer"
        for name in ("scripts/crewkit.py", "scripts/dashboard.py", "core/templates/coord.py", ".gitignore"):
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
            deadline = time.monotonic() + 15
            seen = ""
            while "codex/issue-6" not in seen and time.monotonic() < deadline:
                time.sleep(0.2)
                with contextlib.suppress(PermissionError):      # Windows, while the watcher replaces the page
                    seen = board.read_text(encoding="utf-8")
            self.assertIn("codex/issue-6", seen)
            self.assertIsNone(watcher.poll())
        finally:
            watcher.kill()
            watcher.communicate()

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


class IndependenceTest(unittest.TestCase):
    def test_nothing_about_the_dashboard_is_installed_into_projects(self):
        import crewkit
        profile = crewkit.default_profile("p")
        rendered = crewkit.render(Path("no-such-folder"), profile)
        self.assertFalse([k for k in rendered if "dashboard" in k])
        self.assertNotIn(b"dashboard", rendered[".ai/scripts/coord.py"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
