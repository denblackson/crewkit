"""Local, hash-guarded framework deployment."""
from pathlib import Path
import argparse,datetime,hashlib,json,os,re,shutil,subprocess,sys,tempfile,time,tomllib
from string import Template
os.environ.setdefault('NoDefaultCurrentDirectoryInExePath','1')  # Windows: never resolve a bare tool name (git) from the current directory
F=Path(__file__).resolve().parents[1]
T=F/'core/templates'
LOCK='.ai/crewkit.lock.json'
INSTALL_NAMES=('crewkit-engine','framework')  # folder names of the one-folder layout; 'framework' is the earlier name and stays valid
LEGACY_LOCK='.ai/framework.lock.json'  # temporary: read once to migrate installs made before the CrewKit rename, then removed by sync
LOCAL={'/.ai/claims/':'.ai/claims/active.json','/.ai/tasks/':'.ai/tasks/example.json','/.ai/cache/':'.ai/cache/ast/graph.json','/.ai/artifacts/':'.ai/artifacts/report.txt','/.claude/settings.local.json':'.claude/settings.local.json','/.claude/worktrees/':'.claude/worktrees/example/file'}
def unignored(p,probes):
    r=subprocess.run(['git','-C',p,'check-ignore','--no-index','--stdin'],input=('\n'.join(probes)+'\n').encode(),capture_output=True).stdout.decode().splitlines()
    return [x for x in probes if x not in r]
def sha(b):return hashlib.sha256(b).hexdigest() if b is not None else None
def encode(o):return (json.dumps(o,indent=2,ensure_ascii=False,sort_keys=True)+'\n').encode()
def read(p):return p.read_text(encoding='utf8')
def is_temp(path):
    """True when path is inside the OS temporary directory (a CrewKit install there would lose its backups and receipts)."""
    try:Path(path).resolve().relative_to(Path(tempfile.gettempdir()).resolve());return True
    except ValueError:return False
def remember_home(p):
    """Record this installation in the project's own git config when no discovery value exists yet. Never overwrites."""
    if os.environ.get('CREWKIT_HOME'):return
    got=subprocess.run(['git','-C',str(p),'config','--get','crewkit.home'],capture_output=True,text=True).stdout.strip()
    if not got:subprocess.run(['git','-C',str(p),'config','--local','crewkit.home',F.as_posix()],check=True)
def remember_workspace(p):
    """In the one-folder layout (crewkit-engine/ next to projects/) keep the project's working files in projects/. Never overwrites."""
    projects=F.parent/'projects'
    if F.name.casefold() not in INSTALL_NAMES or not projects.is_dir() or projects.resolve()!=projects:return
    def git(*args):return subprocess.run(['git','-C',str(p),*args],capture_output=True,text=True,encoding='utf-8').stdout
    primary=Path(git('worktree','list','--porcelain','-z').split('\0')[0][9:]).resolve()
    if primary.is_relative_to(projects) or projects.is_relative_to(primary):return   # coord.py refuses such a workspace
    if git('config','--local','--get','crewkit.workspace').strip():return
    claims=safe(primary/'.ai/claims/active.json')
    if claims and json.loads(claims):   # a reservation records its folder, so moving the workspace would strand it
        print('workspace unchanged while tasks are reserved; run sync after they finish to use',projects)
        return
    subprocess.run(['git','-C',str(p),'config','--local','crewkit.workspace',str(projects)],check=True)
def check(ok,msg):
    if not ok:raise ValueError(msg)
def safe(p):
    check(p.resolve()==p and not p.is_symlink() and (not p.exists() or p.is_file()),f'unsafe {p}')
    return p.read_bytes() if p.exists() else None
def scan(b):
    check(not re.search(rb'-----BEGIN [\w ]*PRIVATE KEY|gh[pousr]_[a-zA-Z0-9]{30}|AKIA[A-Z0-9]{16}|(?:sk-proj-|github_pat_)[\w-]{25}|(?i:password|api_key|secret)\s*[:=]\s*["\x27][^\s"\x27]{12,}',b),'possible secret, review manually')
