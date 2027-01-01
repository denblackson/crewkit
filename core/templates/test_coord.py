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
        (self.root / ".ai/project.json").write_text(json.dumps({"base":"origin/develop","repository":"owner/repo"}))
        # The production script always runs gh. The fixture copy gets a stub in that one line, so tests stay deterministic
        # without a switch in the shipped file.
        self.reply = self.base / "gh-reply.json"
        stub = self.base / "gh.py"
        stub.write_text("import pathlib,sys;print(pathlib.Path(sys.argv[1]).read_text())")
        source = Path(__file__).with_name("coord.py").read_text(encoding="utf-8")
        self.assertEqual(source.count('GH = ["gh"]\n'), 1)
        self.script.write_text(source.replace('GH = ["gh"]\n', f"GH = {[sys.executable, str(stub), str(self.reply)]!r}\n"), encoding="utf-8")
        (self.root / ".git/info/exclude").write_text("*.local\nobj/\nbin/\n")
        self.git("config", "--local", "crewkit.workspace", str(self.base / "workspace"))

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def workspace(self, kind, task=None, *options, cwd=None):
        args = ("workspace", kind) + ((task,) if task else ()) + options
        result = self.command(*args, cwd=cwd)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def entry(self, agent, issue, scope):
        return dict(issue=issue, scopes=[scope])

    def command(self, *args, cwd=None):
        return subprocess.run([sys.executable, self.script, *args], cwd=cwd or self.root,
                              capture_output=True, text=True, encoding="utf-8")

    def note_packet(self, wt):
        source = wt / ".ai/tasks/7.json"
        source.parent.mkdir(parents=True)
        source.write_text(json.dumps(dict(owner="codex", task_id=7, worktree=str(wt),
                                         compact_notes="Verify \u2713", secret="NEVER_COPY")))
        return source, source.with_suffix(".compact.md")

    def test_checkpoint_recovery(self):
        source, target = self.note_packet(self.root)
        cmd = ("checkpoint", "codex", "7")
        self.assertNotEqual(self.command(*cmd).returncode, 0)
        (self.root / ".git/info/exclude").write_text("/.ai/tasks/\n")
        for args in (("claude", "7"), ("codex", "../7")):
            self.assertNotEqual(self.command("checkpoint", *args).returncode, 0)
        self.assertFalse(target.exists())
        result = self.command(*cmd)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / ".ai/claims").exists())
        self.assertIn("Verify \u2713", target.read_text(encoding="utf8"))
        self.assertNotIn("NEVER_COPY", target.read_text(encoding="utf8"))
        self.assertEqual(self.command(*cmd, "--check").returncode, 0)
        original = target.read_bytes()
        source.write_bytes(source.read_bytes() + b" ")
        self.assertNotEqual(self.command(*cmd, "--check").returncode, 0)
        self.assertEqual(target.read_bytes(), original)
        self.assertEqual(self.command(*cmd).returncode, 0)
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-q", "--allow-empty", "-m", "advance")
        self.assertNotEqual(self.command(*cmd, "--check").returncode, 0)
        target.write_bytes(original + b"manual")
        self.assertNotEqual(self.command(*cmd).returncode, 0)
        self.assertEqual(target.read_bytes(), original + b"manual")

    def test_checkpoint_claim(self):
        (self.root / ".git/info/exclude").write_text("/.ai/tasks/\n")
        (self.root / ".ai/project.json").write_text('{"execution":"multi","base":"origin/develop","repository":"owner/repo"}')
        wt = self.adopt(7, "ai/codex/issue-7")
        source, target = self.note_packet(wt)
        cmd = ("checkpoint", "codex", "7")
        self.assertNotEqual(self.command(*cmd, cwd=wt).returncode, 0)
        self.assertEqual(self.reserve_existing("codex", 7, wt).returncode, 0)
        result = self.command(*cmd, cwd=wt)
        self.assertEqual(result.returncode, 0, result.stderr)
        primary, _ = self.note_packet(self.root)
        os.utime(primary, (2000000000, 2000000000))
        self.assertNotEqual(self.command(*cmd, "--check", cwd=wt).returncode, 0)
        source.write_bytes(source.read_bytes() + b" ")
        primary.write_bytes(source.read_bytes())
        os.utime(primary, (2000000000, 2000000000))
        self.assertEqual(self.command(*cmd, cwd=wt).returncode, 0)
        self.assertEqual(self.command(*cmd, "--check", cwd=wt).returncode, 0)
        target.unlink()
        self.assertEqual(primary.read_bytes(), source.read_bytes())

    def commit_all(self, message):
        self.git("add", "-A")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", message)
        return self.head()

    def head(self):
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.root, text=True).strip()

    def put(self, files):
        for name, data in files.items():
            (self.root / name).parent.mkdir(exist_ok=True)
            (self.root / name).write_bytes(data.encode() if isinstance(data, str) else data)

    def handover_fixture(self):
        """A committed base, a complete packet, and a committed change of every kind."""
        (self.root / ".git/info/exclude").write_text("/.ai/\n*.local\n")
        self.git("config", "core.autocrlf", "false")
        self.put({"a.py": "old = 1\n", "docs/guide.md": "The old word stays here.\n", "docs/run.md": "Run `old` now.\n", "gen/x.cs": "old\n", "gone.py": "bye\n",
                  "move.py": "".join(f"row {i}\n" for i in range(50)), "win.txt": "one\r\ntwo\r\n", "run.sh": "echo\n", "pic.bin": b"\0\1", "other.py": "base = 1\n"})
        self.fork = self.commit_all("base")
        self.git("update-ref", "refs/remotes/origin/develop", "HEAD")
        self.put({".ai/artifacts/t.log": "ok"})
        self.packet, _ = self.note_packet(self.root)
        self.good = dict(owner="codex", task_id=7, worktree=str(self.root), objective="Do it", requirements_refs=["#7"], approved_decisions=["none: small"],
                         skills=["none: no domain"], verification=["unit: exit 0 .ai/artifacts/t.log"], next_action="review")
        self.packet.write_text(json.dumps(self.good))
        self.put({"a.py": "new = 2\n", "docs/guide.md": "The new word stays here.\n", "docs/run.md": "Run `new` now.\n", "gen/x.cs": "generated = 5\n",
                  "added \u2713.py": "fresh = 3\n", "prod.key": "PRIVATE_VALUE\n", "win.txt": "one\r\nTWO\r\n", "pic.bin": b"\0\2",
                  "marked.py": "hidden = 6\n", ".gitattributes": "gen/** linguist-generated\nmarked.py -diff\n"})
        (self.root / "gone.py").unlink()
        (self.root / "move.py").rename(self.root / "moved.py")
        self.git("update-index", "--chmod=+x", "run.sh")
        self.git("config", "core.filemode", "false")
        return self.commit_all("change")

    def handover(self, *options):
        result = self.command("handover", "codex", "7", *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        texts = [(self.root / f).read_bytes().decode() for f in data["files"]]
        return data, "".join(x.partition("\n")[2] for x in texts)

    def test_handover_writes_the_review_files(self):
        head = self.handover_fixture()
        index = (self.root / ".git/index").read_bytes()
        data, text = self.handover()
        for need in ("+new = 2", "[-old-]{+new+}", "+Run `new` now.", "+fresh = 3", "-bye", "+generated = 5", "+TWO\r\n", "move.py -> moved.py", "new mode 100755",
                     "docs/guide.md (changed words only)", "gen/** linguist-generated"):
            self.assertIn(need, text)
        self.assertNotIn("PRIVATE_VALUE", text)
        self.assertEqual([x.split(" (")[0] for x in data["not_shown"]], ["A marked.py", "A prod.key", "M pic.bin"])
        for entry in data["not_shown"]:
            self.assertIn(f"# {entry}\n", text)
        self.assertEqual((data["head"], data["base"], data["changed_paths"]), (head, self.fork, 13))
        self.assertEqual((self.root / ".git/index").read_bytes(), index)
        self.assertFalse(set(data["files"]) & set(self.handover()[0]["files"]))

    def test_handover_asks_for_checks_that_the_changed_files_need(self):
        self.handover_fixture()
        self.assertEqual(self.handover()[0]["security_review"], "decide by delivery.md")
        self.change_checks(dict(paths=["gone.py"], check="Contract"), dict(paths=["moved.py"], security=True))
        self.assertIn("'Contract' (because of 'gone.py')", self.command("handover", "codex", "7").stderr)
        self.change_checks(dict(paths=["move.py"], check="Contract"), dict(paths=["moved.py"], security=True))
        self.assertIn("'Contract' (because of 'move.py')", self.command("handover", "codex", "7").stderr)
        self.packet.write_text(json.dumps(dict(self.good, verification=self.good["verification"] + ["not run: Contract, no Docker"])))
        self.assertEqual(self.handover()[0]["security_review"], "required")

    def test_handover_names_a_submodule_that_git_is_told_to_ignore(self):
        self.handover_fixture()
        self.put({".gitmodules": '[submodule "lib"]\n\tpath = lib\n\turl = ./lib\n\tignore = all\n'})
        self.git("add", ".gitmodules")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{self.fork},lib")
        (self.root / "lib").mkdir()
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "module")
        _, text = self.handover()
        self.assertIn("# A lib\n", text)
        self.assertIn(f"+Subproject commit {self.fork}", text)

    def test_handover_splits_a_large_change_without_losing_text(self):
        self.handover_fixture()
        self.put({"big.py": "".join(f"line_{i} = {i}\n" for i in range(9000)) + "x" * 70_000 + "\n",
                  **{f"many/{'long_name_' * 8}{i}.py": f"many = {i}\n" for i in range(400)}})
        self.commit_all("large")
        data, text = self.handover()
        self.assertGreater(len(data["files"]), 10)
        self.assertTrue(all((self.root / f).stat().st_size < 31_000 for f in data["files"]))
        for i in range(9000):
            self.assertIn(f"+line_{i} = {i}\n", text)
        for i in range(400):
            self.assertIn(f"+many = {i}\n", text)
        self.assertIn("x" * 70_000, text)

    def test_handover_refuses_an_incomplete_packet(self):
        self.handover_fixture()
        for key, value, need in (("objective", " ", "objective is empty"), ("requirements_refs", [""], "requirements_refs is empty"),
                                 ("approved_decisions", [], "none: REASON"), ("skills", ["create-feature"], "NAME: loaded"),
                                 ("verification", [], "verification is empty"), ("verification", ["unit passed"], "'unit passed'"),
                                 ("verification", ["unit: failed .ai/artifacts/t.log"], "no check that ran and passed"),
                                 ("next_action", None, "next_action is empty"), ("owner", "claude", "owner mismatch")):
            with self.subTest(key=key, value=value):
                self.packet.write_text(json.dumps(dict(self.good, **{key: value})))
                result = self.command("handover", "codex", "7")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(need, result.stderr)
        self.packet.write_text(json.dumps(self.good))
        self.put({"loose.py": "x\n"})
        self.assertIn("Commit the change first", self.command("handover", "codex", "7").stderr)
        (self.root / "loose.py").unlink()
        self.git("update-ref", "-d", "refs/remotes/origin/develop")
        self.assertIn("is no commit here", self.command("handover", "codex", "7").stderr)
        self.packet.unlink()
        self.assertNotEqual(self.command("handover", "codex", "7").returncode, 0)
        self.assertFalse((self.root / ".ai/artifacts/7").exists())

    def test_handover_recheck_shows_what_changed_after_the_recorded_review(self):
        self.handover_fixture()
        self.put({"big.py": "value = 1\n" * 12_000})
        (self.root / "prod.key").unlink()
        reviewed = self.commit_all("first")
        self.put({".ai/artifacts/verdict.md": "changes needed"})
        entry = dict(verdict="changes needed", commit=reviewed, result=".ai/artifacts/verdict.md")
        self.packet.write_text(json.dumps(dict(self.good, reviews=dict(reviewer=entry, security=None))))
        self.assertIn("Nothing changed", self.command("handover", "codex", "7", "--recheck", "reviewer").stderr)
        self.assertIn("reviews.security", self.command("handover", "codex", "7", "--recheck", "security").stderr)
        # The base moves on and is merged: its own files are not part of the recheck.
        self.git("checkout", "-q", "-b", "upstream", self.fork)
        self.put({"other.py": "upstream = 9\n"})
        self.commit_all("upstream")
        self.git("update-ref", "refs/remotes/origin/develop", "HEAD")
        self.git("checkout", "-q", "-")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "merge", "-q", "--no-edit", "upstream")
        self.put({"a.py": "fixed = 4\n"})
        self.commit_all("fix")
        data, text = self.handover("--recheck", "reviewer")
        self.assertEqual((data["since"], data["cheaper"], data["changed_paths"]), (reviewed, "same reviewer", 1))
        self.assertIn("+fixed = 4", text)
        for never in ("+value = 1", "upstream = 9"):
            self.assertNotIn(never, text)
        os.utime(self.root / ".ai/artifacts/verdict.md", (1_700_000_000, 1_700_000_000))
        data, text = self.handover("--recheck", "reviewer")
        self.assertEqual(data["cheaper"], "fresh reviewer")
        self.assertIn("+value = 1", text)
        self.assertIn("Where delivery.md requires a fresh reviewer", data["note"])
        self.assertEqual(data["not_shown"], ["A marked.py (CONTENT NOT SHOWN: binary, or marked as binary)", "M pic.bin (CONTENT NOT SHOWN: binary, or marked as binary)"])
        self.assertEqual(data["moved_by_base_only"], [])
        self.assertEqual(data["changed_paths"], 1)
        for bad in (dict(entry, commit=reviewed[:12]), dict(entry, commit="--help"), dict(entry, commit="0" * 40), dict(entry, result="docs/guide.md"),
                    dict(entry, result=".ai/artifacts/../../docs/guide.md"), "approve"):
            self.packet.write_text(json.dumps(dict(self.good, reviews=dict(reviewer=bad))))
            self.assertNotEqual(self.command("handover", "codex", "7", "--recheck", "reviewer").returncode, 0, bad)

    def test_handover_recheck_names_a_path_that_only_the_base_moved(self):
        self.handover_fixture()
        reviewed = self.head()
        self.put({".ai/artifacts/verdict.md": "ok"})
        self.packet.write_text(json.dumps(dict(self.good, reviews=dict(reviewer=dict(verdict="approve", commit=reviewed, result=".ai/artifacts/verdict.md")))))
        self.git("checkout", "-q", "-b", "upstream", self.fork)
        self.put({"a.py": "new = 2\n"})
        self.commit_all("same edit upstream")
        self.git("update-ref", "refs/remotes/origin/develop", "HEAD")
        self.git("checkout", "-q", "-")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "merge", "-q", "--no-edit", "upstream")
        data, _ = self.handover("--recheck", "reviewer")
        self.assertEqual((data["moved_by_base_only"], data["changed_paths"]), (["a.py"], 0))
        # The same after a rebase, when the reviewed commit is no longer part of the branch.
        self.git("reset", "-q", "--hard", reviewed)
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "rebase", "-q", "upstream")
        self.assertNotEqual(self.head(), reviewed)
        data, _ = self.handover("--recheck", "reviewer")
        self.assertEqual((data["moved_by_base_only"], data["changed_paths"]), (["a.py"], 0))

    def test_handover_edges(self):
        self.handover_fixture()
        self.packet.write_text(json.dumps(dict(self.good, verification=["not run: documentation only"])))
        self.handover()
        self.packet.write_text(json.dumps(self.good))
        self.put({"loose.py": "x\n"})
        self.git("config", "status.showUntrackedFiles", "no")
        self.assertIn("Commit the change first", self.command("handover", "codex", "7").stderr)
        (self.root / "loose.py").unlink()
        self.git("mv", "prod.key", "notes.txt")
        self.git("update-ref", "refs/remotes/origin/develop", "HEAD")
        self.commit_all("rename")
        data, text = self.handover()
        self.assertIn("prod.key -> notes.txt (CONTENT NOT SHOWN: the name looks like a secret)", text)

    def test_handover_works_from_a_subdirectory_of_a_claimed_worktree(self):
        self.handover_fixture()
        (self.root / ".ai/project.json").write_text('{"execution":"multi","base":"origin/develop","repository":"owner/repo"}')
        wt = self.adopt(8, "ai/codex/issue-8")
        self.assertEqual(self.reserve_existing("codex", 8, wt).returncode, 0)
        (wt / "docs/guide.md").write_bytes(b"Another word stays here.\n")
        for args in (("add", "-A"), ("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-q", "-m", "w")):
            subprocess.run(["git", "-C", str(wt), *args], check=True, capture_output=True)
        (wt / ".ai/tasks").mkdir(parents=True)
        (wt / ".ai/artifacts").mkdir()
        (wt / ".ai/artifacts/t.log").write_text("ok")
        (wt / ".ai/tasks/8.json").write_text(json.dumps(dict(self.good, task_id=8, worktree=str(wt))))
        result = self.command("handover", "codex", "8", cwd=wt / "docs")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(all((wt / f).is_file() for f in data["files"]))
        self.assertIn("M docs/guide.md", (wt / data["files"][0]).read_text(encoding="utf-8"))

    def test_handover_respects_the_claim(self):
        self.handover_fixture()
        branch = subprocess.check_output(["git", "branch", "--show-current"], cwd=self.root, text=True).strip()
        claim = dict(issue=7, agent="codex", worktree=str(self.root), branch=branch)
        def claimed(**change):
            self.put({".ai/claims/active.json": json.dumps({"7": dict(claim, **change)})})
            return self.command("handover", "codex", "7")
        self.assertEqual(claimed().returncode, 0)
        for change in (dict(agent="claude"), dict(branch="other"), dict(worktree=str(self.peer)), dict(issue=8)):
            self.assertIn("differs from the claim", claimed(**change).stderr, change)

    def test_checkpoint_invalid_paths(self):
        (self.root / ".git/info/exclude").write_text("/.ai/tasks/\n")
        source, target = self.note_packet(self.root)
        data = json.loads(source.read_bytes())
        for path in (".", "//invalid.example/share"):
            source.write_text(json.dumps(dict(data, worktree=path)))
            self.assertNotEqual(self.command("checkpoint", "codex", "7").returncode, 0)
        source.write_text(json.dumps(data))
        os.link(source, source.with_name("linked.json"))
        self.assertNotEqual(self.command("checkpoint", "codex", "7").returncode, 0)
        self.assertFalse(target.exists())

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

    def test_stage_question_and_chat_are_recorded_for_the_dashboard(self):
        chat, window = "0f" * 4 + "-0000-4000-8000-" + "a" * 12, "local_" + "0f" * 4 + "-0000-4000-8000-" + "b" * 12

        def run(*args, **env):
            clean = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_CODE_", "CODEX_", "ANTIGRAVITY_"))}
            return subprocess.run([sys.executable, self.script, *args], cwd=self.root, capture_output=True, text=True, encoding="utf-8", env={**clean, **env})

        def record():
            return json.loads(run("list").stdout)["7"]
        spec = self.base / "spec.json"
        spec.write_text(json.dumps([self.entry("claude", 7, "docs")]))
        self.assertEqual(run("reserve", "claude", spec).returncode, 0)
        self.assertFalse({"chat", "stage", "ask"} & set(record()), "nothing is invented")
        r = run("update", "claude", "7", "--stage", "test", "--ask", " Merge\n it? ", CLAUDE_CODE_SESSION_ID=chat, CLAUDE_CODE_HOST_SESSION_ID=window)
        self.assertEqual(r.returncode, 0, r.stderr)
        first = record()
        self.assertEqual((first["stage"], first["ask"]["text"], first["chat"]), ("test", "Merge it?", dict(app="claude", id=chat, window=window)))
        self.assertEqual(run("update", "claude", "7", "--stage", "test").returncode, 0)
        self.assertEqual((record()["stage_at"], record()["chat"]), (first["stage_at"], first["chat"]), "the same stage keeps its start")
        self.assertEqual(run("update", "claude", "7", "--answered", CODEX_THREAD_ID=chat, CLAUDE_CODE_SESSION_ID="../x").returncode, 0)
        self.assertNotIn("ask", record())
        self.assertEqual(record()["chat"], dict(app="codex", id=chat))
        # agy started from a Claude terminal inherits Claude's variables; the inner session is the one that runs the command
        self.assertEqual(run("update", "claude", "7", "--stage", "test", ANTIGRAVITY_ROOT_CONVERSATION_ID=chat, CLAUDE_CODE_SESSION_ID=chat).returncode, 0)
        self.assertEqual(record()["chat"], dict(app="antigravity", id=chat))
        for bad in (("--stage", "done"), ("--ask", " "), ("--ask", "x" * 301), ("--ask", "x", "--answered")):
            self.assertNotEqual(run("update", "claude", "7", *bad).returncode, 0)
        self.assertEqual(run("transfer", "claude", "7", "--to", "codex", "--human-authorized").returncode, 0)
        self.assertNotIn("chat", record())

    def test_workspace_identity_shared_by_branches_and_worktrees(self):
        primary = self.workspace("ci", "verify")
        peer = self.workspace("ci", "verify", cwd=self.peer)
        self.assertEqual(primary, peer)
        self.git("switch", "-c", "identity-check")
        self.assertEqual(self.workspace("ci", "verify"), primary)
        self.assertEqual(Path(primary["path"]).parent.parent.name, primary["project_id"])
        self.assertTrue(primary["project_id"].startswith("primary-"))

    def test_workspace_names_collide_safely_and_cleanup_cannot_cross_projects(self):
        same_name = self.base / "foreign" / self.root.name
        same_name.parent.mkdir()
        subprocess.run(["git", "clone", "-q", "--local", str(self.root), str(same_name)], check=True)
        subprocess.run(["git", "-C", str(same_name), "config", "crewkit.workspace", str(self.base / "workspace")],
                       check=True)
        foreign = self.workspace("worktrees", "other", cwd=same_name)
        self.assertNotEqual(foreign["project_id"], self.workspace("worktrees")["project_id"])
        wt, _ = self.finish("codex", 33, "cross-project")
        target = Path(foreign["path"])
        target.mkdir(parents=True)
        self.git("worktree", "move", str(wt), str(target.parent / "moved"))
        moved = target.parent / "moved"
        # Even with a registry entry pointing at the moved and registered checkout, cleanup must refuse it.
        registry = self.root / ".ai/claims/active.json"
        records = json.loads(registry.read_bytes())
        records["33"]["worktree"] = str(moved)
        registry.write_text(json.dumps(records))
        refused = self.command("cleanup", "codex", "33", "--automatic", "--apply")
        self.assertNotEqual(refused.returncode, 0)
        self.assertTrue(moved.exists())

    def test_workspace_default_and_invalid_root(self):
        self.git("config", "--unset", "crewkit.workspace")
        result = self.workspace("clones", "baseline")
        expected = Path(tempfile.gettempdir()).resolve() / "crewkit-workspaces"
        self.assertTrue(Path(result["path"]).is_relative_to(expected))
        self.assertFalse(Path(result["path"]).exists())
        for unsafe in ("relative", Path(self.root.anchor).as_posix(), str(self.root / "inside")):
            self.git("config", "crewkit.workspace", unsafe)
            self.assertNotEqual(self.command("workspace", "temp", "example", "--create").returncode, 0)

    def test_workspace_concurrent_allocation_and_real_clone(self):
        args = [sys.executable, self.script, "workspace", "clones", "paired", "--create"]
        a = subprocess.Popen(args, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        b = subprocess.Popen(args, cwd=self.peer, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for process in (a, b):
            process.communicate(timeout=15)
        self.assertEqual(sorted([a.returncode, b.returncode]), [0, 1])
        target = Path(self.workspace("clones", "paired")["path"])
        subprocess.run(["git", "clone", "-q", "--local", str(self.root), str(target)], check=True)
        self.assertTrue((target / ".git").is_dir())
        self.assertFalse((self.root / ".ai/claims/active.json").exists())
        self.assertNotEqual(self.command("workspace", "temp", "..", "--create").returncode, 0)

    def test_workspace_rejects_reservation_outside_namespace(self):
        spec = self.base / "outside.json"
        spec.write_text(json.dumps([{"issue": 34, "scopes": ["docs"], "worktree": str(self.base / "wrong")}]))
        result = self.command("reserve", "codex", spec)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("designated task path", result.stderr)
        self.assertFalse((self.base / "wrong").exists())

    def test_workspace_worktree_refuses_existing_destination_and_legacy_creation(self):
        spec = self.base / "workspace-spec.json"
        spec.write_text(json.dumps([self.entry("codex", 35, "docs")]))
        self.assertEqual(self.command("reserve", "codex", spec).returncode, 0)
        registry = self.root / ".ai/claims/active.json"
        records = json.loads(registry.read_bytes())
        target = Path(records["35"]["worktree"])
        target.mkdir(parents=True)
        result = self.command("worktree", "codex", "35")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already exists", result.stderr)
        self.assertFalse((target / ".git").exists())
        records["35"].pop("project_workspace")
        outside = self.base / "legacy-missing"
        records["35"]["worktree"] = str(outside)
        registry.write_text(json.dumps(records))
        result = self.command("worktree", "codex", "35")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Legacy reservation", result.stderr)
        self.assertFalse(outside.exists())

    def test_list_does_not_create_registry_and_invalid_state_fails_closed(self):
        for cwd in (self.root, self.peer):
            result = self.command("list", "--verify", cwd=cwd)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {})
        directory = self.root / ".ai/claims"
        self.assertFalse(directory.exists())
        directory.mkdir()
        (directory / "active.json").write_text("{")
        result = self.command("list")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout.strip())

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
        wt = Path(json.loads(self.command("list").stdout)["1"]["worktree"])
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
        self.reply.write_text(json.dumps(dict(state="MERGED" if merged else "OPEN", headRefName=record["branch"], headRefOid=tip, baseRefName="develop")))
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

    def test_automatic_cleanup_removes_integrated_owned_worktree(self):
        wt, record = self.finish("codex", 24, "auto-scratch")
        plan = self.command("cleanup", "codex", "24", "--automatic")
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.assertTrue(wt.exists())
        done = self.command("cleanup", "codex", "24", "--automatic", "--apply")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(wt.exists())
        self.assertNotIn(record["branch"], self.branches())
        self.assertNotIn("24", json.loads(self.command("list").stdout))

    def test_automatic_cleanup_protects_unrecorded_and_outside_worktrees(self):
        old, _ = self.finish("codex", 25, "historical")
        registry = self.root / ".ai/claims/active.json"
        records = json.loads(registry.read_bytes())
        records["25"].pop("temporary_workspace")
        registry.write_text(json.dumps(records))
        refused = self.command("cleanup", "codex", "25", "--automatic", "--apply")
        self.assertNotEqual(refused.returncode, 0)
        wt, _ = self.finish("codex", 26, "changed-workspace")
        self.git("config", "--local", "crewkit.workspace", str(self.base / "other-root"))
        for issue,path in [(25,old),(26,wt)]:
            plan = self.command("cleanup", "codex", str(issue), "--automatic", "--apply")
            self.assertNotEqual(plan.returncode, 0)
            self.assertTrue(path.exists())

    def test_automatic_cleanup_preserves_unintegrated_tip_and_local_files(self):
        wt, record = self.finish("codex", 27, "verify-branch", commit=True)
        args = ("cleanup", "codex", "27", "--automatic", "--apply")
        refused = self.command(*args)
        self.assertIn("reachable", refused.stderr)
        self.assertTrue(wt.exists())
        self.git("update-ref", "refs/remotes/origin/develop", record["branch"])
        (wt / "valuable.local").write_text("keep")
        refused = self.command(*args)
        self.assertIn("ignored local files", refused.stderr)
        self.assertTrue((wt / "valuable.local").exists())
        self.assertNotEqual(self.command(*args, "--discard-ignored").returncode, 0)
        self.assertNotEqual(self.command(*args, "--force-branch").returncode, 0)

    def test_automatic_cleanup_refuses_link_inside_worktree(self):
        wt, _ = self.finish("codex", 28, "linked-content")
        target = self.base / "protected"
        target.mkdir()
        (target / "valuable.txt").write_text("keep")
        link = wt / "bin"
        try:
            if os.name == "nt":
                result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                                        capture_output=True)
                if result.returncode:
                    self.skipTest("directory junction unavailable")
            else:
                link.symlink_to(target, target_is_directory=True)
            result = self.command("cleanup", "codex", "28", "--automatic", "--apply")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("reparse points", result.stderr)
            self.assertTrue((target / "valuable.txt").exists())
            self.assertTrue(wt.exists())
        finally:
            if link.exists():
                if os.name == "nt":
                    link.rmdir()
                else:
                    link.unlink()

    def test_automatic_cleanup_preserves_ignored_build_evidence(self):
        wt, _ = self.finish("codex", 29, "hidden-evidence")
        (wt / "bin").mkdir()
        evidence = wt / "bin/validation.log"
        evidence.write_text("verification to preserve")
        result = self.command("cleanup", "codex", "29", "--automatic", "--apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ignored local files", result.stderr)
        self.assertTrue(evidence.exists())

    def test_automatic_cleanup_refuses_hidden_index_entries(self):
        wt, task = self.finish("codex", 30, "hidden-index", commit=True)
        self.git("update-ref", "refs/remotes/origin/develop", task["branch"])
        subprocess.run(["git", "-C", str(wt), "update-index", "--assume-unchanged", "work.txt"], check=True)
        (wt / "work.txt").write_text("private change")
        result = self.command("cleanup", "codex", "30", "--automatic", "--apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("hidden index", result.stderr)
        self.assertEqual((wt / "work.txt").read_text(), "private change")

    def test_automatic_cleanup_preserves_detached_reflog_commits(self):
        wt, task = self.finish("codex", 31, "detached-history")
        def in_worktree(*args):
            subprocess.run(["git", "-C", str(wt), *args], check=True, capture_output=True)
        in_worktree("switch", "--detach")
        in_worktree("-c", "user.name=Test", "-c", "user.email=t@e.invalid",
                    "commit", "--allow-empty", "-m", "retained only by worktree reflog")
        in_worktree("switch", task["branch"])
        result = self.command("cleanup", "codex", "31", "--automatic", "--apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Worktree history", result.stderr)
        self.assertTrue(wt.exists())

    def test_automatic_cleanup_refuses_unfinished_git_operation(self):
        wt, _ = self.finish("codex", 32, "unfinished-merge")
        def in_worktree(*args):
            return subprocess.check_output(["git", "-C", str(wt), *args], text=True).strip()
        head = in_worktree("rev-parse", "HEAD")
        metadata = Path(in_worktree("rev-parse", "--absolute-git-dir"))
        marker = metadata / "MERGE_HEAD"
        marker.write_text(head + "\n")
        result = self.command("cleanup", "codex", "32", "--automatic", "--apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unfinished Git operation", result.stderr)
        self.assertTrue(marker.exists())
        self.assertTrue(wt.exists())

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
        self.reply.write_text(json.dumps(dict(state="MERGED", headRefName=record["branch"], headRefOid="0" * 40, baseRefName="develop")))
        self.assertNotEqual(self.command("cleanup", "codex", "6", "--apply").returncode, 0)
        self.assertTrue(wt.exists() and record["branch"] in self.branches())

    def test_cleanup_protects_ignored_local_files(self):
        wt, record = self.finish("codex", 10, "d10")
        (wt / "obj").mkdir()
        (wt / "obj/build.dll").write_text("regenerable")
        (wt / "settings.local").write_text("machine-local data")
        plan = self.command("cleanup", "codex", "10", "--apply")
        self.assertNotEqual(plan.returncode, 0)
        self.assertIn("settings.local", plan.stdout)
        self.assertEqual(json.loads(plan.stdout)["ignored_files"], ["settings.local"])      # build output is not a reason to refuse
        self.assertIn("--discard-ignored", plan.stderr)
        self.assertTrue((wt / "settings.local").exists() and record["branch"] in self.branches())
        self.assertIn("10", json.loads(self.command("list").stdout))
        done = self.command("cleanup", "codex", "10", "--apply", "--discard-ignored")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(wt.exists())
        self.assertNotIn("10", json.loads(self.command("list").stdout))

    def test_cleanup_ignores_only_regenerable_build_output(self):
        wt, record = self.finish("codex", 11, "d11")
        for name in ("obj", "bin", "node_modules"):
            (wt / name).mkdir()
            (wt / name / "x").write_text("x")
        (self.root / ".git/info/exclude").write_text("*.local\nobj/\nbin/\nnode_modules/\n")
        plan = self.command("cleanup", "codex", "11")
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.assertEqual(json.loads(plan.stdout)["ignored_files"], [])

    def test_build_directories_do_not_hide_secrets(self):
        wt, record = self.finish("codex", 12, "d12")
        (self.root / ".git/info/exclude").write_text("*.local\nobj/\nbin/\ndist/\nnode_modules/\n*.env\n")
        secrets = ["dist/credentials.env", "node_modules/pkg/.env", "bin/appsettings.Production.json", "obj/deep/key.pem",
                   "bin/.env.production", "node_modules/pkg/id_rsa", "dist/.env.js", "dist/credentials/token.txt",
                   "bin/credentials.xml", "bin/secrets/prod.conf", "dist/secrets.ts", "node_modules/pkg/secrets/prod.json"]
        for name in secrets + ["node_modules/.ssh/known", "bin/Release/Api.dll", "__pycache__/tokenize.cpython-312.pyc",
                               "bin/Microsoft.Extensions.Configuration.UserSecrets.dll", "node_modules/pkg/.env.example",
                               "node_modules/pkg/lib/secret-helper.js", "node_modules/aws/lib/credentials/index.js"]:
            (wt / name).parent.mkdir(parents=True, exist_ok=True)
            (wt / name).write_text("x")
        (wt / "src/bin").mkdir(parents=True)
        (wt / "src/bin/app.local").write_text("local")
        (wt / "my notes.local").write_text("spaces")
        plan = json.loads(self.command("cleanup", "codex", "12").stdout)
        self.assertEqual(sorted(plan["ignored_files"]), sorted(secrets + [
            "node_modules/.ssh/", "src/", "my notes.local"]))   # git collapses a directory that holds only ignored files
        self.assertTrue(plan["problems"])

    def test_a_build_copy_of_a_tracked_file_is_not_a_secret(self):
        wt, record = self.finish("codex", 14, "d14")
        (self.root / ".git/info/exclude").write_text("bin/\n")
        (wt / "appsettings.Development.json").write_text("{}")
        subprocess.run(["git", "-C", str(wt), "add", "appsettings.Development.json"], check=True)
        subprocess.run(["git", "-C", str(wt), "-c", "user.name=T", "-c", "user.email=t@e.invalid", "commit", "-qm", "settings"], check=True)
        tip = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
        self.reply.write_text(json.dumps(dict(state="MERGED", headRefName=record["branch"], headRefOid=tip, baseRefName="develop")))
        (wt / "bin").mkdir()
        (wt / "bin/appsettings.Development.json").write_text("{}")
        plan = self.command("cleanup", "codex", "14")
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.assertEqual(json.loads(plan.stdout)["ignored_files"], [])

    def test_a_different_file_with_a_tracked_name_is_reported(self):
        wt, record = self.finish("codex", 16, "d16")
        (self.root / ".git/info/exclude").write_text("bin/\n")
        (wt / "appsettings.Production.json").write_text('{"tracked": true}')
        subprocess.run(["git", "-C", str(wt), "add", "appsettings.Production.json"], check=True)
        subprocess.run(["git", "-C", str(wt), "-c", "user.name=T", "-c", "user.email=t@e.invalid", "commit", "-qm", "settings"], check=True)
        tip = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
        self.reply.write_text(json.dumps(dict(state="MERGED", headRefName=record["branch"], headRefOid=tip, baseRefName="develop")))
        (wt / "bin").mkdir()
        (wt / "bin/appsettings.Production.json").write_text('{"password": "real"}')
        plan = json.loads(self.command("cleanup", "codex", "16").stdout)
        self.assertEqual(plan["ignored_files"], ["bin/appsettings.Production.json"])

    def test_merge_verification_needs_repository_and_base(self):
        wt, record = self.finish("codex", 15, "d15")
        (self.root / ".ai/project.json").write_text(json.dumps({"base": "origin/develop"}))
        for command in (("cleanup", "codex", "15"), ("release", "codex", "15")):
            result = self.command(*command)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("repository and the base branch", result.stderr)

    def test_cleanup_requires_the_project_base_branch(self):
        wt, record = self.finish("codex", 13, "d13")
        self.reply.write_text(json.dumps(dict(state="MERGED", headRefName=record["branch"], headRefOid=subprocess.check_output(
            ["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip(), baseRefName="scratch")))
        result = self.command("cleanup", "codex", "13", "--apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(wt.exists() and record["branch"] in self.branches())
        self.assertNotEqual(self.command("release", "codex", "13").returncode, 0)

    # Handoff, adopted worktrees, verified Git state and .ai scopes.
    def adopt(self, issue, branch, name=None, scope="docs"):
        """A worktree that already exists on a branch of its own, as a legacy installation or another tool leaves it."""
        wt = self.base / (name or f"legacy-{issue}")
        self.git("worktree", "add", "-q", "-b", branch, str(wt), "HEAD")
        return wt

    def reserve_existing(self, agent, issue, wt, scope="docs"):
        spec = self.base / f"existing-{agent}-{issue}.json"
        spec.write_text(json.dumps([dict(issue=issue, worktree=str(wt), scopes=[scope], existing=True)]))
        return self.command("reserve", agent, spec)

    def records(self):
        return json.loads(self.command("list").stdout)

    def transfer(self, owner, issue, to, *extra):
        return self.command("transfer", owner, str(issue), "--to", to, "--quiet-seconds", "0", *extra)

    def test_transfer_keeps_issue_branch_worktree_and_scopes(self):
        wt = self.adopt(146, "ai/codex/issue-146")
        self.assertEqual(self.reserve_existing("codex", 146, wt, "docs/a").returncode, 0)
        before = self.records()["146"]
        self.assertEqual(before["branch"], "ai/codex/issue-146")
        self.assertNotEqual(self.transfer("codex", 146, "claude").returncode, 0)     # needs the human
        self.assertEqual(self.records()["146"]["agent"], "codex")
        done = self.transfer("codex", 146, "claude", "--human-authorized", "--reason", "codex limit reached")
        self.assertEqual(done.returncode, 0, done.stderr)
        after = self.records()["146"]
        for key in ("issue", "branch", "worktree", "scopes", "status", "reserved_at"):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(after["agent"], "claude")
        self.assertEqual(after["transfers"][0]["from"], "codex")
        self.assertEqual(after["transfers"][0]["to"], "claude")
        self.assertEqual(after["transfers"][0]["reason"], "codex limit reached")
        self.assertTrue(wt.exists())
        self.assertEqual(subprocess.check_output(["git", "-C", str(wt), "branch", "--show-current"], text=True).strip(), "ai/codex/issue-146")
        for old in (("update", "codex", "146", "--status", "BLOCKED"), ("update", "codex", "146", "--add-scope", "docs/b"),
                    ("release", "codex", "146", "--human-authorized"), ("worktree", "codex", "146"), ("cleanup", "codex", "146")):
            self.assertNotEqual(self.command(*old).returncode, 0, old)          # the previous owner is out
        self.assertEqual(self.command("update", "claude", "146", "--status", "IN_PROGRESS").returncode, 0)
        self.assertNotEqual(self.transfer("codex", 146, "other", "--human-authorized").returncode, 0)   # stale owner

    def test_transfer_then_release_and_cleanup_with_the_original_branch(self):
        wt = self.adopt(146, "ai/codex/issue-146")
        self.assertEqual(self.reserve_existing("codex", 146, wt).returncode, 0)
        (wt / "work.txt").write_text("x")
        subprocess.run(["git", "-C", str(wt), "add", "work.txt"], check=True)
        subprocess.run(["git", "-C", str(wt), "-c", "user.name=T", "-c", "user.email=t@e.invalid", "commit", "-qm", "work"], check=True)
        self.assertEqual(self.transfer("codex", 146, "claude", "--human-authorized").returncode, 0)
        tip = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
        self.reply.write_text(json.dumps(dict(state="MERGED", headRefName="ai/codex/issue-146", headRefOid=tip, baseRefName="develop")))
        self.assertEqual(self.command("update", "claude", "146", "--pr", "9", "--status", "COMPLETED").returncode, 0)
        done = self.command("cleanup", "claude", "146", "--apply", "--force-branch")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(wt.exists())
        self.assertNotIn("ai/codex/issue-146", self.branches())
        self.assertNotIn("146", self.records())

    def test_transfer_release_after_merge_needs_no_human(self):
        wt = self.adopt(147, "ai/codex/issue-147")
        self.assertEqual(self.reserve_existing("codex", 147, wt).returncode, 0)
        self.assertEqual(self.transfer("codex", 147, "claude", "--human-authorized").returncode, 0)
        tip = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
        self.reply.write_text(json.dumps(dict(state="MERGED", headRefName="ai/codex/issue-147", headRefOid=tip, baseRefName="develop")))
        self.command("update", "claude", "147", "--pr", "9", "--status", "COMPLETED")
        self.assertEqual(self.command("release", "claude", "147").returncode, 0)

    def test_transfer_refuses_recent_activity_and_a_git_lock(self):
        wt = self.adopt(148, "ai/codex/issue-148")
        self.assertEqual(self.reserve_existing("codex", 148, wt).returncode, 0)
        (wt / "edit.txt").write_text("just written")
        busy = self.command("transfer", "codex", "148", "--to", "claude", "--human-authorized")      # default quiet period
        self.assertNotEqual(busy.returncode, 0)
        self.assertIn("still be writing", busy.stderr)
        self.assertEqual(self.records()["148"]["agent"], "codex")
        os.utime(wt / "edit.txt", (1, 1))
        gitdir = Path(subprocess.check_output(["git", "-C", str(wt), "rev-parse", "--absolute-git-dir"], text=True).strip())
        for name in ("index", "HEAD", "logs/HEAD"):
            if (gitdir / name).exists():
                os.utime(gitdir / name, (1, 1))
        self.assertEqual(self.command("transfer", "codex", "148", "--to", "claude", "--human-authorized").returncode, 0)
        wt2 = self.adopt(149, "ai/codex/issue-149")
        self.assertEqual(self.reserve_existing("codex", 149, wt2, "zdocs").returncode, 0)
        gitdir2 = Path(subprocess.check_output(["git", "-C", str(wt2), "rev-parse", "--absolute-git-dir"], text=True).strip())
        (gitdir2 / "index.lock").write_text("")
        locked = self.transfer("codex", 149, "claude", "--human-authorized")
        self.assertNotEqual(locked.returncode, 0)
        self.assertIn("index.lock", locked.stderr)

    def test_transfer_refuses_a_worktree_on_another_branch_or_a_missing_owner(self):
        wt = self.adopt(150, "ai/codex/issue-150")
        self.assertEqual(self.reserve_existing("codex", 150, wt).returncode, 0)
        subprocess.run(["git", "-C", str(wt), "switch", "-q", "-c", "elsewhere"], check=True)
        result = self.transfer("codex", 150, "claude", "--human-authorized")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("elsewhere", result.stderr)
        self.assertNotEqual(self.transfer("codex", 999, "claude", "--human-authorized").returncode, 0)
        self.assertNotEqual(self.transfer("codex", 150, "codex", "--human-authorized").returncode, 0)
        self.assertNotEqual(self.transfer("codex", 150, "Bad Name", "--human-authorized").returncode, 0)

    def test_concurrent_transfers_have_one_winner(self):
        wt = self.adopt(151, "ai/codex/issue-151")
        self.assertEqual(self.reserve_existing("codex", 151, wt).returncode, 0)
        workers = [subprocess.Popen([sys.executable, self.script, "transfer", "codex", "151", "--to", target, "--human-authorized",
                                     "--quiet-seconds", "0"], cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                   for target, cwd in (("claude", self.root), ("gemini", self.peer))]
        for worker in workers:
            worker.communicate(timeout=20)
        self.assertEqual(sorted(w.returncode for w in workers), [0, 1])
        record = self.records()["151"]
        self.assertIn(record["agent"], ("claude", "gemini"))
        self.assertEqual(len(record["transfers"]), 1)

    def test_interrupted_transfer_recovery(self):
        wt = self.adopt(152, "ai/codex/issue-152")
        self.assertEqual(self.reserve_existing("codex", 152, wt).returncode, 0)
        # A crash after the intent was logged and before the registry was replaced leaves the previous owner in charge.
        code = ("import coord; d=coord.Path('../claims'); coord.audit(d, event='transfer-begin', issue=152, **{'from': 'codex', 'to': 'claude'});"
                "import os; os._exit(9)")
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=self.script.parent).returncode, 9)
        self.assertEqual(self.records()["152"]["agent"], "codex")
        self.assertNotEqual(self.command("update", "claude", "152", "--status", "IN_PROGRESS").returncode, 0)
        self.assertEqual(self.transfer("codex", 152, "claude", "--human-authorized").returncode, 0)
        lines = [json.loads(x) for x in (self.root / ".ai/claims/audit.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([x["event"] for x in lines], ["transfer-begin", "transfer-begin", "transfer-done"])
        # The record inside the registry is authoritative even when the closing audit line was lost.
        (self.root / ".ai/claims/audit.jsonl").write_text("")
        self.assertEqual(self.records()["152"]["transfers"][0]["to"], "claude")
        self.assertEqual(self.command("update", "claude", "152", "--status", "IN_PROGRESS").returncode, 0)

    def test_legacy_record_without_new_fields_transfers(self):
        wt = self.adopt(153, "ai/codex/issue-153")
        legacy = dict(issue=153, agent="codex", status="IN_PROGRESS", reserved_at="2026-12-12T18:02:47+00:00",
                      branch="ai/codex/issue-153", worktree=str(wt), scopes=["docs"], pr=None)
        (self.root / ".ai/claims").mkdir(parents=True, exist_ok=True)
        (self.root / ".ai/claims/active.json").write_text(json.dumps({"153": legacy}))
        self.assertEqual(self.transfer("codex", 153, "claude", "--human-authorized").returncode, 0)
        self.assertEqual(self.records()["153"]["agent"], "claude")
        self.assertEqual(self.records()["153"]["status"], "IN_PROGRESS")

    def test_adopting_an_existing_worktree_is_verified(self):
        wt = self.adopt(154, "ai/codex/issue-154")
        (wt / "dirty.txt").write_text("unfinished")
        done = self.reserve_existing("codex", 154, wt)
        self.assertEqual(done.returncode, 0, done.stderr)
        record = self.records()["154"]
        self.assertEqual((record["branch"], record["worktree"]), ("ai/codex/issue-154", str(wt.resolve())))
        self.assertTrue(record["adopted"])
        self.assertEqual(self.command("worktree", "codex", "154").returncode, 0)     # nothing to create, the checkout is verified
        self.assertTrue((wt / "dirty.txt").exists())
        self.assertNotEqual(self.reserve_existing("claude", 155, wt, "docs2").returncode, 0)          # same worktree twice
        self.assertNotEqual(self.reserve_existing("claude", 155, self.base / "missing", "docs2").returncode, 0)
        self.assertIn("not a linked worktree", self.reserve_existing("claude", 155, self.root, "docs2").stderr)    # the primary checkout
        self.assertIn("own task branch", self.reserve_existing("claude", 155, self.peer, "docs2").stderr)         # detached
        outside = self.base / "outside"
        subprocess.run(["git", "init", "-q", str(outside)], check=True)
        self.assertNotEqual(self.reserve_existing("claude", 155, outside, "docs2").returncode, 0)     # another repository
        subprocess.run(["git", "-C", str(wt), "switch", "-q", "--detach"], check=True)        # frees the branch for a second checkout
        twin = self.base / "twin"
        self.git("worktree", "add", "-q", str(twin), "ai/codex/issue-154")
        clash = self.reserve_existing("claude", 155, twin, "docs2")
        self.assertNotEqual(clash.returncode, 0)
        self.assertIn("already claims this worktree or branch", clash.stderr)
        subprocess.run(["git", "-C", str(wt), "switch", "-q", "ai/codex/issue-154"], capture_output=True)
        self.assertNotEqual(self.reserve_existing("claude", 156, self.adopt(156, "ai/claude/issue-156"), "docs/a").returncode, 0)   # scope conflict
        self.assertEqual(sorted(self.records()), ["154"])

    def test_review_findings(self):
        # non-ASCII path
        wt = self.adopt(170, "ai/codex/issue-170", name="\u0434\u0435\u043d\u0438\u0441-wt")
        self.assertEqual(self.reserve_existing("codex", 170, wt, "u170").returncode, 0)
        self.assertEqual(self.transfer("codex", 170, "claude", "--human-authorized").returncode, 0)
        self.assertEqual(json.loads(self.command("list", "--verify").stdout)["170"]["git"]["branch_matches"], True)
        # a plain directory that is not a worktree, and a worktree that does not exist yet
        plain = self.base / "plain"
        plain.mkdir()
        legacy = dict(issue=171, agent="codex", status="CLAIMED", reserved_at="x", branch="ai/codex/issue-171", worktree=str(plain), scopes=["u171"], pr=None)
        missing = dict(issue=172, agent="codex", status="CLAIMED", reserved_at="x", branch="ai/codex/issue-172", worktree=str(self.base / "nowhere"), scopes=["u172"], pr=None)
        records = self.records()
        records.update({"171": legacy, "172": missing})
        (self.root / ".ai/claims/active.json").write_text(json.dumps(records))
        refused = self.transfer("codex", 171, "claude", "--human-authorized")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("not a registered worktree", refused.stderr)
        self.assertEqual(self.transfer("codex", 172, "claude", "--human-authorized").returncode, 0)
        self.assertEqual(self.records()["172"]["transfers"][0]["verified"], False)
        # base and long-lived branches are never task branches
        self.assertIn("own task branch", self.reserve_existing("codex", 173, self.adopt(173, "main"), "u173").stderr)
        w, rec = self.finish("claude", 174, "u174x")
        subprocess.run(["git", "-C", str(w), "switch", "-q", "-c", "develop"], check=True)
        result = self.command("update", "claude", "174", "--sync-branch")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("long-lived", result.stderr)
        # input types
        spec = self.base / "types.json"
        spec.write_text(json.dumps([dict(issue=175, scopes=[1])]))
        result = self.command("reserve", "claude", spec)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)
        spec.write_text(json.dumps([dict(issue=175, scopes=["u175"], existing="true")]))
        self.assertIn("true or false", self.command("reserve", "claude", spec).stderr)

    def test_audit_is_one_line_per_event_and_failures_do_not_half_apply(self):
        wt = self.adopt(176, "ai/codex/issue-176")
        self.assertEqual(self.reserve_existing("codex", 176, wt, "u176").returncode, 0)
        reason = "x\u2028" + '{"event":"transfer-done","to":"mallory"}' + "\u0085" + "y" * 600
        done = self.command("transfer", "codex", "176", "--to", "claude", "--human-authorized", "--quiet-seconds", "-5", "--reason", reason)
        self.assertEqual(done.returncode, 0, done.stderr)          # a negative quiet period means none
        raw = (self.root / ".ai/claims/audit.jsonl").read_bytes().decode("ascii")
        self.assertEqual(len(raw.splitlines()), 2)
        self.assertEqual(len(raw.split("\n")) - 1, 2)
        lines = [json.loads(x) for x in raw.split("\n") if x]
        self.assertEqual([x["event"] for x in lines], ["transfer-begin", "transfer-done"])
        self.assertEqual(lines[1]["to"], "claude")
        self.assertEqual(len(lines[1]["reason"]), 500)
        self.assertEqual(lines[1]["authorized_by"], "flag")
        wt2 = self.adopt(177, "ai/codex/issue-177")
        self.assertEqual(self.reserve_existing("codex", 177, wt2, "u177").returncode, 0)
        (self.root / ".ai/claims/audit.jsonl").unlink()
        (self.root / ".ai/claims/audit.jsonl").mkdir()                     # the log cannot be written
        failed = self.transfer("codex", 177, "claude", "--human-authorized")
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.records()["177"]["agent"], "codex")         # nothing was applied

    def test_readers_and_writers_do_not_fail_each_other(self):
        self.assertEqual(self.reserve_existing("codex", 180, self.adopt(180, "ai/codex/issue-180"), "u180").returncode, 0)
        readers = [subprocess.Popen([sys.executable, "-c", "import subprocess,sys\nfor _ in range(25):\n"
                   f"    r=subprocess.run([sys.executable,{str(self.script)!r},'list'],capture_output=True,text=True)\n"
                   "    sys.exit(r.returncode) if r.returncode else None"], cwd=self.root) for _ in range(2)]
        for status in ("IN_PROGRESS", "BLOCKED", "IN_PROGRESS", "COMPLETED") * 6:
            self.assertEqual(self.command("update", "codex", "180", "--status", status).returncode, 0)
        for r in readers:
            self.assertEqual(r.wait(timeout=120), 0)

    def test_list_does_not_wait_for_the_registry_lock(self):
        (self.root / ".ai/claims").mkdir(exist_ok=True)
        holder = subprocess.Popen([sys.executable, "-c", "import coord,time; l=coord.locked(coord.Path('../claims')); l.__enter__(); print('held', flush=True); time.sleep(6)"],
                                  cwd=self.script.parent, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(holder.stdout.readline().strip(), "held")
            started = __import__("time").monotonic()
            self.assertEqual(self.command("list", "--verify").returncode, 0)
            self.assertLess(__import__("time").monotonic() - started, 4)
        finally:
            holder.kill()
            holder.wait()

    @unittest.skipUnless(os.name == "nt", "Windows paths are case insensitive")
    def test_windows_path_spelling_does_not_matter(self):
        wt = self.adopt(157, "ai/codex/issue-157")
        self.assertEqual(self.reserve_existing("codex", 157, Path(str(wt).lower().replace("\\", "/"))).returncode, 0)
        self.assertEqual(self.transfer("codex", 157, "claude", "--human-authorized").returncode, 0)
        self.assertNotEqual(self.reserve_existing("other", 158, Path(str(wt).upper()), "docs2").returncode, 0)

    def test_recorded_branch_is_checked_against_git(self):
        wt, record = self.finish("claude", 20, "docs20")
        subprocess.run(["git", "-C", str(wt), "switch", "-q", "-c", "ai/codex/issue-20"], check=True)    # Git stays on another branch
        listing = json.loads(self.command("list", "--verify").stdout)["20"]
        self.assertFalse(listing["git"]["branch_matches"])
        self.assertEqual(listing["git"]["branch"], "ai/codex/issue-20")
        self.assertNotIn("git", self.records()["20"])
        tip = subprocess.check_output(["git", "-C", str(wt), "rev-parse", "HEAD"], text=True).strip()
        self.reply.write_text(json.dumps(dict(state="MERGED", headRefName="ai/codex/issue-20", headRefOid=tip, baseRefName="develop")))
        result = self.command("cleanup", "claude", "20", "--apply")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ai/codex/issue-20", result.stderr)
        self.assertTrue(wt.exists())
        self.assertNotEqual(self.command("release", "claude", "20").returncode, 0)
        self.assertEqual(self.command("update", "claude", "20", "--sync-branch").returncode, 0)
        self.assertEqual(self.records()["20"]["branch"], "ai/codex/issue-20")
        self.assertEqual(self.command("cleanup", "claude", "20", "--apply", "--force-branch").returncode, 0)

    def test_sync_branch_refuses_a_branch_that_belongs_to_another_claim(self):
        wt, record = self.finish("claude", 21, "docs21")
        other, other_record = self.finish("codex", 22, "docs22")
        subprocess.run(["git", "-C", str(other), "switch", "-q", "--detach"], check=True)
        subprocess.run(["git", "-C", str(wt), "switch", "-q", "--detach"], check=True)
        self.assertNotEqual(self.command("update", "claude", "21", "--sync-branch").returncode, 0)      # detached
        subprocess.run(["git", "-C", str(wt), "switch", "-q", other_record["branch"]], capture_output=True)
        self.assertNotEqual(self.command("update", "claude", "21", "--sync-branch").returncode, 0)      # not its own

    def test_ai_scopes_for_infrastructure_maintenance(self):
        spec = self.base / "ai.json"
        for ok in (".ai/policies", ".AI/project/skills/a", ".ai\\project.json", ".agents/skills", ".claude/skills", "AGENTS.md"):
            spec.write_text(json.dumps([dict(issue=60, scopes=[ok])]))
            result = self.command("reserve", "claude", spec)
            self.assertEqual(result.returncode, 0, (ok, result.stderr))
            self.command("release", "claude", "60", "--human-authorized")
        for bad in (".ai", ".ai/", ".ai/claims", ".ai/claims/active.json", ".ai/tasks", ".ai/cache/x", ".ai/artifacts", ".git", ".git/hooks", "."):
            spec.write_text(json.dumps([dict(issue=61, scopes=[bad])]))
            self.assertNotEqual(self.command("reserve", "claude", spec).returncode, 0, bad)
        self.assertEqual(self.records(), {})

    def test_ai_scopes_conflict_like_any_other(self):
        first, second = self.base / "a.json", self.base / "b.json"
        first.write_text(json.dumps([dict(issue=62, scopes=[".ai/policies"])]))
        second.write_text(json.dumps([dict(issue=63, scopes=[".AI/Policies/routing.md"])]))
        self.assertEqual(self.command("reserve", "claude", first).returncode, 0)
        conflict = self.command("reserve", "codex", second)
        self.assertNotEqual(conflict.returncode, 0)
        self.assertIn("Scope conflict", conflict.stderr)
        second.write_text(json.dumps([dict(issue=63, scopes=[".ai/project/engineering.md"])]))
        self.assertEqual(self.command("reserve", "codex", second).returncode, 0)
        self.assertNotEqual(self.command("update", "codex", "63", "--add-scope", ".ai/policies/delivery.md").returncode, 0)
        self.assertNotEqual(self.command("update", "codex", "63", "--add-scope", ".ai").returncode, 0)

    # Reports between sessions
    GOOD = """# Backend finished
## Objective and scope
Add the cancellation endpoint for issue 12; scope backend/orders.
## Current state
Implemented on branch codex/a/issue-12, commit abc1234, tests green.
## Findings
Medium, high confidence: the refund call is not idempotent; evidence in tests/test_cancel.py.
## Evidence and tests
python -m unittest: 14 tests, OK. Reviewer found no High issues.
## Tools and verification
python: expected yes, available yes, used yes, executable; graphify: expected no, not used.
## Next actions
Open the PR and ask the user about the refund retry policy.
## Decisions requiring authorization
Retry policy for refunds.
"""

    def report(self, agent="backend", issue=12, title="Backend finished", text=None, to="first-mate", kind="completion", cwd=None):
        f = self.base / f"report-{abs(hash((agent, issue, title, text)))}.md"
        f.write_text(self.GOOD if text is None else text, encoding="utf-8")
        return self.command("report", "create", agent, "--file", str(f), "--title", title, "--issue", str(issue), "--to", to, "--kind", kind, cwd=cwd)

    def rid(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["id"]

    def rentry(self, rid):
        return json.loads(self.command("report", "show", rid).stdout)

    def test_report_must_carry_evidence_sections(self):
        self.assertNotEqual(self.report(text="# t\n## Objective and scope\nx\n").returncode, 0)
        result = self.report(text=self.GOOD.replace("python -m unittest: 14 tests, OK. Reviewer found no High issues.", "TBD"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Evidence and tests", result.stderr)
        self.assertEqual(json.loads(self.command("report", "list").stdout), [])
        self.assertIn("## Findings", self.command("report", "template").stdout)
        self.assertIn("## Tools and verification", self.command("report", "template").stdout)
        without = self.GOOD.replace("## Tools and verification\npython: expected yes, available yes, used yes, executable; graphify: expected no, not used.\n", "")
        result = self.report(text=without)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Tools and verification", result.stderr)

    def test_completion_replay_keeps_one_notice(self):
        rid = self.rid(self.report())
        notice = ('report', 'notify', 'backend', rid, '--via', 'session-message', '--ref', 'sent-once')
        self.assertEqual(self.command(*notice).returncode, 0)
        self.assertEqual(self.rid(self.report()), rid)
        self.assertEqual(self.command(*notice).returncode, 0)
        self.assertEqual(len(self.rentry(rid)['notifications']), 1)
        self.assertEqual(self.command(*notice, '--failed').returncode, 0)
        self.assertEqual(self.command(*notice).returncode, 0)
        self.assertTrue(self.rentry(rid)['notifications'][-1]['ok'])
        history = self.rentry(rid)['notifications']
        for args in [('read', 'first-mate', rid), ('decide', 'first-mate', rid, '--decision', 'done'),
                     ('process', 'first-mate', rid, '--route', 'complete'), ('ack', 'backend', rid)]:
            self.assertEqual(self.command('report', *args).returncode, 0)
        self.assertEqual(self.rid(self.report()), rid)
        self.assertEqual(self.rentry(rid)['notifications'], history)
        self.assertEqual(len(json.loads(self.command('report', 'list', '--all').stdout)), 1)

    def packet(self, verification, name="task-31", folder=None, **fields):
        path = (folder or self.root) / ".ai/tasks" / (name + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        record = json.loads(self.command("list").stdout)["31"]
        path.write_text(json.dumps(dict(dict(task_id=name, worktree=record["worktree"], verification=verification, skills=["none: test"]), **fields)), encoding="utf-8")
        return path

    def claimed(self):
        spec = self.base / "gate.json"
        spec.write_text(json.dumps([self.entry("backend", 31, "src/gate")]))
        self.assertEqual(self.command("reserve", "backend", spec).returncode, 0)
        evidence = self.root / ".ai/artifacts/31/tests.log"
        evidence.parent.mkdir(parents=True)
        evidence.write_text("Ran 3 tests OK")
        return ".ai/artifacts/31/tests.log"

    def complete(self, *extra):
        return self.command("update", "backend", "31", "--status", "COMPLETED", *extra)

    def test_a_packet_that_stopped_at_the_design_cannot_complete(self):
        log = self.claimed()
        self.packet([], stages={"design_decision": "approved"})
        before = self.command("list").stdout
        result = self.complete("--pr", "5")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("task-31.json", result.stderr)
        self.assertIn("verification is empty", result.stderr)
        self.assertEqual(self.command("list").stdout, before)
        refused = self.report("backend", 31)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("verification is empty", refused.stderr)
        self.assertEqual(json.loads(self.command("report", "list").stdout), [])
        # Work that is not finished is never held up.
        self.assertEqual(self.command("update", "backend", "31", "--status", "BLOCKED").returncode, 0)
        self.assertEqual(self.report("backend", 31, kind="blocked", title="Blocked").returncode, 0)
        self.packet([f"unit tests 3/3: {log}"])
        self.assertEqual(self.report("backend", 31).returncode, 0)
        result = self.complete()
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_a_check_counts_only_with_a_stored_result(self):
        log = self.claimed()
        (self.root / ".ai/artifacts/31/empty.log").write_text("")
        (self.root / "src").mkdir()
        (self.root / "src/a.test.ts").write_text("x")
        outside = self.base / "scratch.log"
        outside.write_text("352 passed")
        for entry in ("mutation check fails without the code", "tests: .ai/artifacts/31/gone.log", "tests: .ai/artifacts/31/empty.log",
                      "tests: .ai/artifacts/31", "tests: src/a.test.ts", f"tests: {outside}", "tests: .ai/artifacts/../../src/a.test.ts",
                      {"check": "tests", "result": "3 passed"}, 7, None, "bad .ai/artifacts/\x00 path",
                      "not run", {"check": "tests passed", "note": "not run on Linux"}, "tests: //host.invalid/share/x.log"):
            with self.subTest(entry=entry):
                self.packet([f"unit tests: {log}", entry])
                result = self.complete()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("no stored result", result.stderr)
                self.assertNotIn("unit tests", result.stderr)
        (self.root / ".ai/artifacts/31/run 2.log").write_text("OK")
        for entry in (f"tests:{log},other", f"tests: {log}:12", "tests: .ai/artifacts/31/run 2.log", f"tests: {log}".replace("/", "\\"),
                      {"check": "tests", "evidence": [log]}, {"check": "tests", "runs": [{"log": log}]}, f"tests ({log}).", f"tests: `{log}`", f"tests: {(self.root / log).as_posix()}", {"check": "tests", "evidence": log},
                      "not run: full Media suite, no shared code changed", {"check": "Media", "result": "Not run, unchanged"}):
            with self.subTest(entry=entry):
                self.packet([f"unit tests: {log}", entry])
                self.assertEqual(self.complete().returncode, 0)

    def test_a_skipped_check_starts_with_not_run_and_the_refusal_shows_how(self):
        log = self.claimed()
        self.packet([f"unit tests: {log}", "GitHub Actions: not run: no credits"])
        result = self.complete()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("'GitHub Actions: not run: no credits'", result.stderr)
        self.assertIn("starts with 'not run: REASON'", result.stderr)
        example = result.stderr.split("for example '")[1].split("'")[0]
        self.packet([f"unit tests: {log}", example])
        self.assertEqual(self.complete().returncode, 0)

    def test_missing_skills_are_noticed_and_never_refused(self):
        log = self.claimed()
        for skills in (None, [], "create-feature: loaded", ["create-feature"], ["outbox-pattern: not loaded"], ["outbox-pattern: not loaded: "],
                       ["none"], ["auth: loaded", 7], [{"auth": "loaded"}], ["auth: maybe"]):
            with self.subTest(skills=skills):
                self.packet([f"unit tests: {log}"], skills=skills)
                result = self.complete()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("does not record in skills", result.stderr)
                self.assertIn("task-31.json", result.stderr)
        for skills in (["none: only a typo"], ["create-feature: loaded", "outbox-pattern: not loaded: no event is published"], ["plugin:auth: loaded before design"]):
            with self.subTest(skills=skills):
                self.packet([f"unit tests: {log}"], skills=skills)
                result = self.complete()
                self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.packet([], skills=[])
        result = self.complete()                                            # both gaps are named at once
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not record in skills", result.stderr)
        self.assertIn("verification is empty", result.stderr)

    def test_the_packet_is_found_by_worktree_issue_or_name(self):
        log = self.claimed()
        for number, value in enumerate((str(self.base / "elsewhere"), "", ".", "bad \x00", "//host.invalid/share/x", 5)):
            self.packet([], name=f"other-{number}", worktree=value)         # packets of other tasks never matter
        (self.root / ".ai/tasks/other-nested.json").write_text("[" * 200_000)
        result = self.complete()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no task packet", result.stderr)
        for name, fields in (("31", {}), ("issue-31", {}), ("task-31", {}), ("reactions", {"issue": 31}), ("text", {"issue": "#31"})):
            with self.subTest(name=name):
                path = self.packet([], name=name, worktree=None, **fields)
                self.assertIn("verification is empty", self.complete().stderr)
                path.unlink()
        live = self.packet([], name="issue-31", worktree=None)
        for damaged, why in (("{", "readable"), ("[]", "readable"), ("[" * 200_000, "readable"), ('{"x": "' + "y" * 1_000_001 + '"}', "readable"),
                             ('{"verification": "all passed"}', "not a list")):
            live.write_text(damaged)
            result = self.complete()
            self.assertNotEqual(result.returncode, 0, damaged[:40])
            self.assertIn(why, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
        live.unlink()
        self.packet([f"tests: {log}"], name="31")
        live.mkdir()                                                        # a packet that cannot be read is never passed over
        self.assertIn("readable", self.complete().stderr)
        live.rmdir()
        (self.root / ".ai/tasks/31.json").unlink()
        # A session that works in the claim's worktree may keep its packet and results there.
        worktree = Path(json.loads(self.command("list").stdout)["31"]["worktree"])
        stored = worktree / log
        stored.parent.mkdir(parents=True)
        stored.write_text("ok")
        (self.root / log).unlink()
        self.packet([f"tests: {log}"], folder=worktree)
        result = self.complete()
        self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_the_packet_changed_last_is_the_live_one(self):
        log = self.claimed()
        old, live = self.packet([], name="benchmark-31"), self.packet([f"tests: {log}"], name="issue-31")
        os.utime(old, (1_000_000_000, 1_000_000_000))
        self.assertEqual(self.complete().returncode, 0)
        os.utime(live, (900_000_000, 900_000_000))
        result = self.complete()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("benchmark-31.json", result.stderr)

    def test_the_gate_leaves_replays_and_other_sessions_alone(self):
        log = self.claimed()
        self.packet([f"tests: {log}"])
        rid = self.rid(self.report("backend", 31))
        self.packet([])
        self.assertEqual(self.rid(self.report("backend", 31)), rid)          # the same report again is still the same report
        self.assertEqual(self.report("reviewer", 31, title="Review").returncode, 0)

    def test_report_lifecycle_distinguishes_every_state(self):
        rid = self.rid(self.report())
        stored = (self.root / ".ai/claims/reports" / (rid + ".md")).read_text(encoding="utf-8")
        self.assertEqual(stored, self.GOOD)
        self.assertEqual(self.rentry(rid)["notifications"], [])
        state = lambda: json.loads(self.command("report", "list", "--all").stdout)[0]["state"]
        self.assertEqual(state(), "created")
        self.assertEqual(self.command("report", "notify", "backend", rid, "--via", "session-message", "--ref", "m1", "--failed").returncode, 0)
        self.assertEqual(state(), "created")                          # a failed notification is not a delivery
        self.assertEqual(len(json.loads(self.command("report", "list", "--state", "pending").stdout)), 1)
        self.assertNotEqual(self.command("report", "notify", "intruder", rid, "--via", "x").returncode, 0)
        self.assertEqual(self.command("report", "notify", "backend", rid, "--via", "session-message", "--ref", "m2").returncode, 0)
        self.assertEqual(state(), "notified")                         # delivered is not read
        self.assertEqual(self.command("report", "notify", "backend", rid, "--via", "session-message", "--failed").returncode, 0)
        self.assertEqual(state(), "created")                          # a later failure correction wins over an earlier mistaken success
        self.assertEqual(self.command("report", "notify", "backend", rid, "--via", "session-message", "--ref", "m3").returncode, 0)
        self.assertEqual(state(), "notified")
        for early in (("decide", "first-mate", rid, "--decision", "go"), ("process", "first-mate", rid, "--duplicate-of", rid)):
            self.assertNotEqual(self.command("report", *early).returncode, 0)
        self.assertNotEqual(self.command("report", "read", "backend", rid).returncode, 0)        # not the addressee
        self.assertIn("Objective and scope", self.command("report", "read", "first-mate", rid).stdout)
        self.assertEqual(state(), "read")
        self.assertNotEqual(self.command("report", "process", "first-mate", rid).returncode, 0)  # no decision yet
        self.assertEqual(self.command("report", "decide", "first-mate", rid, "--decision", "Open the PR; ask the user about retries").returncode, 0)
        self.assertEqual(state(), "read")                             # a decision is not processing
        self.assertNotEqual(self.command("report", "ack", "backend", rid).returncode, 0)
        done = self.command("report", "process", "first-mate", rid, "--route", "backend session", "--needs-user")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(state(), "processed")
        self.assertNotEqual(self.command("report", "ack", "first-mate", rid).returncode, 0)     # only the source acknowledges
        blocked = self.command("report", "ack", "backend", rid)
        self.assertNotEqual(blocked.returncode, 0)                    # the user's decision is still open
        self.assertIn("only the user", blocked.stderr)
        self.assertEqual(json.loads(self.command("report", "overview", "--json").stdout)["open_user_decisions"], [rid])
        self.assertNotEqual(self.command("report", "decide", "first-mate", rid, "--decision", "late change").returncode, 0)   # processed: no more triage
        self.assertEqual(self.command("report", "decide", "first-mate", rid, "--decision", "User chose exponential retry", "--user-authorized").returncode, 0)
        self.assertEqual(json.loads(self.command("report", "overview", "--json").stdout)["open_user_decisions"], [])
        self.assertNotEqual(self.command("report", "process", "first-mate", rid).returncode, 0)  # not twice
        self.assertEqual(self.command("report", "ack", "backend", rid).returncode, 0)
        e = self.rentry(rid)
        self.assertEqual(state(), "acknowledged")
        self.assertEqual((e["read"]["by"], e["processed"]["by"], e["ack"]["by"], e["decisions"][0]["by"]), ("first-mate", "first-mate", "backend", "first-mate"))
        lines = [json.loads(x)["event"] for x in (self.root / ".ai/claims/audit.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(lines, ["report-created", "report-notified", "report-notified", "report-notified", "report-notified", "report-read", "report-decision", "report-processed", "report-decision", "report-acknowledged"])

    def test_changed_or_missing_report_text_is_never_processed(self):
        rid = self.rid(self.report())
        path = self.root / ".ai/claims/reports" / (rid + ".md")
        path.write_text(self.GOOD + "\nEdited later.\n", encoding="utf-8")
        self.assertIn("changed after it was created", self.command("report", "read", "first-mate", rid).stderr)
        path.unlink()
        self.assertNotEqual(self.command("report", "read", "first-mate", rid).returncode, 0)
        self.assertIn(rid, [x["id"] for x in json.loads(self.command("report", "list").stdout)])    # still listed, so it is noticed

    def test_duplicates_and_superseding(self):
        first = self.rid(self.report())
        again = json.loads(self.report().stdout)                       # identical retry, for example after a lost reply
        self.assertEqual((again["id"], again["duplicate"]), (first, True))
        self.assertEqual(len(json.loads(self.command("report", "list").stdout)), 1)
        newer = self.rid(self.report(text=self.GOOD + "\nUpdate: PR opened.\n"))                 # same session, issue and title
        self.assertNotEqual(newer, first)
        self.assertEqual(self.rentry(first)["superseded_by"], newer)
        self.assertEqual([x["id"] for x in json.loads(self.command("report", "list").stdout)], [newer])
        self.assertEqual(len(json.loads(self.command("report", "list", "--all").stdout)), 2)
        other = self.rid(self.report(agent="frontend", title="Frontend finished"))                 # another session on the same issue
        review = json.loads(self.command("report", "review", other).stdout)
        self.assertIn(newer, [x["id"] for x in review["other_reports_same_issue"]])
        self.assertEqual(review["identical_text"], [first])      # another session sent the same text
        self.assertEqual(self.command("report", "read", "first-mate", other).returncode, 0)
        self.command("report", "decide", "first-mate", other, "--decision", "Same work as the backend report")
        self.assertEqual(self.command("report", "process", "first-mate", other, "--duplicate-of", newer).returncode, 0)
        self.assertEqual(json.loads(self.command("report", "overview", "--json").stdout)["duplicates"], [other])
        self.assertNotEqual(self.command("report", "process", "first-mate", other, "--duplicate-of", "R-nope").returncode, 0)

    def test_lifecycle_cannot_be_shortcut(self):
        self.assertNotEqual(self.report(to="backend").returncode, 0)                 # a report to its own author
        first = self.rid(self.report())
        other = self.rid(self.report(agent="frontend", issue=13, title="Unrelated", text=self.GOOD + "\nOther.\n"))
        for who, rid in (("first-mate", first), ("first-mate", other)):
            self.command("report", "read", who, rid)
        self.assertNotEqual(self.command("report", "process", "first-mate", first, "--duplicate-of", first).returncode, 0)    # itself
        self.assertNotEqual(self.command("report", "process", "first-mate", first, "--duplicate-of", other).returncode, 0)    # unrelated report
        self.assertEqual(self.entry_state(first), "read")
        twin = self.rid(self.report(agent="frontend", issue=12, title="Twin", text=self.GOOD + "\nTwin.\n"))
        self.command("report", "read", "first-mate", twin)
        self.assertEqual(self.command("report", "process", "first-mate", twin, "--duplicate-of", first).returncode, 0)        # same issue
        self.assertIn("Duplicate of", self.rentry(twin)["decisions"][0]["text"])         # the shortcut still leaves a recorded decision

    def test_create_input_limits_and_repository_pattern(self):
        big = self.base / "big.md"
        big.write_text(self.GOOD + "x" * 1_100_000, encoding="utf-8")
        result = self.command("report", "create", "backend", "--file", str(big), "--title", "T", "--issue", "1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("at most 1 MB", result.stderr)
        self.assertNotEqual(self.command("report", "create", "backend", "--file", str(self.base), "--title", "T", "--issue", "1").returncode, 0)
        rid = self.rid(self.report())
        project = json.loads((self.root / ".ai/project.json").read_text(encoding="utf-8")) if (self.root / ".ai/project.json").exists() else {}
        for bad in ("evil.example/o/r", "-x/y", "a b/c"):
            project["repository"] = bad
            (self.root / ".ai").mkdir(exist_ok=True)
            (self.root / ".ai/project.json").write_text(json.dumps(project), encoding="utf-8")
            result = self.command("report", "review", rid, "--gh")
            self.assertNotEqual(result.returncode, 0, bad)
            self.assertIn("owner/name", result.stderr)

    def test_duplicate_cycle_and_changed_text_before_decide(self):
        a = self.rid(self.report())
        b = self.rid(self.report(agent="frontend", issue=12, title="Twin", text=self.GOOD + "\nTwin.\n"))
        for rid in (a, b):
            self.command("report", "read", "first-mate", rid)
        self.assertEqual(self.command("report", "process", "first-mate", a, "--duplicate-of", b).returncode, 0)
        cycle = self.command("report", "process", "first-mate", b, "--duplicate-of", a)
        self.assertNotEqual(cycle.returncode, 0)
        self.assertIn("canonical", cycle.stderr)
        c = self.rid(self.report(agent="docs", issue=14, title="Docs", text=self.GOOD + "\nDocs.\n"))
        self.command("report", "read", "first-mate", c)
        (self.root / ".ai/claims/reports" / (c + ".md")).write_text(self.GOOD + "\nEdited after reading.\n", encoding="utf-8")
        self.assertNotEqual(self.command("report", "decide", "first-mate", c, "--decision", "go").returncode, 0)
        self.assertNotEqual(self.command("report", "process", "first-mate", c, "--duplicate-of", a).returncode, 0)
        self.assertNotEqual(self.command("report", "decide", "first-mate", a, "--decision", "x" * 1001).returncode, 0)

    def entry_state(self, rid):
        return [r["state"] for r in json.loads(self.command("report", "list", "--all").stdout) if r["id"] == rid][0]

    def test_a_decided_report_is_not_superseded(self):
        first = self.rid(self.report())
        self.command("report", "read", "first-mate", first)
        self.command("report", "decide", "first-mate", first, "--decision", "accepted")
        newer = self.rid(self.report(text=self.GOOD + "\nUpdate.\n"))
        self.assertIsNone(self.rentry(first).get("superseded_by"))
        self.assertEqual({r["id"] for r in json.loads(self.command("report", "list").stdout)}, {first, newer})

    def test_concurrent_senders(self):
        workers = []
        for n in range(6):
            f = self.base / f"c{n}.md"
            f.write_text(self.GOOD + f"\nSender {n}.\n", encoding="utf-8")
            workers.append(subprocess.Popen([sys.executable, self.script, "report", "create", f"s{n}", "--file", str(f), "--title", f"T{n}", "--issue", str(20 + n)],
                                            cwd=self.root if n % 2 else self.peer, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        for w in workers:
            w.communicate(timeout=60)
        self.assertEqual([w.returncode for w in workers], [0] * 6)
        rows = json.loads(self.command("report", "list").stdout)
        self.assertEqual(len({r["id"] for r in rows}), 6)
        self.assertEqual(len((self.root / ".ai/claims/audit.jsonl").read_text(encoding="utf-8").splitlines()), 6)
        same = [subprocess.Popen([sys.executable, self.script, "report", "create", "twin", "--file", str(self.base / "c0.md"), "--title", "Twin", "--issue", "40"],
                                 cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(4)]
        outs = [json.loads(w.communicate(timeout=60)[0]) for w in same]
        self.assertEqual(len({o["id"] for o in outs}), 1)
        self.assertEqual(len([r for r in json.loads(self.command("report", "list").stdout) if r["agent"] == "twin"]), 1)

        attempts = [subprocess.Popen([sys.executable, self.script, "report", "create", "retry", "--file", str(self.base / f"c{i}.md"),
                                      "--title", "completion/task-42", "--issue", "42"], cwd=self.root if i else self.peer,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for i in range(2)]
        results = [json.loads(w.communicate(timeout=60)[0]) for w in attempts]
        self.assertEqual(len({r['id'] for r in results}), 1)
        self.assertEqual(sum(not r.get('duplicate') for r in results), 1)

    def test_recipient_unavailable_report_waits_and_overview_finds_it(self):
        spec = self.base / "claim.json"
        spec.write_text(json.dumps([self.entry("backend", 12, "orders")]))
        self.assertEqual(self.command("reserve", "backend", spec).returncode, 0)
        rid = self.rid(self.report())
        self.assertEqual(self.command("report", "notify", "backend", rid, "--via", "session-message", "--failed").returncode, 0)
        ov = json.loads(self.command("report", "overview", "--json").stdout)
        self.assertEqual((ov["pending_for_coordinator"], ov["awaiting_source_ack"], ov["conflicts"]), ([rid], [], []))
        self.assertEqual(ov["claims"][0]["issue"], 12)
        self.report(agent="frontend", issue=12, title="Frontend finished", text=self.GOOD + "\nFrontend.\n")
        ov = json.loads(self.command("report", "overview", "--json").stdout)
        self.assertEqual(ov["conflicts"][0]["sessions"], ["backend", "frontend"])      # two sessions on one issue
        stale = json.loads((self.root / ".ai/claims/reports.json").read_text(encoding="utf-8"))
        stale[rid]["created_at"] = "2026-01-01T00:00:00+00:00"
        (self.root / ".ai/claims/reports.json").write_text(json.dumps(stale))
        ov = json.loads(self.command("report", "overview", "--json").stdout)
        self.assertEqual(ov["stale"], [rid])
        self.assertIn("pending_for_coordinator", self.command("report", "overview").stdout)

    def test_review_finds_overlapping_claims_and_reads_github_read_only(self):
        spec = self.base / "claims.json"
        spec.write_text(json.dumps([self.entry("backend", 12, "orders")]))
        self.assertEqual(self.command("reserve", "backend", spec).returncode, 0)
        rid = self.rid(self.report())
        records = json.loads((self.root / ".ai/claims/active.json").read_text(encoding="utf-8"))
        records["13"] = dict(records["12"], issue=13, agent="other", branch="other/x/issue-13", scopes=["orders/api"], worktree=str(self.base / "o13"))
        (self.root / ".ai/claims/active.json").write_text(json.dumps(records))
        self.reply.write_text(json.dumps(dict(number=12, state="OPEN", title="t")))
        review = json.loads(self.command("report", "review", rid, "--gh").stdout)
        self.assertEqual(review["claims_overlapping_scopes"][0]["issue"], 13)
        self.assertEqual(review["github"]["issue"]["state"], "OPEN")
        self.assertIn("pull_requests", review["github"])
        self.assertEqual(review["claim"]["agent"], "backend")

    def gate_fixture(self, name="app.py"):
        """A claimed worktree with one pushed commit, an open PR and a packet whose reviews and result cover it."""
        self.calls = self.base / "gh-calls.txt"
        (self.base / "gh.py").write_text(
            "import pathlib,sys\nif 'api' in sys.argv: pathlib.Path(%r).open('a').write(' '.join(sys.argv[2:])+'\\n')\n"
            "else: print(pathlib.Path(sys.argv[1]).read_text())" % str(self.calls))
        spec = self.base / "gate.json"
        spec.write_text(json.dumps([self.entry("codex", 7, "app")]))
        self.assertEqual(self.command("reserve", "codex", str(spec)).returncode, 0)
        made = self.command("worktree", "codex", "7")
        self.assertEqual(made.returncode, 0, made.stderr)
        self.claim = json.loads(self.command("list").stdout)["7"]
        self.wt = Path(self.claim["worktree"])
        with (self.root / ".git/info/exclude").open("a") as f:
            f.write(".ai/\nAGENTS.md\nCLAUDE.md\n")
        result = self.wt / ".ai/artifacts/7/result.txt"
        result.parent.mkdir(parents=True)
        result.write_text("ok")
        head = self.gate_commit(name, "one\n")
        done = dict(verdict="approve", commit=head, result=".ai/artifacts/7/result.txt")
        self.packet = dict(issue=7, skills=["none: fixture"], verification=["tests: .ai/artifacts/7/result.txt"],
                           reviews=dict(reviewer=done, security="not needed: no sensitive code"))
        return head

    def gate_commit(self, name, text):
        path = self.wt / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        for args in (["add", "-f", name], ["-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"]):
            subprocess.run(["git", *args], cwd=self.wt, check=True, capture_output=True)
        return self.gate_pr()

    def gate_pr(self, **changed):
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.wt, text=True).strip()
        self.reply.write_text(json.dumps(dict(dict(state="OPEN", headRefName=self.claim["branch"], headRefOid=head, baseRefName="develop"), **changed)))
        return head

    def gate(self, *args):
        path = self.wt / ".ai/tasks/7.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.packet))
        return self.command("gate", "codex", *(args or ("7", "--pr", "5")))

    def refused(self, text, *args):
        result = self.gate(*args)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(text, result.stderr)
        self.assertNotIn("state=success", self.calls.read_text() if self.calls.exists() else "", "a refused gate must not pass the PR")

    def test_gate_marks_the_reviewed_head_of_the_pr(self):
        head = self.gate_fixture()
        result = self.gate()
        self.assertEqual(result.returncode, 0, result.stderr)
        sent = self.calls.read_text()
        self.assertIn(f"repos/owner/repo/statuses/{head}", sent)
        self.assertIn("context=crewkit/gate", sent)
        self.assertIn("security not needed", sent)
        self.assertIn("no sensitive code", (self.root / ".ai/claims/audit.jsonl").read_text())
        self.assertIn("state=success", sent)
        self.assertIn('"event": "gate"', (self.root / ".ai/claims/audit.jsonl").read_text())

    def change_checks(self, *rules):
        path = self.root / ".ai/project.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()) if path.exists() else {}, change_checks=rules[0] if rules and isinstance(rules[0], str) else list(rules))))

    def test_gate_wants_the_check_that_the_changed_files_need(self):
        self.gate_fixture("shared/events.py")
        self.change_checks(dict(paths=["other"], check="Unrelated"), dict(paths=["shared"], check="EventContractTests"))
        self.refused("'shared/events.py' changed, so verification needs a passed 'EventContractTests'")
        stored = ".ai/artifacts/7/result.txt"
        for entry in ("not run: EventContractTests, no Docker", f"EventContractTests: failed, {stored}", f"EventContractTests: exit 1, {stored}", f"EventContractTests: exit code 134 {stored}",
                      f"EventContractTests: 2 failed, 10 passed, {stored}", f"EventContractTests: not run, no Docker, {stored}", f"tests: EventContractTests: failed, {stored}",
                      *(f"EventContractTests: {said}, {stored}" for said in ("did not pass", "not ok", "10 pass, 2 fail", "0 passed", "10 passed, exit status 1", "10 of 12 passed", "passed",
                                                                              "12 passed, 3 contract tests failed, 0 skipped", "10 passed, failures: 2", "exit_code=1, 10 passed", "exit 0.5", "exit 01")),
                      dict(name="EventContractTests", result=dict(passed=False), log=stored), dict(name="EventContractTests", exit=False, log=stored), dict(name="EventContractTests", exit=0, exit_code=3, log=stored),
                      f"EventContractTests: {stored}", f"OldEventContractTests: exit 0, {stored}", f"unit: exit 0, EventContractTests skipped, {stored}",
                      f"unit: exit 0, .ai/artifacts/7/../7/result.txt EventContractTests {stored}",
                      dict(name="EventContractTests", exit="1", log=stored), dict(name="unit", exit=0, log=stored, note="without EventContractTests")):
            self.packet["verification"] = [f"tests: {stored}", entry]
            self.refused("needs a passed 'EventContractTests'")
        # A rule removed on the task branch still counts, because the primary checkout decides.
        (self.wt / ".ai/project.json").write_text("{}")
        self.refused("needs a passed 'EventContractTests'")
        for entry in (f"eventcontracttests in identity: exit 0, {stored}", f"dotnet test EventContractTests: exit code 0, 12 passed, 0 failed, {stored}", dict(command="dotnet test --filter EventContractTests", exit="0", log=stored),
                      dict(name="EventContractTests", exit_code=0, log=stored)):
            with self.subTest(entry=entry):
                self.packet["verification"] = [entry]
                result = self.gate()
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_changed_paths_match_the_rules_as_written(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import coord
        file, module = ":100644 100644 a b M", ":160000 160000 a b M"
        for paths, name, entry, hit in ((["src"], "src/a/b.py", file, True), (["src/"], "src/a.py", file, True), (["src"], "src2/a.py", file, False), (["Src/Auth"], "src/auth/a.py", file, True),
                                        (["src/*.Contracts"], "src/Shared.Contracts/a.cs", file, True), (["**/Migrations"], "Migrations/1.cs", file, True), (["**/Migrations"], "a/b/Migrations/1.cs", file, True),
                                        (["app/[id]"], "app/[id]/page.tsx", file, True), (["src"], "src/\u2713 \udcff\n.py", file, True), (["lib/auth"], "lib", module, True), (["lib/auth"], "lib", file, False),
                                        (["libs/*/contracts"], "libs/shared", module, True), (["**/auth"], "lib", module, True), (["lib2/auth"], "lib", module, False), (["*.proto"], "lib", module, True), (["*.Contracts/events"], "libs/shared", module, True),
                                        (["lib*x/auth"], "lib/foo", module, True), (["lib2*"], "lib", module, False), (["src/*.proto"], "lib", module, False), (["src/**/Migrations"], "src/Migrations/1.cs", file, True),
                                        (["src/**/Migrations"], "src/a/b/Migrations/1.cs", file, True), (["app/[id]/*.tsx"], "app/[id]/page.tsx", file, True), (["app", "!app/[id]"], "app/i/a.tsx", file, True), (["a?c"], "abc", file, False),
                                        (["src", "!src/*.Tests"], "src/A.Tests/a.cs", file, False), (["src", "!src/*.tests"], "src/A.Tests/a.cs", file, True)):
            with self.subTest(paths=paths, name=name):
                self.change_checks(dict(paths=paths, check="X", security=True))
                self.assertEqual(coord.change_needs(self.root, {name: entry}), (dict(X=name), name) if hit else ({}, None))
        for text in ("null", "{}", '{"change_checks": null}'):
            (self.root / ".ai/project.json").write_text(text)
            self.assertEqual(coord.change_needs(self.root, {"a": file}), ({}, None))

    def test_gate_wants_a_security_review_for_sensitive_paths(self):
        self.gate_fixture("auth/login.py")
        self.change_checks(dict(paths=["auth", "!auth/*.Tests"], security=True))
        self.refused("'auth/login.py' changed, so reviews.security cannot be 'not needed'")
        self.packet["reviews"]["security"] = self.packet["reviews"]["reviewer"]
        result = self.gate()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_gate_leaves_excluded_paths_alone(self):
        self.gate_fixture("auth/Login.Tests/a.py")
        self.change_checks(dict(paths=["auth", "!auth/*.Tests"], security=True))
        result = self.gate()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_gate_refuses_unclear_change_checks(self):
        self.gate_fixture()
        for rule in ("text", dict(paths="app.py", check="x"), dict(paths=[], check="x"), dict(paths=["!app.py"], check="x"), dict(paths=["app.py"]), dict(paths=["app.py"], check=" "), dict(paths=["app.py"], check="a: b"),
                     dict(paths=["app.py"], security=False), dict(paths=["app.py"], chek="x"), *(dict(paths=[p], check="x") for p in ("/", "../out", "/app.py", "./app.py", "src\\a", "src//a", " app.py", ":(glob)app.py", "!", 7))):
            with self.subTest(rule=rule):
                self.change_checks(rule)
                self.refused("change_checks in .ai/project.json")
                self.assertIn("state=failure", self.calls.read_text())
                self.calls.unlink()

    def test_gate_needs_the_claim_the_branch_and_the_pushed_head(self):
        self.gate_fixture()
        self.refused("No matching reservation", "8", "--pr", "5")
        self.refused("No matching reservation", "--pr", "5")
        self.gate_pr(headRefName="other")
        self.refused("not on the same branch")
        self.gate_pr(headRefOid="1" * 40)
        self.refused("Commit and push the work first")
        self.gate_pr(state="MERGED")
        self.refused("is not open")
        self.gate_pr(baseRefName="main")
        self.refused("NOT-INTO-develop")
        self.gate_pr()
        (self.wt / "new.txt").write_text("uncommitted")
        self.refused("Commit and push the work first")

    def test_gate_refuses_missing_or_unproven_reviews(self):
        self.gate_fixture()
        good = self.packet["reviews"]["reviewer"]
        for reviewer, text in ((None, "reviews.reviewer is missing"), ("not needed: small", "only when the change is documentation"),
                               (dict(good, verdict="request changes"), "verdict is not"), (dict(good, verdict="approve after fixes"), "verdict is not"),
                               (dict(good, result="looked fine"), "does not name a stored file"),
                               (dict(good, commit="f" * 40), "is not the full SHA"), (dict(good, commit="--help"), "is not the full SHA"),
                               (dict(good, commit=good["commit"][:12]), "is not the full SHA"), ("not needed: REASON", "is missing"),
                               (dict(good, verdict="approve" + " " * 500_000 + "x"), "verdict is not")):
            self.packet["reviews"]["reviewer"] = reviewer
            self.refused(text)
        self.packet["reviews"] = dict(reviewer=good)
        self.refused("reviews.security is missing")
        self.packet["reviews"] = dict(reviewer=good, security=dict(good, verdict="request changes"))
        self.refused("reviews.security.verdict")
        self.packet["reviews"] = []
        self.refused("reviews.reviewer is missing")

    def test_gate_needs_skills_and_a_check_that_ran(self):
        self.gate_fixture()
        self.packet["skills"] = []
        self.refused("which domain skills")
        self.packet.update(skills=["none: fixture"], verification=["not run: no time"])
        self.refused("no check that ran and passed")
        for bad in ("tests: failed, .ai/artifacts/7/result.txt", dict(result="failed", log=".ai/artifacts/7/result.txt"), dict(exit_code=1, log=".ai/artifacts/7/result.txt")):
            self.packet["verification"] = [bad]
            self.refused("no check that ran and passed")
        self.packet["verification"] = []
        self.refused("verification is empty")

    def test_gate_refuses_code_changed_after_the_review(self):
        self.gate_fixture()
        self.gate_commit("app.py", " one\n")       # whitespace counts
        self.refused("changed after the reviewer review")

    def test_gate_keeps_a_review_when_only_the_base_moved(self):
        self.gate_fixture()
        def run(*args):
            subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args], cwd=self.wt, check=True, capture_output=True)
        run("checkout", "-q", "-b", "moved", "origin/develop")
        (self.wt / "other.txt").write_text("base work")
        run("add", "other.txt")
        run("commit", "-qm", "base")
        run("update-ref", "refs/remotes/origin/develop", "HEAD")
        run("checkout", "-q", self.claim["branch"])
        run("merge", "-q", "--no-edit", "moved")
        self.gate_pr()
        result = self.gate()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.calls.unlink()
        run("mv", "app.py", "renamed.py")
        run("commit", "-qm", "rename")
        self.gate_pr()
        self.refused("changed after the reviewer review")

    def test_gate_lets_documentation_skip_the_review_but_not_agent_rules(self):
        self.gate_fixture("docs/guide.md")
        self.packet["reviews"] = dict(reviewer="not needed: typo in the guide", security="not needed: documentation")
        self.packet["verification"] = ["not run: documentation only"]
        self.assertEqual(self.gate().returncode, 0)
        self.calls.unlink()
        for name in ("docs/AGENTS.md", ".github/notes.md", "docs/run.sh", "core/policies/delivery.md"):
            self.gate_commit(name, "x\n")
            self.refused("only when the change is documentation")

    def test_gate_does_not_take_a_link_for_documentation(self):
        self.gate_fixture("docs/guide.md")
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=self.wt, input="../app.py", capture_output=True, text=True, check=True).stdout.strip()
        for args in (["update-index", "--add", "--cacheinfo", f"120000,{blob},docs/link.md"], ["-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"],
                     ["checkout", "-q", "--", "."]):
            subprocess.run(["git", *args], cwd=self.wt, check=True, capture_output=True)
        self.gate_pr()
        self.packet["reviews"] = dict(reviewer="not needed: a link", security="not needed: documentation")
        self.refused("only when the change is documentation")

    def test_gate_turns_an_earlier_pass_red_when_the_review_is_withdrawn(self):
        head = self.gate_fixture()
        self.assertEqual(self.gate().returncode, 0)
        self.calls.unlink()
        self.packet["reviews"]["reviewer"]["verdict"] = "request changes"
        self.refused("verdict is not")
        sent = self.calls.read_text()
        self.assertIn(f"statuses/{head}", sent)
        self.assertIn("state=failure", sent)

    def test_gate_does_nothing_when_the_project_turned_it_off(self):
        self.gate_fixture()
        home = self.base / "projects"
        subprocess.run(["git", "config", "crewkit.workspace", str(home.resolve())], cwd=self.root, check=True)
        folder = Path(json.loads(self.command("workspace", "temp").stdout)["path"]).parent
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "settings.json").write_text('{"merge_gate": false}')
        result = self.gate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is off for this project", result.stderr)
        self.assertFalse(self.calls.exists())
        (folder / "settings.json").write_text('{"merge_gate": true}')
        self.assertIn("passed", self.gate().stdout)

    def test_gate_records_no_pass_when_github_refuses_the_status(self):
        self.gate_fixture()
        stub = self.base / "gh.py"
        stub.write_text(stub.read_text().replace("if 'api' in sys.argv: ", "if 'api' in sys.argv: sys.exit(1);"))
        self.assertNotEqual(self.gate().returncode, 0)
        log = self.root / ".ai/claims/audit.jsonl"
        self.assertNotIn('"event": "gate"', log.read_text() if log.exists() else "")

    def test_gate_refuses_another_owner_and_a_deletion_after_the_review(self):
        self.gate_fixture()
        other = self.command("gate", "claude", "7", "--pr", "5")
        self.assertIn("No matching reservation", other.stderr)
        self.gate_commit("extra.py", "x\n")
        self.packet["reviews"]["reviewer"]["commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.wt, text=True).strip()
        for args in (["rm", "-q", "extra.py"], ["-c", "user.name=T", "-c", "user.email=t@example.invalid", "commit", "-qm", "x"]):
            subprocess.run(["git", *args], cwd=self.wt, check=True, capture_output=True)
        self.gate_pr()
        self.refused("extra.py")

    def test_gate_with_the_users_word_needs_a_reason_and_records_it(self):
        head = self.gate_fixture()
        self.refused("needs --reason", "--pr", "5", "--human-authorized")
        result = self.gate("--pr", "5", "--human-authorized", "--reason", "framework sync")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Authorized by the user: framework sync", self.calls.read_text())
        self.assertIn(head, (self.root / ".ai/claims/audit.jsonl").read_text())

    def test_the_shipped_script_has_no_gh_override(self):
        source = Path(__file__).with_name("coord.py").read_text(encoding="utf-8")
        self.assertIn('GH = ["gh"]', source)
        self.assertNotIn("CREWKIT", source)
        self.assertNotIn("getenv", source)
        # os.environ is read only to remove GH_REPO and GH_HOST before asking gh, and set only to stop Windows from finding
        # git or gh in the current directory. The third use only notes which chat runs the command, and the fourth sets two
        # constants that keep handover to local objects and off the index lock.
        self.assertEqual(source.count("os.environ"), 4)
        self.assertIn('    os.environ.update(GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0") ', source)
        self.assertIn("    env = dict(os.environ)\n    for app, key in ((\"antigravity\", \"ANTIGRAVITY_ROOT_CONVERSATION_ID\"), (\"claude\", \"CLAUDE_CODE_SESSION_ID\"), (\"codex\", \"CODEX_THREAD_ID\")):", source)
        self.assertIn('os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")', source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
