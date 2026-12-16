"""Integration tests with real git worktrees and competing Python processes."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class RegistryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "primary"
        self.peer = self.base / "peer"
        self.root.mkdir()
        self.git("init", "-q")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-q", "--allow-empty", "-m", "fixture")
        self.git("worktree", "add", "-q", "--detach", str(self.peer))
        self.git("update-ref", "refs/remotes/origin/develop", "HEAD")
        self.script = self.root / ".ai/scripts/coord.py"
        self.script.parent.mkdir(parents=True)
        (self.root / ".ai/project.json").write_text(json.dumps({"base":"origin/develop"}))
        shutil.copyfile(Path(__file__).with_name("coord.py"), self.script)

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def entry(self, agent, issue, scope):
        return dict(issue=issue, worktree=str(self.base / f"{agent}-{issue}"), scopes=[scope])

    def command(self, *args, cwd=None):
        return subprocess.run([sys.executable, self.script, *args], cwd=cwd or self.root,
                              capture_output=True, text=True)

    def race(self, issues, scopes):
        workers = []
        for owner, issue, scope, cwd in zip(("claude", "codex"), issues, scopes, (self.root, self.peer)):
            spec = self.base / (owner + ".json")
            spec.write_text(json.dumps([self.entry(owner, issue, scope)]))
            workers.append(subprocess.Popen([sys.executable, self.script, "reserve", owner, spec],
                                            cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
        for worker in workers:
            worker.communicate(timeout=10)
        self.assertEqual(sorted(w.returncode for w in workers), [0, 1])
        records = json.loads(self.command("list", cwd=self.peer).stdout)
        self.assertEqual(len(records), 1)
        self.assertFalse((self.peer / ".ai").exists())

    def test_same_issue(self):
        self.race((1, 1), ("docs/a", "docs/b"))

    def test_intersecting_scopes(self):
        self.race((1, 2), ("Backend/Service", "backend/service/tests/a.cs"))

    def test_batch_and_lifecycle(self):
        spec = self.base / "issues.json"
        first = self.entry("codex", 1, "docs")
        second = self.entry("codex", 2, "docs/a")
        spec.write_text(json.dumps([first, second]))
        self.assertNotEqual(self.command("reserve", "codex", spec).returncode, 0)
        self.assertEqual(json.loads(self.command("list").stdout), {})
        second["scopes"] = ["docs2"]
        spec.write_text(json.dumps([first, second]))
        self.assertEqual(self.command("reserve", "codex", spec).returncode, 0)
        self.assertEqual(self.command("worktree", "codex", "1").returncode, 0)
        wt = Path(first["worktree"])
        self.assertTrue((wt / "CLAUDE.md").exists())
        self.assertEqual(len(json.loads(self.command("list", cwd=wt).stdout)), 2)
        self.assertNotEqual(self.command("update", "codex", "1", "--add-scope", "docs2/x").returncode, 0)
        self.assertNotEqual(self.command("update", "claude", "1", "--status", "BLOCKED").returncode, 0)
        self.assertEqual(self.command("update", "codex", "1", "--status", "COMPLETED").returncode, 0)
        self.assertNotEqual(self.command("release", "codex", "1").returncode, 0)
        self.assertNotEqual(self.command("release", "claude", "1", "--human-authorized").returncode, 0)
        self.assertEqual(self.command("release", "codex", "1", "--human-authorized").returncode, 0)


    def test_crash_and_session(self):
        spec = self.base / "session.json"
        spec.write_text(json.dumps([self.entry("other", 7, "docs")]))
        self.assertEqual(self.command("reserve", "other-a", spec).returncode, 0)
        code = "import coord,os; lock=coord.locked(coord.Path('../claims')); lock.__enter__(); os._exit(17)"
        crash = subprocess.run([sys.executable, "-c", code], cwd=self.script.parent)
        self.assertEqual(crash.returncode, 17)
        self.assertIn("7", json.loads(self.command("list", cwd=self.peer).stdout))
        self.assertNotEqual(self.command("release","other-b","7","--human-authorized").returncode,0)

    def finish(self, agent, issue, scope, merged=True, commit=False, dirty=False, status="COMPLETED"):
        """Reserve, create the worktree, optionally add work, and point a stub gh at the result."""
        spec = self.base / f"{agent}-{issue}.json"
        spec.write_text(json.dumps([self.entry(agent, issue, scope)]))
        self.assertEqual(self.command("reserve", agent, spec).returncode, 0)
        self.assertEqual(self.command("worktree", agent, str(issue)).returncode, 0)
        record = json.loads(self.command("list").stdout)[str(issue)]
        wt = Path(record["worktree"])
        if commit:
            (wt / "work.txt").write_text("x")
            subprocess.run(["git", "-C", str(wt), "add", "work.txt"], check=True)
            subprocess.run(["git", "-C", str(wt), "-c", "user.name=T", "-c", "user.email=t@e.invalid", "commit", "-qm", "work"], check=True)
        if dirty:
            (wt / "scratch.txt").write_text("unique")
        tip = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
        stub = self.base / "gh.py"
        stub.write_text("import json,os;print(os.environ['CREWKIT_GH_REPLY'])")
        os.environ["CREWKIT_GH"] = str(stub)
        os.environ["CREWKIT_GH_REPLY"] = json.dumps(dict(state="MERGED" if merged else "OPEN", headRefName=record["branch"], headRefOid=tip))
        self.addCleanup(lambda: (os.environ.pop("CREWKIT_GH", None), os.environ.pop("CREWKIT_GH_REPLY", None)))
        self.assertEqual(self.command("update", agent, str(issue), "--pr", "9", "--status", status).returncode, 0)
        return wt, record

    def branches(self):
        return subprocess.check_output(["git", "-C", str(self.root), "branch", "--format=%(refname:short)"], text=True).split()

    def test_cleanup_squash_merged_task_and_other_claims_survive(self):
        wt, record = self.finish("codex", 1, "docs", commit=True)
        spec = self.base / "other.json"
        spec.write_text(json.dumps([self.entry("claude", 2, "docs2")]))
        self.assertEqual(self.command("reserve", "claude", spec).returncode, 0)
        self.assertNotEqual(self.command("cleanup", "claude", "1").returncode, 0)
        plan = self.command("cleanup", "codex", "1")
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.assertTrue(wt.exists() and record["branch"] in self.branches())
        done = self.command("cleanup", "codex", "1", "--apply")
        self.assertNotEqual(done.returncode, 0)          # squash-style branch: Git refuses, nothing is forced
        self.assertIn("--force-branch", done.stderr)
        self.assertFalse(wt.exists())                     # worktree already removed without force
        self.assertIn(record["branch"], self.branches())
        self.assertEqual(sorted(json.loads(self.command("list").stdout)), ["1", "2"])   # claim kept
        done = self.command("cleanup", "codex", "1", "--apply", "--force-branch")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn(record["branch"], self.branches())
        self.assertEqual(sorted(json.loads(self.command("list").stdout)), ["2"])

    def test_cleanup_ordinary_merge_needs_no_force(self):
        wt, record = self.finish("codex", 8, "d8")
        done = self.command("cleanup", "codex", "8", "--apply")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(wt.exists())
        self.assertNotIn(record["branch"], self.branches())
        self.assertNotIn("8", json.loads(self.command("list").stdout))

    def test_cleanup_refuses_unsafe_states(self):
        for name, kwargs in [("dirty", dict(dirty=True)), ("unmerged", dict(merged=False)), ("blocked", dict(status="BLOCKED"))]:
            with self.subTest(name):
                n = {"dirty": 3, "unmerged": 4, "blocked": 5}[name]
                wt, record = self.finish("codex", n, f"d{n}", **kwargs)
                result = self.command("cleanup", "codex", str(n), "--apply")
                self.assertNotEqual(result.returncode, 0)
                self.assertTrue(wt.exists() and record["branch"] in self.branches())
                self.assertIn(str(n), json.loads(self.command("list").stdout))

    def test_cleanup_refuses_branch_with_commits_missing_from_the_pr(self):
        wt, record = self.finish("codex", 6, "d6")
        os.environ["CREWKIT_GH_REPLY"] = json.dumps(dict(state="MERGED", headRefName=record["branch"], headRefOid="0" * 40))
        self.assertNotEqual(self.command("cleanup", "codex", "6", "--apply").returncode, 0)
        self.assertTrue(wt.exists() and record["branch"] in self.branches())

if __name__ == "__main__":
    unittest.main(verbosity=2)
