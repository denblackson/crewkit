"""Project entry point for the tool inventory. Usage: python .ai/scripts/tools.py [--deep] [--workflow NAME] [--json] [--prepare TOOL [--yes]]

It only finds the machine-local CrewKit checkout (CREWKIT_HOME or git config crewkit.home) and runs the framework's
`crewkit.py tools` for this checkout. Workflows: architecture, ui-smoke, delivery, css-only. Without the framework it exits
non-zero: say that tool readiness could not be checked."""
import os,subprocess,sys
os.environ.setdefault('NoDefaultCurrentDirectoryInExePath','1')  # Windows: never resolve a bare tool name (git) from the current directory
try:
    root=subprocess.run(['git','rev-parse','--show-toplevel'],capture_output=True,text=True).stdout.strip()
    home=os.environ.get('CREWKIT_HOME') or subprocess.run(['git','config','--get','crewkit.home'],capture_output=True,text=True,cwd=root or None).stdout.strip()
except OSError:sys.exit('git not found; tool readiness not checked')
script=os.path.join(home,'scripts','crewkit.py') if home else ''
if not root:sys.exit('not in a git checkout')
if not os.path.isfile(script):sys.exit('CrewKit framework not found (set CREWKIT_HOME or git config crewkit.home); tool readiness not checked')
sys.exit(subprocess.run([sys.executable,script,'tools',root,*sys.argv[1:]],cwd=root).returncode)