PROVIDERS=('codex','claude','antigravity')
DEFAULT_PROVIDERS=('codex','claude')
SKILLS_OF={'codex':'.agents/skills','claude':'.claude/skills','antigravity':'.agents/skills'}   # Codex and Antigravity read the same folder
AGENTS_OF={'codex':('.codex/agents','toml'),'claude':('.claude/agents','md'),'antigravity':('.agents/agents','md')}
ROLE_TOOLS={'codex':('sandbox_mode = "read-only"',' '),'claude':('tools: Read, Grep, Glob','tools: Read, Grep, Glob, Edit, Write, Bash'),
            'antigravity':('tools: [read_file, send_message]','tools: [read_file, edit_file, write_file, run_command, send_message]')}
def load_profile(name,p,files=()):
    """The project owns its profile: .ai/project.json, else defaults (bootstrap writes that file as a starter)."""
    own=p/'.ai/project.json'
    if own.exists():
        d=json.loads(own.read_text(encoding='utf-8-sig'));check(isinstance(d,dict),'.ai/project.json must be an object')
        return d,'project'
    return default_profile(name),'default'
def source_dir(name,p):
    """A project's own skills, roles and engineering.md live in its .ai/project directory."""
    return p/'.ai/project'
def providers_of(profile,files=()):
    """Configured providers: the profile list (Codex and Claude when absent) plus any already present in the lock, so none is silently dropped."""
    want=set(profile.get('providers') or DEFAULT_PROVIDERS)
    check(want<=set(PROVIDERS),'unknown provider in profile')
    for k in files:
        if k.startswith('.codex/'):want.add('codex')
        if k.startswith('.agents/agents/'):want.add('antigravity')
        if k=='CLAUDE.md' or k.startswith('.claude/'):want.add('claude')
    return sorted(want)
def with_runtime(profile,source,files=()):
    check(profile.get('execution','single') in ('single','multi'),'execution must be single or multi')
    return dict(profile,_providers=providers_of(profile,files),_owned=source=='project')
