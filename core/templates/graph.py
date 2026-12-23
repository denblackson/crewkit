"""Project entry point for the optional code graph. Usage: python .ai/scripts/graph.py status|ensure|build|impact SYMBOL|explain SYMBOL|path A B

It only finds the machine-local CrewKit checkout (CREWKIT_HOME or git config crewkit.home) and runs the framework's
scripts/graph.py from this checkout's root. Without the framework or Graphify it exits non-zero with a message,
which means: search the source and say so in the report."""
import os,subprocess,sys
os.environ.setdefault('NoDefaultCurrentDirectoryInExePath','1')  # Windows: never resolve a bare tool name (git) from the current directory
root=subprocess.run(['git','rev-parse','--show-toplevel'],capture_output=True,text=True).stdout.strip()
home=os.environ.get('CREWKIT_HOME') or subprocess.run(['git','config','--get','crewkit.home'],capture_output=True,text=True,cwd=root or None).stdout.strip()
script=os.path.join(home,'scripts','graph.py') if home else ''
if not root:sys.exit('not in a git checkout, use source')
if not os.path.isfile(script):sys.exit('CrewKit framework not found (set CREWKIT_HOME or git config crewkit.home), graph unavailable, use source')
sys.exit(subprocess.run([sys.executable,script,*sys.argv[1:]],cwd=root).returncode)
