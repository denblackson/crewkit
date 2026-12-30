"""Read-only CrewKit infrastructure doctor, run through `crewkit.py doctor [--deep] [--json]`.

Writes nothing: no locks, no repairs, no git config. Optional integrations never raise the exit code.
"""
from pathlib import Path
import json,os,re,shutil,socket,subprocess,sys,tomllib
import crewkit
F=crewkit.F
PASS,WARN,FAIL,SKIP='PASS','WARN','FAIL','SKIP'
READ_ONLY_ROLES={'explorer','architect','reviewer','security'}
SKILL_DIRS=('.agents/skills','.claude/skills')
MACHINE_PATH=re.compile(rb'[A-Za-z]:[\\/]+Users[\\/]|/c/Users/|/home/[a-z][\w.-]*/|/Users/[A-Za-z][\w.-]*/')

def check_id_error(i):return f'{i}: an optional check may report PASS, WARN or SKIP only; a FAIL belongs in a separate required check'
class Report:
    def __init__(s):s.rows=[]
    def add(s,id,component,status,evidence='',expected='',actual='',fix='',required=True,kind=None):
        if not required and status==FAIL:raise ValueError(check_id_error(id))
        s.rows.append(dict(id=id,component=component,required=required,status=status,evidence=evidence,expected=expected,actual=actual,remediation=fix,kind=kind))
    def summary(s):return {k:sum(r['status']==k for r in s.rows) for k in (PASS,WARN,FAIL,SKIP)}

def readiness(rows):
    """Deterministic result from the doctor rows. FAIL blocks. A WARN is a limitation unless its row is
    marked kind 'expected' (normal state of a fresh install) or 'advice' (recommendation); SKIP never counts."""
    if any(x['status']==FAIL for x in rows):return 'BLOCKED'
    return 'READY WITH LIMITATIONS' if any(x['status']==WARN and not x.get('kind') for x in rows) else 'READY'
def git(p,*a):
    r=subprocess.run(['git','--no-optional-locks','-C',str(p),*a],capture_output=True,text=True)
    return r.returncode,r.stdout.strip()
def jload(path):return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def meta(text):
    parts=text.replace('\r\n','\n').split('---',2)
    if len(parts)<3 or parts[0].strip():return {}
    return {k.strip():v.strip() for k,_,v in (l.partition(':') for l in parts[1].splitlines()) if _}
def norm(path):return os.path.normcase(os.path.realpath(str(path)))
def short(items,n=4):return ', '.join(map(str,list(items)[:n]))+(' ...' if len(items)>n else '')

def behind(lock):
    """True when the lock records an older revision of this framework, so an update is waiting for sync."""
    rev=(lock.get('framework') or {}).get('revision');rc,head=git(F,'rev-parse','HEAD')
    return rc==0 and bool(re.fullmatch('[0-9a-f]{40}',str(rev))) and rev!=head and git(F,'merge-base','--is-ancestor',rev,head)[0]==0

def check_framework(r,lock,stale=None):
    ver=(F/'VERSION').read_text().strip()
    man=jload(F/'manifest.json').get('version')
    r.add('FW01','framework',PASS if ver==man==lock.get('version') else WARN if ver==man and behind(lock) else FAIL,f'VERSION {ver}, manifest {man}, lock {lock.get("version")}','all three equal',f'{ver}/{man}/{lock.get("version")}','Run sync; if VERSION and manifest.json differ, fix the framework first.')
    rc,head=git(F,'rev-parse','HEAD')
    if crewkit.is_temp(F) and not os.environ.get('CREWKIT_ALLOW_TEMP'):r.add('FW06','framework',WARN,'this CrewKit installation is inside the temporary directory','durable installation','temporary','Clone CrewKit to a durable folder such as ~/crewkit/framework and point crewkit.home at it; backups and receipts here can be lost.')
    fw=lock.get('framework',{})
    rev=fw.get('revision')
    have=rc==0 and bool(rev) and subprocess.run(['git','-C',str(F),'cat-file','-e',rev+'^{commit}'],capture_output=True).returncode==0
    if rc!=0:r.add('FW02','framework',SKIP,'framework is not a git repository','framework git history','none','Initialize the framework repository.')
    elif not rev:r.add('FW02','framework',WARN,'lock records no installed framework revision','installed revision recorded','missing','Run sync to record the framework revision.')
    elif not have:r.add('FW02','framework',FAIL,'installed revision '+rev[:12]+' is not in the framework repository','installed revision exists','not found','Restore the framework history or run sync from the intended framework checkout.')
    else:r.add('FW02','framework',PASS,'installed revision '+rev[:12]+' exists in the framework repository','installed revision exists','found')
    if have:
        if rev==head:r.add('FW05','framework',PASS,'installed revision equals framework HEAD '+head[:12],'installed revision known against HEAD','current')
        elif git(F,'merge-base','--is-ancestor',rev,head)[0]!=0:
            r.add('FW05','framework',WARN,f'installed {rev[:12]} is not an ancestor of framework HEAD {head[:12]}: history diverged','installed revision is part of HEAD history','diverged','Review the framework history, then run sync to move to HEAD.')
        else:
            ahead=git(F,'rev-list','--count',rev+'..'+head)[1]
            if stale:r.add('FW05','framework',WARN,f'framework has {ahead} newer commit(s) that change generated files: '+short(sorted(stale)),'generated files equal the installed revision','update available','Run crewkit.py sync --dry-run, review, then sync.')
            else:r.add('FW05','framework',PASS,f'framework has {ahead} newer commit(s) since installed {rev[:12]}; none change generated files','generated files equal the installed revision','newer commit(s), no generated change','Optional: run sync to record the newer revision.')
    if rc==0:
        dirty=bool(git(F,'status','--porcelain')[1])
        r.add('FW03','framework',WARN if dirty else PASS,'framework has uncommitted edits' if dirty else 'framework tree is clean','clean framework','dirty' if dirty else 'clean','Commit framework edits so the lock identifies one reproducible revision.' if dirty else '')
        if fw.get('dirty'):r.add('FW04','framework',WARN,'installed files were generated from a dirty framework','generated from a clean revision','dirty','Commit the framework, then run sync.')