def render(c,profile):
    out={}
    prov=profile.get('_providers') or providers_of(profile)
    def add(k,b):
        check(k not in out,'collision '+k)
        b=b.encode() if isinstance(b,str) else b
        out[k]=b.replace(b'\r\n',b'\n') if k.rsplit('.',1)[-1] in ('md','yaml','toml','json','py') else b
    def tree(d,base,md=False):
        for p in d.rglob('*'):
            if p.is_file() and (not md or p.suffix=='.md'):
                b=safe(p).replace(b'../../../.claude/CLAUDE.md',b'../../../.ai/engineering.md')
                add(base+'/'+p.relative_to(d).as_posix(),b)
    frag=read(T/('AGENTS.multi.md' if profile.get('execution')=='multi' else 'AGENTS.single.md')).strip()
    model_routing = ''
    if profile.get('automatic_model_routing') is True:
        model_routing = ('\nThe owner enabled automatic model routing for this project. Apply Automatic model '
                         'routing in .ai/policies/routing.md before assigning a necessary native subagent, and '
                         'in .ai/policies/model-routing.md before launching a fresh Task chat. '
                         'Preserve explicit overrides and all existing gates.\n')
    codex_wait = ''
    if 'codex' in prov:
        codex_wait = ('\nCodex only: wait for a long command (build, tests, lint, browser check) inside one exec call instead of '
                      'polling it. Start the script with // @exec: {"yield_time_ms": 300000}, call exec_command with yield_time_ms '
                      '30000 and, while the result has a session_id, call write_stdin with empty chars and yield_time_ms 300000 in '
                      'the same script. Start commands that may run together in that script too, and save the packet there. If exec '
                      'still returns a running cell, call wait with yield_time_ms 300000. Inspect a command that is silent for 15 '
                      'minutes. Without these tools use the longest wait yours allow.\n')
    add('AGENTS.md',read(T/'AGENTS.md').replace('@@EXECUTION@@',frag)+'\n'+read(F/'core/roles/first-mate.md')+'\nUse applicable .ai/profiles files. The framework checkout is machine-local: set CREWKIT_HOME, or git config crewkit.home, to its path.\n'+codex_wait+model_routing)
    if 'claude' in prov:
        add('CLAUDE.md',read(F/'adapters/claude/CLAUDE.md'))
        add('.claude/CLAUDE.md','Follow root AGENTS.md and .ai/engineering.md.\n')
        add('.claude/rules/global-rules.md','Apply .ai/engineering.md and .ai/policies/delivery.md.\n')
        if profile.get('protected_paths'):add('.claude/settings.json',encode({'permissions':{'ask':['Edit('+('' if x.startswith('**') else '/')+x+')' for x in profile['protected_paths']]}}))
    add('.ai/engineering.md',read(c/'engineering.md') if (c/'engineering.md').exists() else 'Use repository conventions. Confirm unconfigured commands and base before implementation.\n')
    for n in ['WORKFLOW.md','packet.json']:add('.ai/'+n,read(T/n))
    for n in ['coord.py','test_coord.py','graph.py','tools.py']:add('.ai/scripts/'+n,read(T/n))
    add('.ai/scripts/bootstrap.py',f"""import os,subprocess,sys
os.environ.setdefault('NoDefaultCurrentDirectoryInExePath','1')
home=os.environ.get('CREWKIT_HOME') or subprocess.run(['git','config','--get','crewkit.home'],capture_output=True,text=True).stdout.strip()
if not home:sys.exit('Set CREWKIT_HOME or run: git config crewkit.home <framework checkout>')
for action in ['bootstrap','doctor']:
    subprocess.run([sys.executable,os.path.join(home,'scripts','crewkit.py'),action,sys.argv[1],'--project',{profile.get('name') or c.name!r}],check=True)
""")
    tree(F/'core/policies','.ai/policies')
    for n in profile['profiles']:
        check(n in json.loads(read(F/'manifest.json'))['profiles'],'unknown profile')
        add('.ai/profiles/'+n+'.md',read(F/'profiles'/f'{n}.md'))
    registry=json.loads(read(F/'skills.lock.json'))
    if 'web' in profile['profiles']:
        for n,r in registry['web'].items():
            d=F/'core/vendor/web'/n
            verify(d,r)
            tree(d,'.ai/web/'+n,True)
    dirs=list((F/'core/skills').iterdir())
    for n in profile['skills']:
        check(re.fullmatch('[a-z0-9-]+',n),n)
        d=c/'skills'/n
        if not d.exists():d=F/'core/vendor/local'/n
        if d.parent.name!='skills' or d.parent.parent!=c:verify(d,registry['local'][n])
        dirs.append(d)
    for d in dirs:
        check(('name: '+d.name) in read(d/'SKILL.md').split('---',2)[1],d.name)
        for dest in sorted({SKILLS_OF[x] for x in prov}):tree(d,dest+'/'+d.name)
    for p in (F/'core/roles').glob('*.md'):
        n=p.stem
        if n=='first-mate':continue
        ro=n not in ('frontend','backend')
        extra=c/'roles'/p.name
        body='Follow AGENTS.md within assignment. No delegation, staging or publication. '+('Read only. ' if ro else '')+read(p)+(read(extra) if extra.exists() else '')
        for provider in prov:
            folder,suffix=AGENTS_OF[provider]
            codex=provider=='codex'
            restriction=ROLE_TOOLS[provider][0 if ro else 1]
            text=Template(read(F/'adapters'/provider/('role.'+suffix))).substitute(name=json.dumps(n),description=json.dumps(read(p).strip()),body=json.dumps(body,ensure_ascii=False) if codex else body,restriction=restriction)
            if codex:check(tomllib.loads(text)['developer_instructions']==body,n)
            add(f'{folder}/{n}.{suffix}',text)
    for b in out.values():scan(b)
    add(LOCK,encode(dict(version=read(F/'VERSION').strip(),framework=revision(),project=profile.get('name') or c.name,files={k:sha(b) for k,b in out.items()})))
    return out
