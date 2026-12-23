"""Offline code graph (Graphify, AST only). Run from the checkout root.

status [--json]   fresh, stale, missing or unavailable, with the reason and the coverage
build             rebuild the graph from the current inputs
ensure            reuse a fresh graph, otherwise build one
explain SYMBOL    Graphify's explanation of a node (fresh graph only)
path A B          shortest path between two nodes (fresh graph only)
impact SYMBOL     who references a symbol, grouped by component, cross-checked with git grep

A stale or missing graph is never used as evidence: the query commands refuse it unless --allow-stale is given,
and then they print a STALE banner first. Freshness depends on the content of the inputs, the extraction rules
and the Graphify version only, not on the commit, branch or worktree, so a doc-only commit does not stale it.
"""
from pathlib import Path
import tempfile,hashlib,subprocess,sys,json,re,os,datetime
P=Path.cwd().resolve()
F=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(Path(__file__).resolve().parent))
import crewkit
G=crewkit.find_graphify()
cache=P/'.ai/cache/ast'
graph=cache/'graph.json'
meta=cache/'state.json'
EXT=sorted('.cs .ts .tsx .js .mjs .jsx .css .py .sql .go .java .rs .rb .cpp .h .vue'.split())
SKIP=re.compile(r'(?i)(^|/)(\.|node_modules/|bin/|obj/|dist/|build/|coverage/|logs/|vendor/|generated/)|\.designer\.cs|\.min\.js|\.g\.cs|\.generated\.')
# A folder named after secrets or credentials stays out of the graph. A file named after them stays out too, unless its name says it is
# code about them: the last word is a role (CredentialEntity.cs, credentials.service.ts), the first is an action (rotate-credentials.ts),
# or it is a C# or Java type in the singular (ServiceClientSecret.cs). Such a file must also pass ASSIGNED. A test by name is code too, and
# is not held to ASSIGNED because made-up values are normal there.
SENSITIVE=re.compile(r'(?i)secret(?!ar(y|ies|iat))|credential')
ROLES='adapter api attribute builder cache client command component consumer context controller dialog dto endpoint entity error event exception extension factory filter form generator guard handler hasher helper interface job loader manager mapper middleware migration modal model module options page parser policy provider publisher query reader repository request resolver response rotator router scanner schema screen service store type util validator verifier view worker writer'.split()
ACTIONS='add check create delete get hash issue list load remove revoke rotate scan update use validate verify'.split()
STAGES='prod production live dev development stage staging qa uat local backup'.split()
CODE_TEST=re.compile(r'\.(test|spec)\.[^.]+$|[a-z0-9]Tests?\.(cs|java)$|_test\.go$|^test_.*\.py$')
ASSIGNED=re.compile(rb'(?i)(password|passwd|pwd|api_?key|secret|token|credential)\w*["\x27]?\s*(:\s*\w+\s*)?[:=]\s*["\x27`][^\s"\x27`]{12,}')
def hidden(name):
    """'skip' for a path that never enters the graph, 'check' for a sensitive name that is code, '' for a test or any other path."""
    if SKIP.search(name):return 'skip'
    folder,_,file=name.rpartition('/')
    if SENSITIVE.search(folder):return 'skip'
    if not SENSITIVE.search(file) or CODE_TEST.search(file):return ''
    stem,ext=os.path.splitext(file);words=[w.lower() for w in re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+',stem)]
    typed=ext in ('.cs','.java') and file[0].isupper()
    code=ext=='.css' or words[0] in ACTIONS or any(words[-1] in (r,r+'s',r[:-1]+'ies') for r in ROLES)
    code=code or typed and (words[-1]=='configuration' or words[-1] in ('secret','credential') and not set(words)&set(STAGES))
    return 'check' if code else 'skip'
SECRET=re.compile(rb'-----BEGIN [\w ]*PRIVATE KEY|gh[pousr]_[a-zA-Z0-9]{30}|AKIA[A-Z0-9]{16}|(?:sk-proj-|github_pat_)[\w-]{25}')
MARKER_FILES={'package.json','pyproject.toml','setup.py','go.mod','Cargo.toml','pom.xml','build.gradle','build.gradle.kts','composer.json','Gemfile'}
MARKER_SUFFIX={'.sln','.slnx','.csproj'}
EDGES={'references','calls','implements','inherits','imports','imports_from','dispatches_to','indirect_call','case_of'}
TESTY=re.compile(r'(?i)(^|/)([^/]*[._-])?(tests?|specs?)([._-][^/]*)?(/|$)|[/._-]tests?\.\w+$|(?-i:[a-z0-9]Tests?)\.\w+$')
RULES=hashlib.sha256(json.dumps([EXT,SKIP.pattern,SENSITIVE.pattern,ROLES,ACTIONS,STAGES,CODE_TEST.pattern,ASSIGNED.pattern.decode(),SECRET.pattern.decode()]).encode()).hexdigest()
def git(*a):return subprocess.check_output(['git',*a]).decode().strip()
def digest(data):return hashlib.sha256(data).hexdigest()
def names():return sorted(set(n for n in git('ls-files','-z','--cached','--others','--exclude-standard').split('\0') if n))
def components(all_names):
    dirs={str(Path(n).parent.as_posix()) for n in all_names if Path(n).name in MARKER_FILES or Path(n).suffix in MARKER_SUFFIX}
    def of(name):
        parts=name.split('/')
        for i in range(1,len(parts)):
            if '/'.join(parts[:i]) in dirs:return '/'.join(parts[:i])
        return parts[0] if len(parts)>1 else '.'
    return of
def snapshot(stage=None):
    """The graph inputs: tracked or unignored source files that pass the exclusion rules, hashed by content."""
    all_names=names()
    comp=components(all_names)
    hashes={};by_ext={};parts={};excluded={'excluded_by_name':0,'excluded_by_secret_content':0}
    for name in all_names:
        path=P/name
        if not path.is_file() or path.resolve()!=path or path.suffix.lower() not in EXT:continue
        named=hidden(name)
        if named=='skip':excluded['excluded_by_name']+=1;continue
        data=path.read_bytes()
        if SECRET.search(data) or named and ASSIGNED.search(data):excluded['excluded_by_secret_content']+=1;continue
        hashes[name]=digest(data)
        by_ext[path.suffix.lower()]=by_ext.get(path.suffix.lower(),0)+1
        parts[comp(name)]=parts.get(comp(name),0)+1
        if stage:
            out=stage/name
            out.parent.mkdir(parents=True,exist_ok=True)
            out.write_bytes(data)
    return dict(inputs=digest(json.dumps(hashes,sort_keys=True).encode()),count=len(hashes),hashes=hashes,by_extension=by_ext,components=parts,**excluded,rules=RULES,generator=subprocess.check_output([str(G),'--version'],text=True).strip(),
                built_from=dict(commit=git('rev-parse','HEAD'),branch=git('branch','--show-current'),worktree=str(P)))
def read_state():
    if not meta.exists() or not graph.exists():return None
    try:
        m=json.loads(meta.read_bytes().decode('utf-8'))
        return m if isinstance(m,dict) and isinstance(m.get('state'),dict) else {}
    except (ValueError,OSError):return {}
def evaluate():
    """Freshness verdict as a dict. Never writes."""
    base=dict(available=bool(G),graphify=str(G) if G else None)
    if not G:return dict(base,status='unavailable',reason='graphify not installed')
    m=read_state()
    if m is None:return dict(base,status='missing',reason='no graph built yet')
    if not m or 'state' not in m:return dict(base,status='stale',reason='graph state unreadable, rebuild',nodes=None,built_at=None,built_commit=None,coverage=dict(files=0,by_extension={},components={},excluded_by_name=0,excluded_by_secret_content=0),changed={},changed_counts={})
    old=m['state'];cur=snapshot()
    why=[]
    if 'hashes' not in old or 'rules' not in old:why.append('state from an older CrewKit, rebuild once')
    else:
        if old.get('rules')!=cur['rules']:why.append('extraction rules changed')
        if old.get('generator')!=cur['generator']:why.append('graphify version changed')
    if digest(graph.read_bytes())!=m.get('sha'):why.append('graph file does not match its state')
    changed=dict(added=[],modified=[],removed=[])
    if 'hashes' in old:
        o,c=old['hashes'],cur['hashes']
        changed=dict(added=sorted(set(c)-set(o)),modified=sorted(k for k in c if k in o and c[k]!=o[k]),removed=sorted(set(o)-set(c)))
        if any(changed.values()):why.append('inputs changed: %d added, %d modified, %d removed'%tuple(len(changed[k]) for k in ('added','modified','removed')))
    elif old.get('inputs')!=cur['inputs']:why.append('inputs changed')
    cov=dict(files=cur['count'],by_extension=cur['by_extension'],components=cur['components'],excluded_by_name=cur['excluded_by_name'],excluded_by_secret_content=cur['excluded_by_secret_content'])
    return dict(base,status='stale' if why else 'fresh',reason='; '.join(why) or 'graph matches the current inputs',nodes=m.get('nodes'),built_at=m.get('timestamp'),
                built_commit=old.get('built_from',{}).get('commit',old.get('commit')),coverage=cov,changed={k:v[:10] for k,v in changed.items()},
                changed_counts={k:len(v) for k,v in changed.items()})
def build():
    cache.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp)
        state=snapshot(d)
        subprocess.run([str(G),'update','.','--no-cluster'],cwd=d,check=True)
        src=d/'graphify-out/graph.json'
        nodes=json.loads(src.read_bytes())['nodes']
        if not nodes or snapshot()['inputs']!=state['inputs']:sys.exit('incomplete or changed inputs')
        with tempfile.NamedTemporaryFile(dir=cache,delete=False) as t:t.write(src.read_bytes())
        os.replace(t.name,graph)
        content=json.dumps(dict(state=state,sha=digest(graph.read_bytes()),nodes=len(nodes),timestamp=datetime.datetime.now(datetime.UTC).isoformat()),indent=2)
        with tempfile.NamedTemporaryFile(dir=cache,delete=False) as t:t.write(content.encode())
        os.replace(t.name,meta)