def check_locks(r):
    import tools
    bad=[]
    for lock in sorted({t['install']['lock'] for t in tools.REG['tools'].values() if 'lock' in t.get('install',{})}):bad+=[f'{lock}: {x}' for x in tools.unhashed(lock)]
    r.add('FW07','framework',WARN if bad else PASS,'dependency locks without sha256 hashes: '+short(bad) if bad else 'every locked dependency is pinned with sha256 hashes','exact pins with sha256 hashes',f'{len(bad)} without','Restore the reviewed lock; pip refuses it with --require-hashes until every entry has a hash.' if bad else '',required=False)

def check_installed_revision(r,lock,name,profile,c):
    """Files recorded in the lock must equal what the INSTALLED framework revision renders."""
    fw=lock.get('framework',{});rev=fw.get('revision')
    def skip(why,fix=''):r.add('LK06','lock',SKIP,why,'lock equals the installed revision render','not verified',fix)
    if not rev:return skip('no installed revision recorded','Run sync to record it.')
    if fw.get('dirty'):return skip('installed from a dirty framework, so the revision cannot reproduce the files','Commit the framework, then run sync.')
    want,why=crewkit.render_at(rev,c,profile)
    if want is None:return skip('installed revision could not be rendered: '+why if 'available' not in why else 'installed revision is not available in the framework repository')
    have=lock.get('files',{})
    diff=sorted(k for k in set(want)|set(have) if want.get(k)!=have.get(k))
    r.add('LK06','lock',FAIL if diff else PASS,f'lock equals the render of installed revision {rev[:12]} ({len(have)} files)' if not diff else 'lock differs from installed revision '+rev[:12]+': '+short(diff),'every locked hash equals the installed revision render',f'{len(diff)} differ','The lock or its files were not produced by that framework revision. Inspect, restore from git, or re-run sync.')

def check_lock(r,p,lock,desired):
    files=lock.get('files',{})
    modified,missing,eol=[],[],[]
    for k,h in files.items():
        f=p/k
        if not f.is_file():missing.append(k);continue
        b=f.read_bytes()
        lf=b.replace(b'\r\n',b'\n')
        if crewkit.sha(b)==h:continue
        (eol if h in (crewkit.sha(lf),crewkit.sha(lf.replace(b'\n',b'\r\n'))) else modified).append(k)
    r.add('LK01','lock',FAIL if modified or missing else PASS,f'{len(files)} managed files verified' if not (modified or missing) else f'modified: {short(modified)}; missing: {short(missing)}','every managed file matches its lock hash',f'{len(modified)} modified, {len(missing)} missing','Do not edit generated files. Move approved edits into the framework source, restore the file from git, run sync.')
    if eol:r.add('LK02','lock',WARN,'line-ending drift only: '+short(eol),'files stored with LF',f'{len(eol)} differ by CRLF','Add core/templates/gitattributes.snippet to .gitattributes and re-checkout, or run sync.')
    if desired is None:return None
    stale=[k for k in set(desired)|set(files) if k!=crewkit.LOCK and crewkit.sha(desired.get(k))!=files.get(k)]
    r.add('LK03','lock',WARN if stale else PASS,'lock differs from the canonical render: '+short(sorted(stale)) if stale else 'lock equals the canonical render','sync would make 0 changes',f'{len(stale)} pending changes','Run crewkit.py sync --dry-run, then sync.')
    unmanaged=[f.relative_to(p).as_posix() for b in ('.agents/skills','.claude/skills','.codex/agents','.claude/agents')+(('.agents/agents',) if any(k.startswith('.agents/agents/') for k in desired) else ()) for f in (p/b).rglob('*') if f.is_file() and f.relative_to(p).as_posix() not in desired and f.relative_to(p).as_posix() not in files]
    r.add('LK04','lock',FAIL if unmanaged else PASS,'unmanaged discovery files: '+short(unmanaged) if unmanaged else 'no unmanaged discovery files','only managed files under discovery paths',f'{len(unmanaged)} unmanaged','Move the file into the framework source or delete it, then sync.')
    return stale