def default_profile(name):
    return dict(name=name,profiles=['base'],base=None,commands={},skills=['grilling','grill-with-docs','domain-modeling'],source_roots=[],sensitive=[],publish='explicit permission')
def which_outside_cwd(name):
    """PATH lookup that never returns a file from the current directory or from a relative PATH entry. On Windows the
    stock lookup can pick a graphify.exe planted at the checkout root, and discovery would run it."""
    here=Path.cwd().resolve()
    exts=[e.lower() for e in os.environ.get('PATHEXT','.EXE;.BAT;.CMD').split(';') if e] if os.name=='nt' else ['']
    for d in os.environ.get('PATH','').split(os.pathsep):
        if not d or not Path(d).is_absolute():continue
        try:
            if Path(d).resolve()==here:continue
        except OSError:continue
        for e in ([''] if Path(name).suffix.lower() in exts else [])+exts:
            c=Path(d)/(name+e)
            if c.is_file() and os.access(c,os.X_OK):return str(c)
    return None
def tool_roots(*locks):
    """Only the operator can opt into a shared tool installation."""
    yield F
    configured = os.environ.get('CREWKIT_TOOLS_HOME')
    if not configured or not Path(configured).is_absolute():
        return
    try:
        root = Path(configured).resolve(strict=True)
        if root != F and all((root / lock).read_bytes() == (F / lock).read_bytes() for lock in locks):
            yield root
    except (OSError, RuntimeError):
        return

def find_graphify():
    """Optional tool: CREWKIT_GRAPHIFY, then git config crewkit.graphify, then PATH, then the framework venv."""
    cfg=os.environ.get('CREWKIT_GRAPHIFY') or subprocess.run(['git','config','--get','crewkit.graphify'],capture_output=True,text=True).stdout.strip()
    candidates = [cfg, which_outside_cwd('graphify')]
    for root in tool_roots('requirements.graphify.lock'):
        candidates.extend([root/'.venv/Scripts/graphify.exe', root/'.venv/bin/graphify'])
    for c in candidates:
        if c and Path(c).is_absolute() and Path(c).is_file():
            try:
                if os.environ.get('CREWKIT_GRAPHIFY_UNCHECKED') or subprocess.run([c,'--version'],capture_output=True,timeout=30).returncode==0:return Path(c)
            except (OSError,subprocess.SubprocessError):pass
    return None
def vault_of(p):
    """External backup folder and receipt path for a checkout (read-only)."""
    gd=Path(subprocess.check_output(['git','-C',p,'rev-parse','--absolute-git-dir']).decode().strip())
    key=sha((str(p)+str(gd)+str(gd.stat().st_ctime_ns if os.name=='nt' else gd.stat().st_ino)).encode())[:20]
    base=Path(os.environ.get('CREWKIT_BACKUPS') or F/'backups')
    return base/key,base/key/'current.json'
def render_at(rev,c,profile):
    """(hashes, None) of the files the framework at git revision rev renders for this profile, or (None, reason)."""
    if not isinstance(rev,str) or not re.fullmatch('[0-9a-f]{40}',rev):return None,'revision is not a full commit hash'
    s=subprocess.run(['git','-C',F,'archive','--format=tar',rev+'^{commit}'],capture_output=True,timeout=120)
    if s.returncode!=0:return None,'revision is not available in the framework repository'
    import io,tarfile
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(fileobj=io.BytesIO(s.stdout)) as tf:tf.extractall(tmp,filter='data')
        code=('import sys,json;sys.path.insert(0,sys.argv[1]+"/scripts");import crewkit;from pathlib import Path\n'
              'c=Path(sys.argv[2]);prof=json.loads(sys.stdin.read())\n'
              'print(json.dumps({k:crewkit.sha(v) for k,v in crewkit.render(c,prof).items() if k!=crewkit.LOCK}))')
        try:s=subprocess.run([sys.executable,'-I','-c',code,tmp,str(c)],input=json.dumps(profile),capture_output=True,text=True,cwd=tmp,timeout=120)   # -I and cwd=tmp: nothing from the project directory can be imported
        except (OSError,subprocess.SubprocessError) as e:return None,str(e)[:80]
    return (json.loads(s.stdout),None) if s.returncode==0 else (None,re.sub(r'[^ -~]',' ',s.stderr.strip()[-80:]))
