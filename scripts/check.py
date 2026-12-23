"""Run one explicitly selected trusted profile command from a managed checkout."""
import datetime,subprocess,sys,os,json,hashlib,time,shutil,tempfile
from pathlib import Path
INHERITED=dict(os.environ)
sys.path.insert(0,str(Path(__file__).resolve().parent))
import crewkit  # also stops Windows from resolving a bare tool name in the current directory
F=Path(__file__).resolve().parents[1]
P=Path.cwd().resolve()
subprocess.run([sys.executable,F/'scripts/crewkit.py','doctor',P],check=True)
commands=json.loads((P/'.ai/project.json').read_bytes())['commands']
if len(sys.argv)!=2 or sys.argv[1] not in commands:sys.exit('Select one approved command: '+', '.join(commands))
name=sys.argv[1]
cmd=commands[name].copy()
if os.name=='nt' and not os.path.dirname(cmd[0]) and (cmd[0]=='npm' or cmd[0].lower().endswith(('.cmd','.bat'))):cmd[0]=crewkit.which_outside_cwd(cmd[0]) or cmd[0]  # absolute path: cmd.exe would look a bare npm.cmd up again in the project
def fingerprint():
    digest=hashlib.sha256()
    for item in sorted(set(subprocess.check_output(['git','ls-files','-z','--cached','--others','--exclude-standard']).split(b'\0'))):
        path=P/item.decode()
        if path.is_file() and path.resolve()==path:
            digest.update(item+b'\0'+hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()
folder=P/'.ai/artifacts'
if folder.resolve()!=folder:sys.exit('unsafe evidence path')
folder.mkdir(exist_ok=True)
record=dict(command=commands[name],sha=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),inputs=fingerprint(),timestamp=datetime.datetime.now(datetime.UTC).isoformat())
start=time.monotonic()
try:
    code=subprocess.run(cmd,env=INHERITED).returncode  # the project's own command keeps its original environment
    result='passed' if code==0 else 'failed'
except OSError:
    code=127
    result='blocked'
if fingerprint()!=record['inputs']:
    result='stale'
    code=code or 2
record.update(exit=code,status=result,seconds=round(time.monotonic()-start,2))
with tempfile.NamedTemporaryFile(mode='w',dir=folder,prefix='check-',suffix='.json',delete=False) as t:
    json.dump(record,t,indent=2)
    print(result,t.name)
sys.exit(code)