def check_skills(r,p,profile,gov,reg,tracked=None):
    # tracked: the lock's files when an update is waiting. A skill the update adds is reported by LK03 and FW05, not as missing.
    dirs=sorted({crewkit.SKILLS_OF[x] for x in profile['_providers']})
    required=[d.name for d in (F/'core/skills').iterdir() if d.is_dir() and (tracked is None or any(f'{x}/{d.name}/SKILL.md' in tracked for x in dirs))]
    names=required+[n for n in profile.get('skills',[]) if n not in required]
    bad,invalid={},[]
    texts={}
    for n in names:
        for base in dirs:
            f=p/base/n/'SKILL.md'
            if not f.is_file():bad.setdefault(n,[]).append(base);continue
            text=f.read_text(encoding='utf8')
            texts[(base,n)]=text
            m=meta(text)
            if m.get('name')!=n or not m.get('description'):invalid.append(f'{base}/{n}')
    miss_req=[n for n in required if n in bad]
    r.add('SK01','skills',FAIL if miss_req else PASS,'missing CrewKit skills: '+short(miss_req) if miss_req else f'{len(required)} CrewKit skills present for {"/".join(profile["_providers"])}','all CrewKit skills in the configured provider directories',f'{len(miss_req)} missing','Run sync to regenerate the provider skill directories.')
    miss_proj=[n for n in bad if n not in required]
    r.add('SK02','skills',FAIL if miss_proj else PASS,'missing project skills: '+short(miss_proj) if miss_proj else f'{len(names)-len(required)} project skills present','project.json skills installed',f'{len(miss_proj)} missing','Run sync, or remove the skill from the project profile.')
    r.add('SK03','skills',FAIL if invalid else PASS,'invalid skill metadata: '+short(invalid) if invalid else 'frontmatter name and description valid','name equals directory and description is non-empty',f'{len(invalid)} invalid','Fix the SKILL.md frontmatter in the canonical source and sync.')
    local=reg.get('local',{})
    own=crewkit.source_dir(profile['name'],p)/'skills'
    unreg=[n for n in profile.get('skills',[]) if n not in local and not (own/n).is_dir()]
    drift=[]
    for n in profile.get('skills',[]):
        if n in local and not (own/n).is_dir():
            try:crewkit.verify(F/'core/vendor/local'/n,local[n])
            except Exception:drift.append(n)
    r.add('SK04','skills',FAIL if unreg or drift else PASS,'project skills registered, source hashes match' if not (unreg or drift) else f'unregistered: {short(unreg)}; source drift: {short(drift)}','project skills registered with matching source hashes',f'{len(unreg)} unregistered, {len(drift)} drifted','Update skills.lock.json after reviewing the diff, or restore the vendored source.')
    verdicts={n:v[0] for n,v in gov.get('skills',{}).items()}
    unclassified=[n for n in local if n not in verdicts]
    r.add('SK05','skills',WARN if unclassified else PASS,'unclassified library skills: '+short(unclassified) if unclassified else f'{len(local)} library skills classified','every library skill has a governance verdict',f'{len(unclassified)} unclassified','Add them to skill-governance.json.')
    installed_extra=[n for n in profile.get('skills',[]) if verdicts.get(n) in ('conflicting','redundant','unnecessary','unavailable')]
    r.add('SK06','skills',FAIL if installed_extra else PASS,'governance blocks installed skills: '+short(installed_extra) if installed_extra else 'installed skills are all required or on-demand','no conflicting skill mirrored',f'{len(installed_extra)} blocked','Remove them from project.json skills and sync.')
    installed=set(names)
    refs={}
    for (base,n),text in texts.items():
        for dep in re.findall(r'Skill tool with "([a-z0-9-]+)"',text):
            if dep not in installed:refs.setdefault(n,set()).add(dep)
    r.add('SK07','skills',WARN if refs else PASS,'unresolved skill references: '+short([f'{k}->{sorted(v)}' for k,v in refs.items()]) if refs else 'skill references resolve to installed skills','referenced skills are installed',f'{len(refs)} skills with gaps','Install the referenced skill, or drop the reference in the canonical source.')
    route=[n for n in ('grilling','grill-with-docs','domain-modeling') if n not in installed]
    r.add('SK08','skills',WARN if route else PASS,'discussion-route skills not installed: '+short(route) if route else 'discussion-route skills (grilling, grill-with-docs, domain-modeling) are installed','routing.md discussion routes can run','missing '+', '.join(route) if route else 'none','Add them to skills in .ai/project.json and run sync.')
    trees=[{f.relative_to(p/b).as_posix():crewkit.sha(f.read_bytes()) for f in (p/b).rglob('*') if f.is_file()} for b in dirs]
    diff=[k for k in set(trees[0])|set(trees[-1]) if trees[0].get(k)!=trees[-1].get(k)] if len(trees)==2 else []
    if len(trees)==2:r.add('PR01','providers',FAIL if diff else PASS,'skill trees differ: '+short(sorted(diff)) if diff else 'provider skill trees are identical','.agents/skills equals .claude/skills',f'{len(diff)} differ','Do not edit either tree. Restore from git and run sync.')