def line():
    m=read_state()
    return 'fresh %d inputs %d nodes'%(m['state']['count'],m['nodes'])
def require(args):
    """A fresh graph, or an explicit STALE banner when the caller allowed it. Otherwise stop."""
    v=evaluate()
    if v['status']=='fresh':return v
    if v['status']=='stale' and '--allow-stale' in args:
        print('STALE: '+v['reason']+'. Treat every result as a lead to verify in source, not as evidence.',file=sys.stderr);return v
    sys.exit(v['status']+', use source: '+v['reason'])
def load():
    g=json.loads(graph.read_bytes().decode('utf-8'))
    return g['nodes'],g.get('links',g.get('edges',[]))
def resolve(nodes,symbol):
    by_id=[n for n in nodes if n['id']==symbol]
    if by_id:return by_id
    exact=[n for n in nodes if n.get('label')==symbol]
    return exact or [n for n in nodes if n.get('label','').rstrip('()')==symbol]
def impact(args):
    v=require(args)
    syms=[a for a in args if not a.startswith('--')]
    if not syms:sys.exit('usage: graph.py impact SYMBOL')
    symbol=syms[0]
    nodes,edges=load()
    found=resolve(nodes,symbol)
    if not found:sys.exit('no node named %r in the graph. Absence here proves nothing: search the source.'%symbol)
    if len(found)>1:
        print('%d nodes match %r, pass one node id:'%(len(found),symbol))
        for n in found[:10]:print('  %s  %s %s'%(n['id'],n.get('source_file'),n.get('source_location','')))
        sys.exit(3)
    node=found[0];nid=node['id']
    comp=components(names())
    inbound=[e for e in edges if e['target']==nid and e['source']!=nid and e.get('relation') in EDGES]
    outbound=[e for e in edges if e['source']==nid and e['target']!=nid and e.get('relation') in EDGES]
    touched={node.get('source_file')}|{e.get('source_file') for e in inbound+outbound}
    print('graph: %s (%s inputs, %s nodes, built from %s)'%(v['status'],v['coverage']['files'],v['nodes'],(v.get('built_commit') or '?')[:8]))
    print('impact of %s (%s %s)'%(node.get('label'),node.get('source_file'),node.get('source_location','')))
    groups={}
    for e in inbound:
        f=e.get('source_file') or ''
        g=groups.setdefault(comp(f) if f else '?',dict(files={},relations=set()))
        g['files'].setdefault(f,[]).append(e['relation']);g['relations'].add(e['relation'])
    print('inbound: %d edges from %d files in %d components'%(len(inbound),len({e.get('source_file') for e in inbound}),len(groups)))
    for c,g in sorted(groups.items(),key=lambda kv:-len(kv[1]['files'])):
        prod=[f for f in g['files'] if not TESTY.search(f)];tests=len(g['files'])-len(prod)
        print('  %s: %d source files, %d test files [%s]'%(c,len(prod),tests,', '.join(sorted(g['relations']))))
        for f in prod[:6]:print('    %s (%s)'%(f,','.join(sorted(set(g['files'][f])))))
        if len(prod)>6:print('    ... %d more'%(len(prod)-6))
    print('outbound: %d edges'%len(outbound))
    symbol_text=node.get('label','').rstrip('()').split('.')[-1] or symbol
    seen=[x for x in subprocess.run(['git','grep','-z','-l','-w','-F','--untracked','-e',symbol_text],cwd=P,capture_output=True).stdout.decode('utf-8','replace').split('\0') if x]
    mentioned=[f for f in seen if Path(f).suffix.lower() in EXT and hidden(f)!='skip']
    missing=[f for f in mentioned if f not in touched]
    print('cross-check: git grep -w %s finds %d source files, %d have no graph edge to this node%s'%(symbol_text,len(mentioned),len(missing),':' if missing else ''))
    for f in missing[:12]:print('  %s  [%s]'%(f,comp(f)))
    if len(missing)>12:print('  ... %d more'%(len(missing)-12))
    print('limits: static type and call edges only. DI registration, routing keys in strings or config, reflection, generated code and files outside the coverage are not edges. A missing edge is not proof that nothing else depends on this symbol.')