def advanced(p,lock,receipt,profile=None,c=None):
    """A lock that differs from the external receipt is accepted only as a verified step forward: same project, both
    from clean framework revisions, the lock's revision a descendant of the receipt's in the framework repository
    and every tracked AI file on disk equal to the hash the new lock records. Anything else (hand edits, a downgrade,
    a dirty framework, local changes) stays an error. Returns a short description, or None."""
    try:new=json.loads(lock);old=json.loads(receipt)
    except (TypeError,ValueError):return None
    if not isinstance(new,dict) or not isinstance(old,dict) or not isinstance(new.get('framework'),dict) or not isinstance(old.get('framework'),dict) or not isinstance(new.get('files'),dict) or not isinstance(old.get('files'),dict) or not new.get('project') or new.get('project')!=old.get('project'):return None
    n,o=new.get('framework') or {},old.get('framework') or {}
    nr,orr=n.get('revision'),o.get('revision')
    if n.get('dirty') or o.get('dirty') or not nr or not orr or nr==orr or not all(re.fullmatch('[0-9a-f]{40}',x) for x in (nr,orr)):return None
    here=revision()   # the lock must be reproducible: it is the installed clean framework's render, or equals the render of its own recorded revision
    if here['dirty'] or not here['revision']:return None
    if here['revision']==nr:
        # Sync may repair known files, but a forward lock cannot authorize deleting extra paths.
        want=render_at(nr,c,profile)[0] if profile is not None and c is not None else None
        if want is None or not new['files'].keys() <= want.keys():return None
    else:
        if subprocess.run(['git','-C',F,'merge-base','--is-ancestor',nr,here['revision']],capture_output=True).returncode:return None   # the installed framework must not be older than the lock
        want=render_at(nr,c,profile)[0] if profile is not None and c is not None else None
        if want is None or want!=new['files']:return None
    if subprocess.run(['git','-C',F,'merge-base','--is-ancestor',orr,nr],capture_output=True).returncode:return None
    changed=0
    for k,h in new['files'].items():
        try:b=safe(p/k)
        except (ValueError,OSError):return None
        if b is None:return None      # a tracked file that is gone is a local change, not a step forward
        lf=b.replace(b'\r\n',b'\n')
        if h not in (sha(b),sha(lf),sha(lf.replace(b'\n',b'\r\n'))):return None
        changed+=old.get('files',{}).get(k)!=h
    return f'framework {orr[:7]} -> {nr[:7]}, {changed} tracked files changed'
def prune(vault,keep=3,stale_days=30):
    """Bounded retention after a successful sync: newest valid backups, anything marked with a file
    named keep, never the last valid one. Also drops other backup keys whose checkout is gone or that
    are old and unmarked (scratch clones, test fixtures)."""
    snaps=sorted((d for d in vault.iterdir() if d.is_dir() and re.fullmatch(r'\d{8}-\d{12}',d.name)),key=lambda d:d.name)
    valid=[d for d in snaps if (d/'diff.json').exists()]
    keepers=set(valid[-keep:])|{d for d in snaps if (d/'keep').exists()}
    for d in snaps:
        if d not in keepers and (d in valid or (valid and d.name<valid[-1].name)):shutil.rmtree(d)
    now=time.time()
    for d in vault.parent.iterdir():
        if d==vault or not d.is_dir() or now-d.stat().st_mtime<86400 or any(d.glob('*/keep')) or (d/'keep').exists():continue
        root=d/'root.txt'
        gone=not Path(root.read_text(encoding='utf8')).exists() if root.exists() else now-d.stat().st_mtime>stale_days*86400
        if gone:shutil.rmtree(d)