def check_agents(r,p,prov,tracked=None):
    roles=[x.stem for x in (F/'core/roles').glob('*.md') if x.stem!='first-mate' and (tracked is None or any(f'{d}/{x.stem}.{e}' in tracked for d,e in crewkit.AGENTS_OF.values()))]
    missing,perm,drift,badfmt=[],[],[],[]
    if tracked is not None and not any(k.startswith('.agents/agents/') for k in tracked):prov=[x for x in prov if x!='antigravity']   # sync has not added it yet, LK03 reports that
    several=len(prov)>1
    for n in roles:
        at={x:p/crewkit.AGENTS_OF[x][0]/f'{n}.{crewkit.AGENTS_OF[x][1]}' for x in prov}
        if not all(f.is_file() for f in at.values()):missing.append(n);continue
        try:
            t=tomllib.loads(at['codex'].read_text(encoding='utf8')) if 'codex' in prov else None
            md={x:meta(at[x].read_text(encoding='utf8')) for x in prov if x!='codex'}
        except Exception:badfmt.append(n);continue
        if (t is not None and not all(t.get(k) for k in ('name','description','developer_instructions'))) or any(not m.get('name') or not m.get('description') for m in md.values()):badfmt.append(n);continue
        bodies={at[x].read_text(encoding='utf8').replace('\r\n','\n').split('---',2)[2].strip() for x in md}
        if t is not None:bodies.add(t['developer_instructions'].replace('\r\n','\n').strip())
        if len(bodies)>1:drift.append(n)
        ro=n in READ_ONLY_ROLES
        if t is not None and (t.get('sandbox_mode')=='read-only')!=ro:perm.append(n)
        for x,m in md.items():
            read,write=({'Read','Grep','Glob'},{'Edit','Write'}) if x=='claude' else ({'read_file','send_message'},{'edit_file','write_file'})
            tools={v.strip() for v in m.get('tools','').strip('[]').split(',') if v.strip()}
            if ((ro and tools!=read) or (not ro and not write<=tools)) and n not in perm:perm.append(n)
    extra=[f.name for d,e in (crewkit.AGENTS_OF[x] for x in prov) for f in (p/d).glob('*.'+e) if f.stem not in roles]
    label=' and '.join(x.capitalize() for x in prov)
    r.add('AG01','agents',FAIL if missing or badfmt else PASS,f'all roles have valid {label} definitions' if not (missing or badfmt) else f'missing adapters: {short(missing)}; invalid: {short(badfmt)}',f'every role has valid {label} definitions',f'{len(missing)} missing, {len(badfmt)} invalid','Run sync to regenerate the agent files.')
    r.add('AG02','agents',FAIL if perm else PASS,'permissions differ from the role contract: '+short(perm) if perm else 'read-only roles are read-only, writers can edit','explorer, architect, reviewer, security read-only; backend, frontend can edit',f'{len(perm)} wrong','Restore the agent files and sync.')
    if several:r.add('AG03','providers',FAIL if drift else PASS,'adapter instructions differ: '+short(drift) if drift else label+' role instructions are identical','same body in every adapter',f'{len(drift)} differ','Restore the generated agent files and sync.')
    if extra:r.add('AG04','agents',WARN,'agent files without a canonical role: '+short(extra),'only canonical roles','extra files','Add the role to core/roles or remove the file.')
    cfg=p/'.codex/config.toml'
    if cfg.exists():
        try:tomllib.loads(cfg.read_text(encoding='utf8'));r.add('AG05','providers',PASS,'.codex/config.toml parses')
        except Exception as e:r.add('AG05','providers',FAIL,'.codex/config.toml invalid: '+str(e)[:80],'valid TOML','parse error','Fix or remove the local Codex config.')
    if 'claude' in prov:
        cl=p/'CLAUDE.md'
        ok=cl.is_file() and '@AGENTS.md' in cl.read_text(encoding='utf8')
        r.add('AG06','providers',PASS if ok else FAIL,'CLAUDE.md imports AGENTS.md' if ok else 'CLAUDE.md missing or does not import AGENTS.md','Claude reads the canonical AGENTS.md','missing import','Run sync to regenerate CLAUDE.md.')