def main(argv):
    for stream in (sys.stdout,sys.stderr):
        if hasattr(stream,'reconfigure'):stream.reconfigure(encoding='utf-8',errors='replace')
    if not os.path.samefile(git('rev-parse','--show-toplevel'),P):sys.exit('run at checkout root')
    if subprocess.run(['git','check-ignore','-q','.ai/cache/ast/graph.json']).returncode:sys.exit('graph cache is not git-ignored (run prepare), use source')
    for target in [graph,meta]:
        if (target.exists() and target.stat().st_nlink>1) or target.is_symlink() or target.resolve()!=target:sys.exit('unsafe cache link')
    if cache.resolve()!=cache:sys.exit('unsafe cache')
    if not argv:sys.exit(__doc__)
    op,args=argv[0],argv[1:]
    if op=='status':
        v=evaluate()
        if '--json' in args:
            print(json.dumps(v,indent=2));sys.exit(0 if v['status']=='fresh' else 1)
        if v['status']=='fresh':print(line());return
        sys.exit({'unavailable':'graphify not installed, use source','missing':'missing, use source'}.get(v['status'],'stale, use source: '+v['reason']))
    if not G:sys.exit('graphify not installed, use source')
    if op=='build':build();print(line());return
    if op=='ensure':
        v=evaluate()
        if v['status']=='fresh':print(line()+' (reused, no rebuild)');return
        build();print(line()+' (rebuilt: %s)'%v['reason']);return
    if op=='impact':impact(args);return
    rest=[a for a in args if a!='--allow-stale']
    if any(a.startswith('-') for a in rest):sys.exit('symbols must not start with -; pass a node id or name')
    require(args)
    if op=='explain' and rest:sys.exit(subprocess.run([str(G),'explain',rest[0],'--graph',str(graph)]).returncode)
    if op=='path' and len(rest)>=2:sys.exit(subprocess.run([str(G),'path',rest[0],rest[1],'--graph',str(graph)]).returncode)
    sys.exit(__doc__)
if __name__=='__main__':main(sys.argv[1:])
