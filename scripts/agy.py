"""Start Antigravity CLI for a project with the narrow access that CrewKit work needs."""
import json,subprocess,sys
from pathlib import Path
import crewkit
MODEL='gemini-4-neon-medium'
# With --git these stay closed, because Git runs or obeys them. This stops accidents and direct edits only: other files
# in .git (commondir of a worktree, an unfinished rebase) can still redirect a later Git command outside the sandbox.
# agy enforces a deny rule only for a path that exists, so main() creates the folders.
PROTECTED=('hooks','config','info')

def git_access(root,common):
    """Refuse a repository where write access to .git would reach more code or settings than the documented risk."""
    def config(*a):return subprocess.run(['git','-C',str(root),'config',*a],capture_output=True,text=True,encoding='utf-8').stdout.strip()
    crewkit.check(config('--type=bool','--get','extensions.worktreeConfig')!='true','--git: extensions.worktreeConfig is on, so Git would obey config files that agy can write')
    crewkit.check(not config('--local','--get-regexp',r'^include'),'--git: the local Git config includes other files')
    crewkit.check(not (common/'modules').exists(),'--git: submodules keep their own hooks and config in .git')
    hooks=config('--type=path','--get','core.hooksPath')
    if hooks:
        path=(root/hooks).resolve()
        crewkit.check(not path.is_relative_to(common) or path.is_relative_to(common/'hooks'),'--git: core.hooksPath points at a writable folder in .git')

def no_redirect(root):
    """Read before any Git command runs here: an earlier --git session could have left a redirected commondir."""
    own=root/'.git/commondir'
    odd=own.exists() or any(f.read_text(encoding='utf-8').strip()!='../..' for f in (root/'.git').glob('worktrees/*/commondir'))
    crewkit.check(not odd,'a commondir file in .git points somewhere unexpected; inspect it before you run Git here')

def command(root,model=None,brief=None,git=False):
    """(argument list, folders to create). The access lasts for this session only and changes no saved agy setting."""
    no_redirect(root)
    def ask(*a):
        r=subprocess.run(['git','-C',str(root),*a],capture_output=True,text=True,encoding='utf-8')
        crewkit.check(r.returncode==0,'run on the root of a Git checkout')
        return r.stdout.strip()
    crewkit.check(Path(ask('rev-parse','--show-toplevel')).resolve()==root,'run on checkout root')
    common=Path(ask('rev-parse','--path-format=absolute','--git-common-dir')).resolve()
    crewkit.check(common==root/'.git','start agy from the primary checkout, not from a linked worktree or submodule')
    profile,_=crewkit.load_profile(root.name,root)
    crewkit.check('antigravity' in (profile.get('providers') or ()),'add "antigravity" to providers in .ai/project.json and run sync first')
    exe=crewkit.which_outside_cwd('agy')
    crewkit.check(exe and Path(exe).suffix.lower() not in ('.cmd','.bat'),'the agy program is not on PATH')   # a batch file would parse the arguments again
    sys.path.insert(0,str(crewkit.T))
    import coord
    worktrees=coord.workspace_category(root,'worktrees')
    coord.validate_workspace_target(root,worktrees)
    def rule(path,action='write_file'):
        crewkit.check(not set(path.as_posix())&set('()[]{}*?'),f'agy rules cannot hold the special characters in {path}')
        return f'{action}({path.as_posix()})'
    allow,deny,folders=[rule(crewkit.F,'read_file')],[],[worktrees]   # CrewKit scripts of the project run from the framework
    if git:
        git_access(root,common)
        allow.append(rule(common))
        deny=[rule(common/n) for n in PROTECTED]
        folders+=[common/n for n in PROTECTED if n!='config']
    args=[exe,'--model',model or MODEL,'--add-dir',str(worktrees),'--settings',json.dumps(dict(permissions=dict(allow=allow,deny=deny)))]
    if brief:
        path=(root/brief).resolve()
        crewkit.check(path.is_file() and path.is_relative_to(root),'the brief must be a file inside the project')
        args+=['--prompt-interactive',f'Read {path.relative_to(root).as_posix()} and carry out that task brief.']
    return args,folders

def main(root,a):
    try:args,folders=command(root,a.model,a.brief,a.git)
    except (ValueError,OSError) as e:
        print('agy not started:',e,file=sys.stderr)
        return 2
    if a.dry_run:
        print(json.dumps(args,indent=2))
        return 0
    for folder in folders:folder.mkdir(parents=True,exist_ok=True)
    return subprocess.run(args,cwd=root).returncode