def check_git(r,p,lock,profile):
    rc,_=git(p,'rev-parse','--show-toplevel')
    if rc!=0:
        for i in ('GT01','GT02','GT03','GT04'):r.add(i,'git',SKIP,'not a git checkout','git checkout','none','Run inside a git checkout.')
        return
    bad=crewkit.unignored(p,list(crewkit.LOCAL.values()))
    r.add('GT01','git',FAIL if bad else PASS,'machine-local paths not ignored: '+short(bad) if bad else 'claims, tasks, cache, artifacts, local settings are ignored','machine-local AI paths ignored','not ignored: '+short(bad),'Run crewkit.py prepare, or add them to .gitignore.')
    tracked=git(p,'ls-files','--','.ai/claims','.ai/tasks','.ai/cache','.ai/artifacts','.claude/settings.local.json','.claude/worktrees')[1]
    r.add('GT02','git',FAIL if tracked else PASS,'machine-local files are tracked: '+short(tracked.split()) if tracked else 'no machine-local file is tracked','none tracked','tracked' if tracked else 'none','git rm --cached the listed files and ignore them.')
    files=list(lock.get('files',{}))
    ig=subprocess.run(['git','-C',str(p),'check-ignore','--no-index','--stdin'],input=('\n'.join(files)+'\n').encode(),capture_output=True).stdout.decode().split()
    tr=set(git(p,'ls-files')[1].splitlines())
    untracked=[k for k in files if k not in tr]
    r.add('GT03','git',FAIL if ig else (WARN if untracked else PASS),'; '.join(x for x in (f'ignored managed files: {short(ig)}' if ig else '',f'untracked managed files: {len(untracked)}' if untracked else '') if x) if ig or untracked else 'all managed files are tracked and not ignored','shared AI config tracked, never ignored',f'{len(ig)} ignored, {len(untracked)} untracked','Remove the ignore rule for shared files; commit them in a PR.' ,kind='expected' if untracked and not ig and len(untracked)==len(files) else None)
    rc,out=git(p,'check-attr','eol','--','AGENTS.md')
    ok=out.endswith('eol: lf')
    r.add('GT04','git',PASS if ok else WARN,'AGENTS.md has eol=lf' if ok else 'no eol=lf attribute for AI files','eol=lf on hash-locked files','missing','Append core/templates/gitattributes.snippet to .gitattributes.',kind='advice')
    hits=[]
    for k in files:
        if k.startswith('.ai/web/'):continue
        f=p/k
        if f.is_file():
            b=f.read_bytes()
            if MACHINE_PATH.search(b) or str(F).encode() in b or str(F).replace('\\','/').encode() in b:hits.append(k)
    r.add('GT05','git',FAIL if hits else PASS,'machine-specific paths in: '+short(hits) if hits else 'no hardcoded machine paths in managed files','portable managed files',f'{len(hits)} files','Use CREWKIT_HOME or git config crewkit.home; fix the generator in the framework.')
    sec=[]
    for k in files:
        f=p/k
        if f.is_file():
            try:crewkit.scan(f.read_bytes())
            except ValueError:sec.append(k)
    r.add('GT06','git',FAIL if sec else PASS,'possible secrets in: '+short(sec) if sec else 'no secret patterns in managed files','no secrets','none' if not sec else str(len(sec)),'Remove the secret and rotate it.')

def worktrees(p):
    rc,out=git(p,'worktree','list','--porcelain')
    items,cur=[],{}
    for line in out.splitlines()+['']:
        if not line.strip():
            if cur:items.append(cur);cur={}
            continue
        k,_,v=line.partition(' ');cur[k]=v or True
    return items

def check_coordination(r,p,profile,deep):
    wts=worktrees(p)
    if not wts:r.add('CO01','coordination',SKIP,'no worktree data','git worktree list','none','');return
    root=Path(wts[0]['worktree'])
    registered={norm(w['worktree']) for w in wts}
    orphan=[w['worktree'] for w in wts if 'prunable' in w or not Path(w['worktree']).is_dir()]
    r.add('WT01','worktrees',WARN if orphan else PASS,'orphaned registrations: '+short(orphan) if orphan else f'{len(wts)} registered worktrees all exist','no orphaned worktree registration',f'{len(orphan)} orphaned','Review, then run git worktree prune (doctor never prunes).')
    claims=root/'.ai/claims/active.json'
    if not claims.exists():r.add('CO01','coordination',PASS,'no claims registry yet');return
    try:data=jload(claims);assert isinstance(data,dict)
    except Exception:r.add('CO01','coordination',FAIL,'active.json is not a valid claims object','valid JSON object','parse error','Restore it from backup; never edit claims by hand.');return
    need={'issue','agent','status','branch','worktree','scopes'}
    badrec=[k for k,v in data.items() if not isinstance(v,dict) or not need<=set(v) or v['status'] not in ('CLAIMED','IN_PROGRESS','BLOCKED','COMPLETED')]
    r.add('CO01','coordination',FAIL if badrec else PASS,f'{len(data)} claims; malformed: {short(badrec)}' if badrec else f'{len(data)} claims well formed','valid claim records',f'{len(badrec)} malformed','Use coord.py update; never edit active.json by hand.')
    stale=[]
    for k,v in data.items():
        if k in badrec:continue
        if norm(v['worktree']) not in registered or not Path(v['worktree']).is_dir():stale.append(f'#{k} worktree')
        elif rc_ref(root,v['branch']) is False:stale.append(f'#{k} branch')
    r.add('CO02','coordination',WARN if stale else PASS,'claims with missing resources: '+short(stale) if stale else 'claimed worktrees and branches exist','claimed worktree registered, branch present',f'{len(stale)} stale','Ask the owner; release only with coord.py after verifying merge or authorization.')
    base=profile.get('base')
    merged=[]
    if base:
        for k,v in data.items():
            if k not in badrec and v['status']=='COMPLETED' and git(root,'merge-base','--is-ancestor',v['branch'],base)[0]==0:merged.append(f'#{k}')
    r.add('CO03','coordination',WARN if merged else PASS,'completed claims whose branch is merged: '+short(merged)+' (owner may release)' if merged else 'no merged completed claims awaiting release','completed claims released after merge',f'{len(merged)} releasable','Owner runs coord.py release after confirming; doctor never releases.')
    live=[(k,v) for k,v in data.items() if k not in badrec and v['status'] in ('CLAIMED','IN_PROGRESS','BLOCKED')]
    clash=[]
    for i,(ka,a) in enumerate(live):
        for kb,b in live[i+1:]:
            if any(x==y or x.startswith(y.rstrip('/')+'/') or y.startswith(x.rstrip('/')+'/') for x in a['scopes'] for y in b['scopes']):clash.append(f'#{ka}/#{kb}')
    r.add('CO04','coordination',WARN if clash else PASS,'overlapping scopes: '+short(clash) if clash else 'active claims do not overlap','disjoint active scopes',f'{len(clash)} overlaps','Coordinate with the owners before editing shared paths.')
    if deep:
        for w in wts[1:]:
            d=Path(w['worktree'])
            if d.is_dir() and not (d/'AGENTS.md').exists():r.add('WT02','worktrees',WARN,f'{d.name} has no AGENTS.md','linked worktrees carry shared AI config','missing','Check out a branch that includes the tracked AI configuration.')

