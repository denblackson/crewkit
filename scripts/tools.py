"""Tool inventory: what CrewKit can use, how far each tool is verified, how to prepare it. Read-only except prepare."""
from pathlib import Path
import json,os,re,shutil,socket,subprocess,sys,tempfile
import crewkit
F=crewkit.F
REG=json.loads((F/'tools.json').read_text(encoding='utf8'))
LEVELS=REG['levels']
def exe(name):
    """PATH lookup that never returns a file planted in the project directory."""
    return crewkit.which_outside_cwd(name)
def tidy(text):
    """No local paths or user names in anything that may end up in a report or PR."""
    text=str(text).replace(str(F),'<crewkit>').replace(str(Path.home()),'~')
    return re.sub(r'(?i)[a-z]:[\\/]+users[\\/]+[^\\/\s]+','~',text)
def run(cmd,cwd=None,env=None,timeout=60):
    env={**(env or os.environ),'NoDefaultCurrentDirectoryInExePath':'1'}
    try:
        r=subprocess.run(cmd,cwd=cwd or F,env=env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
        return r.returncode,(r.stdout+r.stderr).strip()
    except (OSError,subprocess.SubprocessError) as e:return 127,str(e)[:200]
def run_split(cmd,cwd=None,env=None,timeout=60):
    """Like run, but keeps stdout apart: a warning on stderr (for example git cannot read a user ignore file) must never corrupt parsed output."""
    env={**(env or os.environ),'NoDefaultCurrentDirectoryInExePath':'1'}
    try:
        r=subprocess.run(cmd,cwd=cwd or F,env=env,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
        return r.returncode,r.stdout.strip(),r.stderr.strip()
    except (OSError,subprocess.SubprocessError) as e:return 127,'',str(e)[:200]
def venv_python():
    for root in crewkit.tool_roots('requirements.test.lock'):
        for py in (root/'.venv/Scripts/python.exe', root/'.venv/bin/python'):
            if py.is_file():
                return py
def pinned(spec,lock=None):
    if lock:
        for line in (F/lock).read_text(encoding='utf8').splitlines():
            if line.lower().startswith(spec.lower()+'=='):return line.split('==')[1].split()[0]
    return json.loads((F/'tools/package.json').read_text(encoding='utf8'))['dependencies'].get(spec)
HASHED=re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9.!+_-]*(\s+--hash=sha256:[0-9a-f]{64})+')
def unhashed(lock):
    """Requirements of a lock that are not an exact pin with sha256 hashes; an unreadable or empty lock counts as one finding."""
    try:text=(F/lock).read_text(encoding='utf8')
    except (OSError,ValueError):return [lock+' unreadable']
    lines=[x.strip() for x in re.sub(r'\\\n',' ',re.sub(r'(?m)^([ \t]*#.*?)\\+$',r'\1',text)).splitlines()]
    lines=[x for x in lines if x and not x.startswith('#')]
    return [x.split()[0] for x in lines if not HASHED.fullmatch(x)] if lines else [lock+' empty']
def clean_env():
    """What a fresh agent session has: no CrewKit variables inherited from whoever started this check."""
    return {k:v for k,v in os.environ.items() if not k.startswith('CREWKIT_') and not re.search(r'(?i)token|secret|password|api_?key',k)}
class Probe:
    def __init__(s,tid,p,deep):
        s.id,s.p,s.deep=tid,p,deep
        s.reached=-1;s.notes=[];s.functional=None
    def step(s,level,ok,note):
        """Levels are cumulative: a level counts only when every earlier one was reached."""
        if ok and s.reached==LEVELS.index(level)-1:s.reached+=1
        s.notes.append(f"{level}: {'yes' if ok else 'no'}"+(f" ({note})" if note else ''))
        return ok
    @property
    def level(s):return LEVELS[s.reached] if s.reached>=0 else 'none'
def cli(pr,exe_name,args=('--version',)):
    path=globals()['exe'](exe_name)
    pr.step('configured',True,'registered in CrewKit tools.json')
    pr.step('installed',bool(path),tidy(path) if path else 'not on PATH')
    pr.step('discoverable',bool(path),'PATH')
    rc,out=run([path,*args]) if path else (127,'')
    pr.step('executable',rc==0,out.splitlines()[0][:60] if out else '')
    return path
def probe_graphify(pr):
    local=pr.p and (pr.p/'.ai/scripts/graph.py').is_file()
    pr.step('configured',bool(local) or not pr.p,'project entry point .ai/scripts/graph.py' if local else 'framework script only; project has no entry point')
    g=crewkit.find_graphify()
    pr.step('installed',bool(g),tidy(g) if g else 'none of CREWKIT_GRAPHIFY, crewkit.graphify, PATH, framework .venv')
    if local:
        managed=(pr.p/'.ai/scripts/graph.py').read_bytes().replace(b'\r\n',b'\n')==(F/'core/templates/graph.py').read_bytes()
        if managed:
            env = clean_env()
            env['CREWKIT_HOME'] = str(F)
            for key in ('CREWKIT_TOOLS_HOME', 'CREWKIT_GRAPHIFY'):
                if key in os.environ:
                    env[key] = os.environ[key]
            rc,out,err=run_split([sys.executable,'-I','.ai/scripts/graph.py','status','--json'],cwd=pr.p,env=env)
            try:
                status = json.loads(out)
                ok = (rc in (0, 1) and status['status'] in ('fresh','stale','missing')
                      and status['available'] is True and g is not None
                      and Path(status['graphify']).samefile(g))
            except (ValueError, KeyError, TypeError, OSError):
                ok = False
            pr.step('discoverable',ok,'project entry point from a clean environment' if ok else tidy((err or out)[-90:]))
        else:pr.step('discoverable',False,'entry point differs from the managed copy; not executed (run sync)')
    else:pr.step('discoverable',bool(g),'framework route only')
    rc,out=run([str(g),'--version']) if g else (127,'')
    pr.step('executable',rc==0,tidy(out[:40]))
    if pr.deep and pr.reached==3:
        with tempfile.TemporaryDirectory() as t:
            d=Path(t)
            (d/'Producer.cs').write_text('namespace S{public class Producer{public void Send(Evt e){}} public class Evt{}}',encoding='utf8')
            (d/'Consumer.cs').write_text('namespace S{public class Consumer{public void Handle(Evt e){var p=new Producer();}}}',encoding='utf8')
            rc,out=run([str(g),'update','.','--no-cluster'],cwd=d,timeout=180)
            try:nodes=len(json.loads((d/'graphify-out/graph.json').read_text(encoding='utf8'))['nodes'])
            except (OSError,ValueError,KeyError):nodes=0
            pr.step('functional',rc==0 and nodes>0,f'built a {nodes}-node graph from a two-file fixture')
def probe_playwright(pr):
    pr.step('configured',(F/'tools/package.json').is_file(),'tools/package.json pins @playwright/cli')
    cli_exe = None
    for root in crewkit.tool_roots('tools/package.json','tools/package-lock.json'):
        modules = root/'tools/node_modules'
        cli_exe = modules/'.bin'/('playwright-cli.cmd' if os.name == 'nt' else 'playwright-cli')
        if cli_exe.is_file():
            break
        cli_exe = None
    pr.step('installed',bool(cli_exe),tidy(cli_exe) if cli_exe else 'run: python .ai/scripts/tools.py --prepare playwright-cli --yes')
    node=exe('node')
    pr.step('discoverable',bool(cli_exe and node),'framework tools folder and node on PATH' if node else 'node is missing')
    rc,out=run([str(cli_exe),'--version']) if cli_exe and node else (127,'')
    pr.step('executable',rc==0 and out.strip().endswith(pinned('@playwright/cli') or '?'),out[:40])
    if pr.deep and pr.reached==3:
        script="const {chromium}=require(process.argv[1]);(async()=>{const b=await chromium.launch();const g=await b.newPage();await g.setContent('<button onclick=\"this.textContent=\\'Done\\'\">Run</button>');await g.click('button');console.log(await g.textContent('button'));await b.close()})().catch(e=>{console.error(e.message);process.exit(1)})"
        rc,out=run([node,'-e',script,str(modules/'playwright-core')],timeout=90)
        pr.step('functional',rc==0 and out.endswith('Done'),'headless chromium from the bundled playwright-core clicked a button; the CLI itself was only run with --version' if rc==0 else 'no usable browser (install one with the CLI, needs approval): '+tidy(out[:80]))
def probe_gh(pr):
    path=cli(pr,'gh')
    if path and pr.deep and pr.reached==3:
        rc,out=run([path,'auth','status'])
        pr.step('functional',rc==0,'authenticated' if rc==0 else 'not authenticated: run gh auth login')
def probe_pyyaml(pr):
    py=venv_python()
    pr.step('configured',(F/'requirements.test.lock').is_file(),'requirements.test.lock')
    pr.step('installed',bool(py),'framework .venv' if py else 'no framework .venv')
    pr.step('discoverable',bool(py),'framework .venv')
    rc,out=run([str(py),'-c','import yaml;print(yaml.__version__)']) if py else (127,'')
    pr.step('executable',rc==0 and out==pinned('PyYAML','requirements.test.lock'),out[:40])
def probe_rider(pr):
    servers={}
    for cfg in (Path(os.environ.get('CREWKIT_DOCTOR_HOME') or Path.home())/'.claude.json',(pr.p/'.mcp.json') if pr.p else None):
        try:
            data=json.loads(cfg.read_text(encoding='utf8')) if cfg and cfg.is_file() else {}
            servers.update(data.get('mcpServers',{}) if isinstance(data,dict) else {})
        except (OSError,ValueError):pass
    hit=[(k,v.get('url','')) for k,v in servers.items() if 'rider' in str(k).lower() and isinstance(v,dict)]
    pr.step('configured',bool(hit),'MCP server entry '+hit[0][0] if hit else 'no rider entry in the user MCP config')
    pr.step('installed',bool(hit),'IDE-provided')
    ok=False
    if hit:
        host,port=rider_target(hit[0][1])
        if host in ('127.0.0.1','localhost'):
            s=socket.socket();s.settimeout(1)
            try:s.connect(('127.0.0.1',port));ok=True
            except OSError:pass
            finally:s.close()
    pr.step('discoverable',ok,'port reachable' if ok else 'IDE not listening (start the IDE and its MCP server)')
def rider_target(url):
    """Host and port of an MCP url; only a loopback host counts as the local IDE."""
    m=re.match(r'https?://([^:/]+):?(\d*)',str(url))
    return (m.group(1),int(m.group(2) or 80)) if m else ('',80)
PROBES={'graphify':probe_graphify,'playwright-cli':probe_playwright,'gh':probe_gh,'pyyaml':probe_pyyaml,'rider-mcp':probe_rider,
        'python':lambda pr:(pr.step('configured',True,''),pr.step('installed',True,sys.executable),pr.step('discoverable',True,''),pr.step('executable',sys.version_info>=(3,11),'python '+sys.version.split()[0])),
        'git':lambda pr:cli(pr,'git'),'node':lambda pr:cli(pr,'node'),'claude':lambda pr:cli(pr,'claude'),'codex':lambda pr:cli(pr,'codex'),'agy':lambda pr:cli(pr,'agy')}
def inventory(p,deep=False,only=None):
    out={}
    for tid,spec in REG['tools'].items():
        if only and tid not in only:continue
        pr=Probe(tid,p,deep)
        try:PROBES[tid](pr)
        except Exception as e:pr.notes.append('probe error: '+str(e)[:80])
        out[tid]=dict(need=spec['need'],what=spec['what'],level=pr.level,reached=pr.reached,present=any(n.startswith('executable: yes') for n in pr.notes),notes=pr.notes,fallback=spec['fallback'],for_=spec.get('for',{}),
                      agent_verified='NOT VERIFIED (needs a real provider session; see report tool evidence)',provider=spec.get('provider'))
    return out
def policy(p,tid):
    """manual (default): only report. on-demand: prepare when the task needs it, after approval. auto: prepare with `tools --prepare` when the project opted in."""
    try:
        v=json.loads((p/'.ai/project.json').read_text(encoding='utf-8-sig'))['tools'][tid]
        return v if v in ('manual','on-demand','auto') else 'manual'
    except (OSError,ValueError,KeyError,TypeError):return 'manual'
def prepare_plan(tid):
    ins=REG['tools'][tid].get('install')
    if not ins:return None
    npm=exe('npm') or ('npm.cmd' if os.name=='nt' else 'npm')
    if 'lock' in ins:
        v=F/ins['venv'];py=v/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
        return ([[sys.executable,'-I','-m','venv',str(v)]] if not py.is_file() else [])+[[str(py),'-I','-m','pip','install','--disable-pip-version-check','--only-binary',':all:','--require-hashes','-r',str(F/ins['lock'])]]
    return [[npm,'ci','--ignore-scripts','--prefix',str(F/ins['npm'])]]
def prepare(p,tid,yes,dry):
    """Install a pinned optional tool into the framework's own isolated folder. Never global, never without approval, idempotent."""
    if tid not in REG['tools']:sys.exit('unknown tool '+tid)
    plan=prepare_plan(tid)
    if plan is None:sys.exit(f'{tid} is provided by the system; install it yourself ({REG["tools"][tid]["what"]})')
    have=inventory(p,False,[tid])[tid]
    if have['present']:print(f'{tid}: already prepared (executable); nothing to do');return 0
    ins=REG['tools'][tid]['install']
    print(f'{tid}: not ready (level {have["level"]}). Plan, size {ins["size"]}, network access to the package index, versions pinned by '+(ins.get('lock') or 'tools/package-lock.json')+(' (sha256 hashes required by pip; wheels only)' if 'lock' in ins else ' (integrity hashes, install scripts disabled)')+':')
    for c in plan:print('  '+tidy(' '.join(c)))
    if dry:return 0
    if not yes and policy(p,tid)!='auto':print('Approval needed: run again with --yes to prepare it (or set "tools": {"%s": "auto"} in .ai/project.json).'%tid);return 2
    for c in plan:
        rc,out=run(c,timeout=900)
        if rc:print(tidy(out[-400:]));return 1
    after=inventory(p,False,[tid])[tid]
    print(f'{tid}: '+('prepared and executable' if after['present'] else 'install finished but the tool is still not executable')+f' (project level {after["level"]})')
    return 0 if after['present'] else 1
def benchmark_gaps(inv, deep):
    required = {'python', 'git', 'node', 'graphify', 'playwright-cli', 'pyyaml'}
    functional = {'graphify', 'playwright-cli'} if deep else set()
    return sorted(tid for tid in required if tid not in inv or
                  inv[tid]['reached'] < (4 if tid in functional else 3))

def main(p,args):
    if args.prepare:
        ids=[args.prepare] if args.prepare!='auto' else [t for t in REG['tools'] if policy(p,t)=='auto' and REG['tools'][t].get('install')]
        return max([prepare(p,t,args.yes,args.dry_run) for t in ids] or [0])
    inv=inventory(p,args.deep)
    wf=args.workflow
    if wf and wf not in REG['workflows']:sys.exit('unknown workflow; known: '+', '.join(REG['workflows']))
    gaps = benchmark_gaps(inv,args.deep) if wf == 'benchmark' else []
    if args.json:
        result = dict(levels=LEVELS,workflow=wf,tools=inv)
        if wf == 'benchmark':
            result['blocking_tools'] = gaps
        print(json.dumps(result,indent=2))
        return int(bool(gaps))
    for tid,t in inv.items():
        rel=t['for_'].get(wf) if wf else None
        print(f"{tid:15} {t['level']:12} {t['need']}{' ('+rel+' for '+wf+')' if rel else ''}")
        for n in t['notes']:print('    '+n)
        if t['reached']<3 and t['need']!='required':print('    fallback: '+t['fallback'])
    print('agent-verified: NOT VERIFIED for every tool; it needs a real Claude Code, Codex or Antigravity session and shows up as tool evidence in reports')
    if gaps:
        print('Benchmark blocked by ' + ', '.join(gaps))
        return 1
    return 0
def check(r,p,profile,deep,workflow):
    """Doctor rows TL10+: one per tool; limitations are material only when the selected workflow needs the tool."""
    inv=inventory(p,deep)
    if workflow == 'benchmark':
        import infra
        gaps = benchmark_gaps(inv,deep)
        if gaps:
            r.add('TL08','tools',infra.FAIL,'Benchmark blocked by '+', '.join(gaps),
                  'benchmark tools ready','missing or unverified',
                  'Verify the trusted tool installation and rerun before starting any arm.',required=True)
    for i,(tid,t) in enumerate(inv.items()):
        if tid=='graphify' and not workflow:continue          # GR01 and GR02 already report it
        if t['provider'] and t['provider'] not in (profile.get('providers') or ['claude','codex']):continue
        rid=f'TL{10+i}';rel=t['for_'].get(workflow) if workflow else None
        ok=t['reached']>=3
        broken=deep and t['reached']==3 and any(n.startswith('functional: no') for n in t['notes'])
        gap=next((n for n in t['notes'] if ': no' in n),None)
        line=f"{tid}: {t['level']}"+(f"; first gap: {gap}" if gap and not ok else '')
        if rel and (not ok or broken):r.add(rid,'tools',r_warn(),f"{line}. Workflow {workflow} {rel} this tool: {t['fallback']}",'tool executable'+(' and functional' if deep else ''),t['level'],'Run: python <crewkit>/scripts/crewkit.py tools . --prepare '+tid+' (needs approval) or accept the fallback and say so in the report.',required=False)
        elif broken:r.add(rid,'tools',r_warn(),line+' (installed but not functional)','functional','broken','Reinstall or repair '+tid+'; see tools output.',required=False,kind='advice')
        elif ok:r.add(rid,'tools',r_pass(),line,'executable','ok','',required=False)
        else:r.add(rid,'tools',r_skip(),line+' (optional, not needed by this workflow)' if t['need']!='required' else line,'executable',t['level'],t['fallback'],required=t['need']=='required')
def r_warn():import infra;return infra.WARN
def r_pass():import infra;return infra.PASS
def r_skip():import infra;return infra.SKIP