def revision():
    """Framework git revision recorded in each project lock; dirty means uncommitted framework edits."""
    try:
        sha_=subprocess.check_output(['git','-C',F,'rev-parse','HEAD'],stderr=subprocess.DEVNULL).decode().strip()
        dirty=bool(subprocess.check_output(['git','-C',F,'status','--porcelain']).decode().strip())
        return dict(revision=sha_,dirty=dirty)
    except (subprocess.CalledProcessError,FileNotFoundError):
        return dict(revision=None,dirty=True)
def verify(d,r):
    check({p.relative_to(d).as_posix():sha(safe(p)) for p in d.rglob('*') if p.is_file()}==r['hashes'],'vendor drift '+str(d))
def write(path,b):
    if b is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as t:t.write(b)
    os.replace(t.name,path)
def line_endings(b):
    lf=b.replace(b'\r\n',b'\n')
    return b,lf,lf.replace(b'\n',b'\r\n')
def installed(p,files):
    """True when every file of the lock is present and differs from it by line endings at most."""
    return all((b:=safe(p/k)) is not None and h in map(sha,line_endings(b)) for k,h in files.items())
def check_key(k):
    """A managed path: on the list below and inside the project."""
    check(k in ('AGENTS.md','CLAUDE.md',LOCK,LEGACY_LOCK,'.claude/CLAUDE.md','.claude/rules/global-rules.md','.claude/settings.json','.ai/engineering.md','.ai/project.json','.ai/WORKFLOW.md','.ai/packet.json') or k.startswith(('.ai/scripts/','.ai/profiles/','.ai/web/','.ai/policies/','.agents/skills/','.agents/agents/','.claude/skills/','.codex/agents/','.claude/agents/')),k)
    check('..' not in Path(k).parts and ':' not in k and '\\' not in k,k)
CORE={'AGENTS.md','.ai/engineering.md','.ai/scripts/bootstrap.py','.ai/scripts/coord.py'}
def check_untracked(git):
    check(not git('ls-files','--','.ai/claims','.ai/tasks','.ai/cache','.ai/artifacts','.claude/settings.local.json','.claude/worktrees'),'machine-local AI files are tracked, untrack them first')
def check_ignored(p):
    bad=unignored(p,list(LOCAL.values()))
    check(not bad,'configure local git info/exclude (run prepare) so machine-local AI paths stay untracked '+str(bad[:3]))