def rc_ref(root,branch):
    if git(root,'show-ref','--verify','--quiet','refs/heads/'+branch)[0]==0:return True
    if git(root,'show-ref','--verify','--quiet','refs/remotes/origin/'+branch)[0]==0:return True
    return False

def check_graph(r,p):
    unsafe=[]
    cache=p/'.ai/cache/ast'
    for f in (cache/'graph.json',cache/'state.json'):
        try:
            if f.is_symlink() or (f.exists() and f.stat().st_nlink>1):unsafe.append(f.name)
        except OSError:pass
    r.add('GR03','graph',FAIL if unsafe else PASS,'unsafe cache link: '+short(unsafe) if unsafe else 'graph cache files are plain files','no symlink or hardlink in the graph cache',f'{len(unsafe)} linked','Delete the linked cache file after review and rebuild; links can redirect writes outside the checkout.')
    g=crewkit.find_graphify()
    install='Optional: python -I -m venv "%s" && "%s" -I -m pip install --only-binary :all: --require-hashes -r "%s" (about 180 MB), or put graphify on PATH, or set CREWKIT_GRAPHIFY or git config crewkit.graphify. Without it agents search the source and must say so.'%(F/'.venv',F/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python'),F/'requirements.graphify.lock')
    r.add('GR01','graph',PASS if g else SKIP,'graphify found: '+str(g) if g else 'graphify not installed (optional)','graphify on PATH, crewkit.graphify, CREWKIT_GRAPHIFY or the framework venv','missing',install,required=False)
    if not g:r.add('GR02','graph',SKIP,'graphify unavailable','fresh graph','not checked','Agents fall back to source search and report the limitation.',required=False);return
    s=subprocess.run([sys.executable,str(F/'scripts/graph.py'),'status','--json'],cwd=p,capture_output=True,text=True)
    try:v=json.loads(s.stdout)
    except ValueError:v=None
    if v is None:r.add('GR02','graph',WARN,'graph status unavailable: '+(s.stderr or s.stdout).strip()[-80:],'readable graph state','error','Fix the cache ignore rule (prepare) or rebuild with graph.py build.',required=False);return
    st=v.get('status')
    if st=='fresh':r.add('GR02','graph',PASS,'fresh: %s files, %s nodes, built from %s'%(v['coverage']['files'],v.get('nodes'),(v.get('built_commit') or '?')[:8]),'graph matches current inputs','fresh',required=False)
    elif st=='missing':r.add('GR02','graph',SKIP,'no graph built yet','fresh graph','absent','Run python .ai/scripts/graph.py ensure when a dependency-sensitive task needs it.',required=False)
    elif st=='stale':r.add('GR02','graph',WARN,'graph is stale: '+v.get('reason',''),'graph matches current inputs','stale','Run python .ai/scripts/graph.py ensure before relying on it; until then use source search and disclose that no fresh graph was used.',required=False)
    else:r.add('GR02','graph',WARN,'graph status unavailable: '+str(v.get('reason')),'readable graph state','error','Rebuild with graph.py build.',required=False)

def check_tools(r,profile):
    r.add('TL01','tools',PASS if sys.version_info>=(3,11) else FAIL,'python '+sys.version.split()[0],'python 3.11 or newer','%d.%d'%sys.version_info[:2],'Install Python 3.11+.')
    r.add('TL02','tools',PASS if crewkit.which_outside_cwd('git') else FAIL,'git on PATH' if crewkit.which_outside_cwd('git') else 'git missing','git available','missing','Install git.')
    exes=sorted({c[0] for c in profile.get('commands',{}).values() if c})
    missing=[e for e in exes if not (shutil.which(e) if os.path.dirname(e) else crewkit.which_outside_cwd(e))]
    r.add('TL03','tools',WARN if missing else PASS,'project commands need: '+short(missing) if missing else 'project command tools found: '+short(exes),'tools used by project commands exist',f'{len(missing)} missing','Install them before running verification.',required=False)

def check_plugins(r,p,gov,home,workflow=None):
    conf=gov.get('conflicting_plugins',{})
    on=[]
    isolated = os.environ.get('CREWKIT_DOCTOR_HOME')
    def profile(name, default):
        return home/default if isolated else Path(os.environ.get(name) or home/default)

    claude = profile('CLAUDE_CONFIG_DIR', '.claude')
    codex = profile('CODEX_HOME', '.codex')
    configs = (claude/'settings.json', p/'.claude/settings.json', p/'.claude/settings.local.json',
               codex/'config.toml', p/'.codex/config.toml')
    for f in configs:
        try:
            raw = f.read_text(encoding='utf-8-sig')
            toml = f.suffix == '.toml'
            plugins = (tomllib.loads(raw).get('plugins', {}) if toml else
                       json.loads(raw).get('enabledPlugins', {}))
            for key in conf:
                enabled = plugins.get(key, {}).get('enabled', False) if toml else plugins.get(key, False)
                if not isinstance(enabled, bool):
                    raise ValueError('invalid plugin setting')
                if enabled:
                    on.append(f'{key} ({f.name})')
        except FileNotFoundError:
            continue
        except (OSError, ValueError, AttributeError):
            on.append(f'unverified settings ({f.name})')
    blocking = bool(on) and workflow == 'benchmark'
    r.add('PL01','plugins',FAIL if blocking else WARN if on else PASS,'plugin conflict or unreadable settings: '+short(on) if on else 'no conflicting plugin enabled','governance-listed plugins disabled',f'{len(on)} enabled','Check provider settings and disable overlapping hooks for the benchmark. Doctor never changes plugins.',required=blocking)

def check_mcp(r,home,deep):
    if not deep:r.add('MC01','mcp',SKIP,'optional integrations are checked with --deep','n/a','not run','Run doctor --deep.',required=False);return
    cfg=home/'.claude.json'
    try:servers=jload(cfg).get('mcpServers',{}) if cfg.exists() else {}
    except Exception:servers={}
    local=[(k,v['url']) for k,v in servers.items() if isinstance(v,dict) and re.match(r'https?://(127\.0\.0\.1|localhost)[:/]',v.get('url',''))]
    if not local:r.add('MC01','mcp',SKIP,'no local MCP server configured','n/a','none','',required=False);return
    for k,u in local:
        m=re.match(r'https?://[^:/]+:?(\d*)',u);port=int(m.group(1) or 80)
        s=socket.socket();s.settimeout(1)
        try:s.connect(('127.0.0.1',port));ok=True
        except OSError:ok=False
        finally:s.close()
        r.add('MC01','mcp',PASS if ok else WARN,f'{k} listening on port {port}' if ok else f'{k} not reachable on port {port}','optional MCP reachable','unreachable','Start the application that hosts it (for example Rider). Optional, not a failure.',required=False)

def check_bootstrap(r,p,lock,deep,desired_fn):
    b=p/'.ai/scripts/bootstrap.py'
    if not b.is_file():r.add('BS01','bootstrap',FAIL,'bootstrap.py missing','generated bootstrap script','missing','Run sync.');return
    text=b.read_text(encoding='utf8')
    ok=lock.get('project','') in text and not MACHINE_PATH.search(text.encode())
    r.add('BS01','bootstrap',PASS if ok else FAIL,'bootstrap.py is portable and names the project' if ok else 'bootstrap.py embeds a local path or wrong project','portable bootstrap for '+lock.get('project',''),'not portable','Fix the generator in the framework and sync.')
    home=os.environ.get('CREWKIT_HOME') or git(p,'config','--get','crewkit.home')[1]
    r.add('BS02','bootstrap',PASS if home and norm(home)==norm(F) else WARN,'CREWKIT_HOME or crewkit.home points at this framework' if home and norm(home)==norm(F) else 'CREWKIT_HOME/crewkit.home unset or points elsewhere','resolves to '+F.name,home or 'unset','Run: git config --local crewkit.home <framework checkout>',required=False)
    if deep:
        d1,d2=desired_fn(),desired_fn()
        same=d1 is not None and {k:crewkit.sha(v) for k,v in d1.items()}=={k:crewkit.sha(v) for k,v in d2.items()}
        r.add('BS03','bootstrap',PASS if same else FAIL,'two renders are byte-identical' if same else 'render is not deterministic','deterministic render','differs','Fix nondeterminism in the framework renderer.')

def main(p,project,deep,as_json,workflow=None):
    home=Path(os.environ.get('CREWKIT_DOCTOR_HOME') or Path.home())
    r=Report()
    lockf=p/crewkit.LOCK
    rc,top=git(p,'rev-parse','--show-toplevel')
    if rc==0 and norm(top)!=norm(p):r.add('CF00','project',FAIL,f'run at the checkout root, not {p}','checkout root','subdirectory','cd to the repository root.')
    if not lockf.is_file() and (p/crewkit.LEGACY_LOCK).is_file():
        r.add('LK00','lock',FAIL,'legacy lock .ai/framework.lock.json from before the CrewKit rename','crewkit.lock.json','legacy name','Run crewkit.py sync once to migrate it.');return emit(r,p,deep,as_json,{})
    if not lockf.is_file():
        r.add('LK00','lock',FAIL,'no .ai/crewkit.lock.json','bootstrapped checkout','missing','Run crewkit.py prepare, then bootstrap.')
        return emit(r,p,deep,as_json,{})
    try:lock=jload(lockf)
    except Exception:
        r.add('LK00','lock',FAIL,'lock is not valid JSON','valid lock','parse error','Restore from git; then sync.');return emit(r,p,deep,as_json,{})
    name=project or lock.get('project') or p.name
    c=crewkit.source_dir(name,p)
    try:
        profile,source=crewkit.load_profile(name,p,lock.get('files',{}))
        profile=crewkit.with_runtime(profile,source,lock.get('files',{}))
    except Exception as e:
        r.add('PJ01','project',FAIL,'profile invalid: '+str(e)[:100],'valid profile','error','Fix .ai/project.json or the framework profile.');return emit(r,p,deep,as_json,lock)
    prov=profile['_providers']
    r.add('PJ01','project',PASS if lock.get('project')==name else FAIL,f'lock project {lock.get("project")}, profile {name}','lock and profile name match',f'{lock.get("project")}/{name}','Pass --project or fix the lock.')
    local=p/'.ai/project.json'
    if local.exists():
        try:
            lp=jload(local)
            if source=='project':r.add('PJ02','project',PASS,'.ai/project.json is the project-owned profile; execution '+profile.get('execution','single')+', providers '+'/'.join(prov))
            else:
                same=lp=={k:v for k,v in profile.items() if not k.startswith('_')}
                r.add('PJ02','project',PASS if same else WARN,'.ai/project.json equals the framework profile' if same else '.ai/project.json differs from the framework profile','generated project.json matches the profile','differs','Run sync.')
        except Exception:r.add('PJ02','project',FAIL,'.ai/project.json is invalid JSON','valid JSON','parse error','Restore it and sync.')
    else:r.add('PJ02','project',FAIL,'.ai/project.json missing','present','missing','Run sync.')
    holder={}
    def render():
        try:return crewkit.render(c,profile)
        except Exception as e:holder['err']=str(e)[:100];return None
    desired=render()
    if desired is None:r.add('LK05','lock',FAIL,'canonical sources do not render: '+holder['err'],'framework sources render cleanly','error','Fix vendor drift or the profile in the framework.')
    stale=check_lock(r,p,lock,desired)
    check_framework(r,lock,stale)
    check_installed_revision(r,lock,name,profile,c)
    try:
        vault,receipt=crewkit.vault_of(p)
        if not receipt.exists():r.add('RC01','lock',WARN,'no external receipt: this checkout is not attached yet','receipt equals lock','absent','Run crewkit.py sync once to attach a clone or linked worktree.')
        elif receipt.read_bytes()==lockf.read_bytes():r.add('RC01','lock',PASS,'external receipt matches the lock','receipt equals lock','equal','')
        else:
            step=crewkit.advanced(p,lockf.read_bytes(),receipt.read_bytes(),profile,c)
            if step:r.add('RC01','lock',WARN,'the lock is ahead of this checkout\'s receipt by a verified framework step ('+step+')','receipt equals lock','behind','Run crewkit.py sync once to accept the new lock and update the receipt.')
            else:r.add('RC01','lock',FAIL,'lock differs from the external receipt','receipt equals lock','differs','Inspect manual edits to the lock; restore it or roll back.')
    except (OSError,subprocess.CalledProcessError):r.add('RC01','lock',SKIP,'receipt check needs a git checkout','receipt','n/a','')
    reg=jload(F/'skills.lock.json')
    gov=jload(F/'skill-governance.json')
    tracked=lock.get('files',{}) if behind(lock) else None
    check_skills(r,p,profile,gov,reg,tracked)
    check_agents(r,p,prov,tracked)
    check_git(r,p,lock,profile)
    check_graph(r,p)
    check_coordination(r,p,profile,deep)
    check_tools(r,profile)
    check_locks(r)
    import tools
    if workflow and workflow not in tools.REG['workflows']:r.add('TL09','tools',FAIL,'unknown workflow '+workflow+'; known: '+', '.join(tools.REG['workflows']),'a known workflow','unknown','Use one of the listed workflows, or omit --workflow.')
    else:tools.check(r,p,profile,deep,workflow)
    check_plugins(r,p,gov,home,workflow)
    check_mcp(r,home,deep)
    check_bootstrap(r,p,lock,deep,render)
    return emit(r,p,deep,as_json,lock)

def emit(r,p,deep,as_json,lock):
    s=r.summary()
    fw=lock.get('framework',{})
    ready=readiness(r.rows)
    notes={k:[x['id'] for x in r.rows if x['status']==WARN and x.get('kind')==k] for k in ('expected','advice')}
    out=dict(project=lock.get('project'),mode='deep' if deep else 'fast',framework=dict(version=lock.get('version'),revision=fw.get('revision'),dirty=fw.get('dirty')),summary=s,readiness=ready,notes=notes,checks=r.rows)
    if as_json:print(json.dumps(out,indent=2));return 1 if s[FAIL] else 0
    for x in r.rows:
        mark=x['status']+('' if x['required'] else ' (optional)')+(f" ({x['kind']})" if x.get('kind') and x['status']==WARN else '')
        print(f"[{mark}] {x['id']} {x['component']}: {x['evidence']}")
        if x['status'] in (WARN,FAIL) and x['remediation']:print('       fix:',x['remediation'])
    print(f"doctor {'FAILED' if s[FAIL] else 'OK'} {out['mode']}: PASS {s[PASS]} WARN {s[WARN]} FAIL {s[FAIL]} SKIP {s[SKIP]}, framework {(fw.get('revision') or 'unrecorded')[:12]}{' (dirty)' if fw.get('dirty') else ''}")
    print(f"readiness: {ready}"+''.join(f"; {k}: {', '.join(v)}" for k,v in notes.items() if v))
    return 1 if s[FAIL] else 0
