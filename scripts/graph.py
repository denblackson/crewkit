"""Offline code index. Run from the checkout root."""
from pathlib import Path
import tempfile,hashlib,subprocess,sys,json,re,os,datetime,shutil
P=Path.cwd().resolve()
F=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(Path(__file__).resolve().parent))
import crewkit
G=crewkit.find_graphify()
cache=P/'.ai/cache/ast'
graph=cache/'graph.json'
meta=cache/'state.json'
def git(*a):return subprocess.check_output(['git',*a]).decode().strip()
def digest(data):return hashlib.sha256(data).hexdigest()
def snapshot(stage=None):
    hashes={}
    for name in sorted(set(git('ls-files','-z','--cached','--others','--exclude-standard').split('\0'))):
        path=P/name
        if not path.is_file() or path.resolve()!=path or path.suffix.lower() not in '.cs .ts .tsx .js .mjs .jsx .css .py .sql .go .java .rs .rb .cpp .h .vue'.split():continue
        if re.search(r'(?i)(^|/)(\.|node_modules/|bin/|obj/|dist/|build/|coverage/|logs/|vendor/|generated/)|secret|credential|\.designer\.cs|\.min\.js|\.g\.cs|\.generated\.',name):continue
        data=path.read_bytes()
        if re.search(rb'-----BEGIN [\w ]*PRIVATE KEY|gh[pousr]_[a-zA-Z0-9]{30}|AKIA[A-Z0-9]{16}|(?:sk-proj-|github_pat_)[\w-]{25}',data):continue
        hashes[name]=digest(data)
        if stage:
            out=stage/name
            out.parent.mkdir(parents=True,exist_ok=True)
            out.write_bytes(data)
    return dict(repo=git('rev-parse','--path-format=absolute','--git-common-dir'),worktree=str(P),branch=git('branch','--show-current'),commit=git('rev-parse','HEAD'),inputs=digest(json.dumps(hashes,sort_keys=True).encode()),count=len(hashes),config=digest(Path(__file__).read_bytes()),generator=subprocess.check_output([G,'--version'],text=True).strip())
if __name__=='__main__':
    if git('rev-parse','--show-toplevel')!=P.as_posix():sys.exit('run at checkout root')
    subprocess.run(['git','check-ignore','-q','.ai/cache/ast/graph.json'],check=True)
    for target in [graph,meta]:
        if (target.exists() and target.stat().st_nlink>1) or target.is_symlink() or target.resolve()!=target:sys.exit('unsafe cache link')
    if cache.resolve()!=cache:sys.exit('unsafe cache')
    op=sys.argv[1]
    if not G:sys.exit('graphify not installed, use source')
    if op=='build':
        cache.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            state=snapshot(d)
            subprocess.run([G,'update','.','--no-cluster'],cwd=d,check=True)
            src=d/'graphify-out/graph.json'
            nodes=json.loads(src.read_bytes())['nodes']
            if not nodes or snapshot()!=state:sys.exit('incomplete or changed inputs')
            with tempfile.NamedTemporaryFile(dir=cache,delete=False) as t:t.write(src.read_bytes())
            os.replace(t.name,graph)
            content=json.dumps(dict(state=state,sha=digest(graph.read_bytes()),nodes=len(nodes),timestamp=datetime.datetime.now(datetime.UTC).isoformat()),indent=2)
            with tempfile.NamedTemporaryFile(dir=cache,delete=False) as t:t.write(content.encode())
            os.replace(t.name,meta)
    if not meta.exists() or not graph.exists():sys.exit('missing, use source')
    m=json.loads(meta.read_text())
    if snapshot()!=m['state'] or digest(graph.read_bytes())!=m['sha']:sys.exit('stale, use source')
    print('fresh',m['state']['count'],'inputs',m['nodes'],'nodes')
    if op=='explain':sys.exit(subprocess.run([G,'explain',sys.argv[2],'--graph',graph]).returncode)