def run(a):
    p=Path(a.root).resolve()
    def git(*args):return subprocess.check_output(['git','-C',p,*args]).decode().strip()
    check(Path(git('rev-parse','--show-toplevel')).resolve()==p,'run on checkout root')
    if a.action=='prepare':
        common=Path(git('rev-parse','--path-format=absolute','--git-common-dir')).resolve()
        target=common/'info/exclude'
        current=safe(target) or b''
        need=set(unignored(p,list(LOCAL.values())))
        missing=[s for s,probe in LOCAL.items() if probe in need and s.encode() not in current.splitlines()]
        print('local-only paths to ignore (shared AI config stays tracked)',missing)
        if missing and not a.dry_run:
            with target.open('ab') as stream:stream.write(('\n'+'\n'.join(missing)+'\n').encode())
        return
    check(a.action!='bootstrap' or os.environ.get('CREWKIT_ALLOW_TEMP') or not is_temp(F),'CrewKit is installed in a temporary directory, so its backups and receipts would be lost; clone it to a durable folder such as ~/crewkit/crewkit-engine')
    vault,receipt=vault_of(p)
    lock=safe(p/LOCK)
    legacy=safe(p/LEGACY_LOCK) if lock is None else None
    if legacy:lock=legacy
    for k in json.loads(lock)['files'] if lock else ():check_key(k)   # before any path from the lock is read or written
    step=None
    attach=bool(lock) and not receipt.exists()
    behind=False
    if attach:
        eol={}
        for k,h in json.loads(lock)['files'].items():
            if not (p/k).exists():continue
            b=safe(p/k)
            lf=b.replace(b'\r\n',b'\n')
            check(h in (sha(b),sha(lf),sha(lf.replace(b'\n',b'\r\n'))),'tracked AI files differ from their lock, inspect before attaching '+k)
            if sha(b)!=h:eol[k]=sha(b)
        if a.action!='doctor' and not a.dry_run:
            write(receipt,lock)
            print('attached tracked configuration')
    else:
        behind=lock!=safe(receipt)
    old=json.loads(lock) if lock else {}
    if attach:old['files']={k:eol.get(k,h) for k,h in old['files'].items() if (p/k).exists()}
    name=a.project or old.get('project',p.name)
    check(re.fullmatch('[A-Za-z0-9_-][A-Za-z0-9_.-]*',name),'invalid profile')
    c=source_dir(name,p)
    if a.action=='bootstrap' and not a.dry_run and not (p/'.ai/project.json').exists():write(p/'.ai/project.json',encode(default_profile(name)))
    if a.action in ('bootstrap','sync') and not a.dry_run:remember_home(p);remember_workspace(p)
    profile,source=load_profile(name,p,old.get('files',{}))
    profile=with_runtime(profile,source,json.loads(lock)['files'] if lock else {})   # every key of the lock: a missing role folder must not drop its provider
    if behind:
        step=advanced(p,lock,safe(receipt),profile,c)
        check(step,'lock differs from external receipt, inspect before sync')
        print('lock is a verified step forward of the receipt:',step)
    expected=old.get('files',{}).copy()
    if a.action=='adopt':
        check(not lock and name==p.name and (c/'inventory.json').exists(),'adoption requires original inventory')
        expected=json.loads(read(c/'inventory.json'))
    if a.action=='rollback':
        check(re.fullmatch('[0-9-]+',a.backup or ''),'supply backup id')
        folder=vault/a.backup
        diff=json.loads(read(folder/'diff.json'))
        if '.ai/scripts/coord.py' in diff:
            root=Path(git('worktree','list','--porcelain','-z').split('\0')[0][9:])
            claims=root/'.ai/claims/active.json'
            if claims.exists():
                check(all(r['agent'] in ('codex','claude') for r in json.loads(read(claims)).values()),'cannot downgrade while session claims exist')
        desired={k:safe(folder/'before'/k) for k in diff}
        check(all(sha(b)==diff[k]['before'] for k,b in desired.items()),'damaged backup')
        expected={k:v['after'] for k,v in diff.items()}
    else:
        expected.pop('.ai/project.json',None)
        desired=render(c,profile)
        if legacy:expected[LEGACY_LOCK]=sha(legacy)
        elif lock:expected[LOCK]=sha(lock)
        for k in expected:desired.setdefault(k,None)
        for base in ['.agents/skills','.claude/skills','.codex/agents','.claude/agents']+(['.agents/agents'] if 'antigravity' in profile['_providers'] else []):
            for f in (p/base).rglob('*'):
                if f.is_file() and f.relative_to(p).as_posix() not in desired:
                    raise ValueError('unmanaged discovery file, merge first '+str(f))
    check_ignored(p)
    files=old.get('files',{})
    unlisted=[k for k in desired if k not in expected and k!='.ai/project.json' and (p/k).exists()]
    if a.action=='bootstrap' and lock and not legacy and CORE<=files.keys() and not unlisted and installed(p,json.loads(lock)['files']):
        # A clone or worktree keeps the revision its branch tracks. Only sync moves it to this framework's revision.
        check_untracked(git)
        endings={k:next(v for v in line_endings(safe(p/k)) if sha(v)==h) for k,h in json.loads(lock)['files'].items() if sha(safe(p/k))!=h}
        if not a.dry_run:
            for k,b in endings.items():write(p/k,b)
            write(vault/'root.txt',str(p).encode())
            write(receipt,lock)
        print(len(endings),'changes, kept the tracked configuration; run sync to update it to this framework')
        return
    changes={}
    for k,b in desired.items():
        check_key(k)
        before=safe(p/k)
        check(sha(before)==expected.get(k),'local change, merge first '+k)
        if before!=b:
            if before:scan(before)
            changes[k]=dict(before=sha(before),after=sha(b))
    print(len(changes),'changes')
    if not changes:
        if step and not a.dry_run and a.action!='doctor':write(receipt,lock)   # the verified lock becomes the new receipt
        return
    if a.dry_run:
        print(encode(changes).decode())
        return
    check_untracked(git)
    backup=vault/datetime.datetime.now().strftime('%Y%m%d-%H%M%S%f')
    backup.mkdir(parents=True)
    write(vault/'root.txt',str(p).encode())
    print('backup',backup)
    for k,v in changes.items():
        b=safe(p/k)
        check(sha(b)==v['before'],'concurrent edit '+k)
        if b is not None:write(backup/'before'/k,b)
    write(backup/'diff.json',encode(changes))
    done=[]
    try:
        for k,v in changes.items():
            check(sha(safe(p/k))==v['before'],'concurrent edit '+k)
            write(p/k,desired[k])
            done.append(k)
        write(receipt,safe(p/LOCK))
    except BaseException:
        for k in reversed(done):
            if sha(safe(p/k))==changes[k]['after']:write(p/k,safe(backup/'before'/k))
        raise
    prune(vault)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['prepare','bootstrap','adopt','sync','update','rollback','doctor','tools','dashboard','agy','gate'])
    parser.add_argument('root')
    parser.add_argument('state',nargs='?',choices=['on','off','apply','status'],help='gate only')
    parser.add_argument('--project')
    parser.add_argument('--backup')
    parser.add_argument('--dry-run',action='store_true')
    parser.add_argument('--deep',action='store_true')
    parser.add_argument('--json',action='store_true')
    parser.add_argument('--workflow')
    parser.add_argument('--prepare')
    parser.add_argument('--yes',action='store_true')
    parser.add_argument('--open',action='store_true')
    parser.add_argument('--watch',action='store_true')
    parser.add_argument('--stop',action='store_true')
    parser.add_argument('--shortcut',metavar='FOLDER')
    parser.add_argument('--model')
    parser.add_argument('--brief',metavar='FILE')
    parser.add_argument('--git',action='store_true')
    args=parser.parse_args()
    if args.state and args.action!='gate':parser.error(f'{args.state} belongs to the gate action')
    if args.action=='gate':
        import gate
        sys.exit(gate.main(Path(args.root).resolve(),args.state or 'status',args.dry_run))
    if args.action=='doctor':
        import infra
        sys.exit(infra.main(Path(args.root).resolve(),args.project,args.deep,args.json,args.workflow))
    if args.action=='tools':
        import tools
        sys.exit(tools.main(Path(args.root).resolve(),args))
    if args.action=='dashboard':
        import dashboard
        sys.exit(dashboard.main(Path(args.root).resolve(),args.watch,args.open,args.stop,args.shortcut))
    if args.action=='agy':
        import agy
        sys.exit(agy.main(Path(args.root).resolve(),args))
    from contextlib import ExitStack
    sys.path.insert(0,str(T))
    from coord import locked
    with ExitStack() as stack:
        if args.action=='rollback':
            root=Path(subprocess.check_output(['git','-C',args.root,'worktree','list','--porcelain','-z'],text=True).split('\0')[0][9:])
            if (root/'.ai/claims').is_dir():stack.enter_context(locked(root/'.ai/claims'))
        stack.enter_context(locked(F))
        run(args)

