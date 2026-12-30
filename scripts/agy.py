"""Start Antigravity CLI for a project with the narrow access that CrewKit work needs."""
import json,os,subprocess,sys
from pathlib import Path
import crewkit
MODEL='gemini-4-neon-medium'
# Code that Git runs or obeys. Outside the sandbox a planted hook or setting would run with the user's own rights.
# agy enforces a deny rule only for a path that exists, so main() creates the folders and per-worktree config is refused.
PROTECTED=('hooks','config','info')

def command(root,model=None,brief=None):
    """(argument list, folders to create). The access lasts for this session only and changes no saved agy setting."""
    def git(*a):return subprocess.check_output(['git','-C',str(root),*a],text=True,encoding='utf-8').strip()
    crewkit.check(Path(git('rev-parse','--show-toplevel')).resolve()==root,'run on checkout root')
    common=Path(git('rev-parse','--path-format=absolute','--git-common-dir')).resolve()
    crewkit.check(common==root/'.git','start agy from the primary checkout, not from a linked worktree')
    extension=subprocess.run(['git','-C',str(root),'config','--type=bool','--get','extensions.worktreeConfig'],capture_output=True,text=True).stdout.strip()
    crewkit.check(extension!='true','extensions.worktreeConfig is on, so Git would obey config files that agy can write; turn it off before starting agy here')
    profile,_=crewkit.load_profile(root.name,root)
    crewkit.check('antigravity' in (profile.get('providers') or ()),'add "antigravity" to providers in .ai/project.json and run sync first')
    exe=crewkit.which_outside_cwd('agy')
    crewkit.check(exe,'agy is not on PATH')
    sys.path.insert(0,str(crewkit.T))
    import coord
    worktrees=coord.workspace_category(root,'worktrees')
    coord.validate_workspace_target(root,worktrees)
    rule=lambda path,action='write_file':f'{action}({path.as_posix()})'
    # The project's CrewKit scripts run code from the framework. Its backups and receipts stay read-only for agy.
    access=dict(permissions=dict(allow=[rule(common),rule(crewkit.F,'read_file')],deny=[rule(common/n) for n in PROTECTED]))
    args=[exe,'--model',model or MODEL,'--add-dir',str(worktrees),'--settings',json.dumps(access)]
    if brief:
        path=(root/brief).resolve()
        crewkit.check(path.is_file() and path.is_relative_to(root),'the brief must be a file inside the project')
        args+=['--prompt-interactive',f'Read {path.relative_to(root).as_posix()} and carry out that task brief.']
    return args,[worktrees,*(common/n for n in PROTECTED if n!='config')]

def main(root,a):
    args,folders=command(root,a.model,a.brief)
    if a.dry_run:
        print(json.dumps(args,indent=2))
        return 0
    for folder in folders:folder.mkdir(parents=True,exist_ok=True)
    return subprocess.run(args,cwd=root).returncode
