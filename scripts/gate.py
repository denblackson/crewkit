"""Turn the merge gate of one project on or off: a local setting plus its own GitHub ruleset."""
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core/templates"))
from coord import GATE, GH, gate_setting, gate_settings_file, gh_env, profile, valid_repo  # noqa: E402

RULESET = "CrewKit merge gate"


def api(root, path, method="GET", body=None):
    command = [*GH, "api", "--method", method, path]
    if body is not None:
        command += ["--input", "-"]
    r = subprocess.run(command, cwd=root, input=json.dumps(body) if body is not None else None, capture_output=True,
                       text=True, encoding="utf-8", timeout=30, env=gh_env())
    if r.returncode:
        raise ValueError(f"GitHub refused {method} {path}: {r.stderr.strip()[:300]!r}. Rulesets need admin rights and, for a private repository, a paid plan")
    return json.loads(r.stdout) if r.stdout.strip() else None


def required(root, repo, base):
    """Whether any active rule makes the gate mandatory on the base branch."""
    rules = api(root, f"repos/{repo}/rules/branches/{quote(base, safe='')}?per_page=100")
    classic = ((api(root, f"repos/{repo}/branches/{quote(base, safe='')}") or {}).get("protection") or {}).get("required_status_checks") or {}
    return GATE in (classic.get("contexts") or []) or any(c.get("context") == GATE for rule in rules if rule.get("type") == "required_status_checks"
               for c in (rule.get("parameters") or {}).get("required_status_checks") or [])


def own_ruleset(root, repo):
    found = [r for r in api(root, f"repos/{repo}/rulesets?includes_parents=false&per_page=100") if r.get("name") == RULESET]
    if len(found) > 1:
        raise ValueError(f"The repository has {len(found)} rulesets named {RULESET!r}. Keep one, then retry")
    return found[0]["id"] if found else None


def save(path, on):
    data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    data["merge_gate"] = on
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def main(root, action, dry_run=False):
    done = ""
    try:
        listed = subprocess.run(["git", "-C", str(root), "worktree", "list", "--porcelain", "-z"], capture_output=True, text=True, encoding="utf-8")
        if listed.returncode:
            raise ValueError(f"{root} is not a Git project")
        root = Path(listed.stdout.split("\0")[0][9:]).resolve()
        config = profile(root)
        repo, base = valid_repo(config.get("repository")), str(config.get("base") or "").removeprefix("origin/")
        if not base:
            raise ValueError("project.json must name the base branch")
        # GitHub reads the name as a pattern, so a wildcard would lock other branches too.
        if subprocess.run(["git", "check-ref-format", "--branch", base], capture_output=True).returncode:
            raise ValueError(f"project.json names a base that is not one branch: {base!r}")
        path, setting = gate_settings_file(root), gate_setting(root)
        if action == "status":
            enforced = required(root, repo, base)
            print(f"setting: {'not set' if setting is None else 'on' if setting else 'off'} ({path})")
            print(f"GitHub: {'required' if enforced else 'not required'} on {repo} {base}")
            if bool(setting) != enforced:
                print("They differ. Run gate PROJECT on or off")
            return int(bool(setting) != enforced)
        if action == "apply":
            if setting is None:
                raise ValueError(f"Set merge_gate to true or false in {path} first")
            on = setting
        else:
            on = action == "on"
        script = root / ".ai/scripts/coord.py"
        if on and not (script.is_file() and GATE in script.read_text(encoding="utf-8")):
            raise ValueError("This project has no gate command yet, so every merge would be blocked. Sync CrewKit and merge that first")
        if dry_run:
            print(f"would set merge_gate to {str(on).lower()} in {path} and {'require' if on else 'stop requiring'} {GATE} on {repo} {base}")
            return 0
        if not on:
            # Saved first: whatever GitHub answers, the choice is recorded and status shows a difference.
            save(path, False)
            done = f"merge_gate is now false in {path}, but GitHub was not confirmed. "
        number = own_ruleset(root, repo)
        if on:
            body = dict(name=RULESET, target="branch", enforcement="active", conditions=dict(ref_name=dict(include=[f"refs/heads/{base}"], exclude=[])),
                        rules=[dict(type="required_status_checks", parameters=dict(strict_required_status_checks_policy=False, do_not_enforce_on_create=True,
                                                                                    required_status_checks=[dict(context=GATE)]))])
            done = f"GitHub may already require the gate on {base}; check with gate PROJECT status. "
            api(root, f"repos/{repo}/rulesets" + (f"/{number}" if number else ""), "PUT" if number else "POST", body)
            save(path, True)
        elif number:
            api(root, f"repos/{repo}/rulesets/{number}", "PUT", dict(enforcement="disabled"))
        if required(root, repo, base) != on:
            raise ValueError("GitHub did not start to require the gate. Check the rulesets of the repository" if on else
                             f"Another ruleset or branch protection still requires {GATE}. Remove it there")
        print(f"merge gate {'on' if on else 'off'} for {repo} {base}" + (". Direct pushes to it need the status too" if on else ""))
        return 0
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"gate: {done}{error}", file=sys.stderr)
        return 1
