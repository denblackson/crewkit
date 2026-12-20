"""Temporary checkout with a real linked worktree, no application data."""
from pathlib import Path
import tempfile,subprocess,sys,json,os
os.environ.setdefault('CREWKIT_ALLOW_TEMP','1')
F=Path(__file__).resolve().parents[1]
a=F/'scripts/crewkit.py'
with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)
    root=path/'test'
    def run(*cmd,cwd=root):
        return subprocess.check_output(cmd,cwd=cwd,text=True,timeout=25)
    run('git','init','-q',root,cwd=path)
    run('git','config','crewkit.home',str(F))
    run('git','config','crewkit.workspace',str(path/'workspace'))
    run('git','-c','user.name=Test','-c','user.email=test@example.invalid','commit','--allow-empty','-qm','fixture')
    run('git','update-ref','refs/remotes/origin/develop','HEAD')
    run(sys.executable,a,'prepare',root)
    (root/'.ai').mkdir(exist_ok=True)
    (root/'.ai/project.json').write_text(json.dumps(dict(name='test',profiles=['base'],base='origin/develop',commands={},skills=[],source_roots=[],sensitive=[],publish='explicit permission')))
    run(sys.executable,a,'bootstrap',root)
    (root/'.gitattributes').write_text('* text=auto\n'+(F/'core/templates/gitattributes.snippet').read_text())
    run('git','add','.gitattributes','AGENTS.md','CLAUDE.md','.ai','.agents','.claude','.codex')
    run('git','-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','track shared AI config')
    run('git','update-ref','refs/remotes/origin/develop','HEAD')
    spec=path/'spec.json'
    spec.write_text(json.dumps([dict(issue=9001,scopes=['docs'])]))
    coord='.ai/scripts/coord.py'
    run(sys.executable,coord,'reserve','codex-test',spec)
    run(sys.executable,coord,'worktree','codex-test','9001')
    child=Path(json.loads(run(sys.executable,coord,'list'))['9001']['worktree'])
    assert child.is_relative_to(path/'workspace')
    assert json.loads(run(sys.executable,coord,'list',cwd=child))['9001']['agent']=='codex-test'
    assert not run('git','status','--porcelain',cwd=child)
    print(run(sys.executable,a,'doctor',child))
    # Windows link capability, only inside disposable fixture.
    d=child/'junction-test'
    result=subprocess.run(['cmd.exe','/d','/c','mklink','/J',d,child/'.agents/skills'],capture_output=True)
    if result.returncode==0:
        assert (d/'crewkit-workflow/SKILL.md').is_file()
        d.rmdir()
        print('junction works in linked checkout')
    else:print('junction unavailable')

