"""Doctor tests on isolated sample checkouts and an isolated framework copy.

The framework under test is a throwaway copy of the working tree with its own one-commit history, so revision
checks are deterministic and nothing touches the real framework history, claims or worktrees.
"""
from pathlib import Path
import hashlib,json,os,shutil,subprocess,sys,tempfile,unittest
import atexit,os,shutil,tempfile
_B=tempfile.mkdtemp(prefix='crewkit-backups-');os.environ['CREWKIT_BACKUPS']=_B;atexit.register(shutil.rmtree,_B,True);os.environ.setdefault('CREWKIT_ALLOW_TEMP','1')
REAL=Path(__file__).resolve().parents[1]
G=['git','-c','user.name=Test','-c','user.email=test@example.invalid']
def tree(root):
    out={}
    for d,_,files in os.walk(root):
        for f in files:
            q=Path(d)/f
            out[q.relative_to(root).as_posix()]=hashlib.sha256(q.read_bytes()).hexdigest()
    return out
def make_framework(dst):
    names=subprocess.check_output(['git','-C',str(REAL),'ls-files','-z','--cached','--others','--exclude-standard']).decode().split('\0')
    for n in names:
        if n and (REAL/n).is_file():
            (dst/n).parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(REAL/n,dst/n)
    for c in (['init','-q'],['add','-A'],[*G[:0],'-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','framework']):
        subprocess.run(['git','-C',str(dst),*c],check=True,capture_output=True)
    if (REAL/'.venv').exists():subprocess.run(['cmd.exe','/d','/c','mklink','/J',str(dst/'.venv'),str(REAL/'.venv')],capture_output=True)
class Doctor(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(lambda:(subprocess.run(['cmd.exe','/d','/c','rmdir',str(Path(t.name)/'fw'/'.venv')],capture_output=True),t.cleanup()))
        self.t=Path(t.name);self.F=self.t/'fw';self.F.mkdir();make_framework(self.F)
        self.A=self.F/'scripts/crewkit.py';self.p=self.t/'sample';self.home=self.t/'home';self.home.mkdir()
        # Independent of this machine: the copy under test is found through crewkit.home, and Python's bytecode cache is not a write by the doctor.
        self.env={k:v for k,v in os.environ.items() if k!='CREWKIT_HOME'};self.env.update(CREWKIT_DOCTOR_HOME=str(self.home),PYTHONDONTWRITEBYTECODE='1')
        self.run_('git','init','-q',self.p,cwd=self.t)
        self.run_('git','config','crewkit.home',str(self.F))
        self.crewkit('prepare');self.crewkit('bootstrap')
        (self.p/'.gitattributes').write_text('* text=auto\n'+(self.F/'core/templates/gitattributes.snippet').read_text())
        self.run_('git','add','-A');self.run_(*G,'commit','-qm','base')
    def run_(self,*cmd,cwd=None):
        r=subprocess.run(cmd,cwd=cwd or self.p,capture_output=True,text=True,env=self.env)
        self.assertEqual(r.returncode,0,r.stderr);return r.stdout
    def crewkit(self,action,*a,root=None):return self.run_(sys.executable,self.A,action,root or self.p,*a)
    def doc(self,*a,root=None,path=None):
        r=subprocess.run([sys.executable,path or self.A,'doctor',root or self.p,'--json',*a],capture_output=True,text=True,env=self.env)
        d=json.loads(r.stdout);d['rc']=r.returncode;d['by']={}
        for c in d['checks']:d['by'].setdefault(c['id'],[]).append(c)
        return d
    def st(self,d,i):return d['by'][i][0]['status']
    def fails(self,d):return [c['id'] for c in d['checks'] if c['status']=='FAIL']
    def edit(self,rel,fn):
        f=self.p/rel;f.write_bytes(fn(f.read_bytes()))
    def fw_commit(self,rel,text,msg):
        (self.F/rel).write_text(text,encoding='utf8',newline='')
        subprocess.run(['git','-C',str(self.F),'add','-A'],check=True);subprocess.run(['git','-C',str(self.F),*G[1:],'commit','-qm',msg],check=True,capture_output=True)
    def test_baseline(self):
        d=self.doc()
        self.assertEqual(d['rc'],0,self.fails(d));self.assertEqual(d['summary']['FAIL'],0)
        for c in d['checks']:self.assertEqual(set(c),{'id','component','required','status','evidence','expected','actual','remediation','kind'})
        self.assertEqual(self.st(d,'LK06'),'PASS');self.assertEqual(self.st(d,'FW05'),'PASS')
    def test_policy_files_are_read_separately_and_lazily(self):
        for n in ('AGENTS.md','.claude/CLAUDE.md','.claude/rules/global-rules.md'):
            self.assertTrue((self.p/n).exists(),n)
        a=(self.p/'AGENTS.md').read_text(encoding='utf-8')
        for s in ('.ai/project.json','.ai/engineering.md','.ai/policies/routing.md','do not concatenate them into one shell output','A bounded read of the relevant section is enough','read the missing part before the governed action',
                  'A truncated read is not loaded guidance','Read only the applicable project engineering instructions','Follow applicable delivery and security guidance'):
            self.assertIn(s,a)
        self.assertNotIn('@.ai/policies',a+(self.p/'.claude/CLAUDE.md').read_text(encoding='utf-8'))
    def test_workflow_readiness_is_relative_to_the_workflow(self):
        base=self.doc();css=self.doc('--workflow','css-only');ui=self.doc('--workflow','ui-smoke')
        self.assertEqual(css['readiness'],base['readiness'],'a workflow that needs no optional tool changes nothing')
        self.assertFalse(css['by'].get('TL09'))
        pw=[c for c in ui['checks'] if c['id'].startswith('TL') and c['evidence'].startswith('playwright-cli')][0]
        self.assertEqual(pw['status'],'WARN');self.assertIsNone(pw['kind'])
        self.assertIn('do not claim the UI was exercised',pw['evidence'])
        self.assertEqual(ui['readiness'],'READY WITH LIMITATIONS');self.assertEqual(ui['rc'],0,'a limitation is not a failure')
    def test_unknown_workflow_is_a_failure_not_a_silent_ready(self):
        d=self.doc('--workflow','architeture')
        self.assertEqual(self.st(d,'TL09'),'FAIL');self.assertEqual(d['readiness'],'BLOCKED');self.assertNotEqual(d['rc'],0)
    def test_missing_required_skill(self):
        shutil.rmtree(self.p/'.agents/skills/crewkit-design')
        d=self.doc();self.assertEqual(self.st(d,'SK01'),'FAIL');self.assertEqual(d['rc'],1)
    def test_invalid_skill_metadata(self):
        for b in ('.claude','.agents'):self.edit(b+'/skills/crewkit-verify/SKILL.md',lambda b:b.replace(b'name: crewkit-verify',b'name: other',1))
        self.assertEqual(self.st(self.doc(),'SK03'),'FAIL')
    def test_agent_permissions(self):
        self.edit('.claude/agents/reviewer.md',lambda b:b.replace(b'tools: Read, Grep, Glob',b'tools: Read, Grep, Glob, Edit',1))
        self.assertEqual(self.st(self.doc(),'AG02'),'FAIL')
    def test_missing_provider_adapter(self):
        (self.p/'.codex/agents/security.toml').unlink()
        self.assertEqual(self.st(self.doc(),'AG01'),'FAIL')
    def test_adapter_drift(self):
        self.edit('.claude/skills/crewkit-verify/SKILL.md',lambda b:b+b'\nextra\n')
        d=self.doc();self.assertEqual(self.st(d,'PR01'),'FAIL');self.assertEqual(self.st(d,'LK01'),'FAIL')
    def test_modified_managed_file(self):
        self.edit('AGENTS.md',lambda b:b+b'edit\n')
        d=self.doc();self.assertEqual(self.st(d,'LK01'),'FAIL');self.assertEqual(d['rc'],1)
    def test_missing_framework_revision(self):
        f=self.p/'.ai/crewkit.lock.json';l=json.loads(f.read_text());l['framework']['revision']='ab'*20
        f.write_text(json.dumps(l))
        d=self.doc();self.assertEqual(self.st(d,'FW02'),'FAIL');self.assertEqual(self.st(d,'LK06'),'SKIP')
    def test_lock_not_produced_by_installed_revision(self):
        f=self.p/'.ai/WORKFLOW.md';f.write_bytes(f.read_bytes()+b'\nlocal\n')
        lf=self.p/'.ai/crewkit.lock.json';l=json.loads(lf.read_text())
        l['files']['.ai/WORKFLOW.md']=hashlib.sha256(f.read_bytes()).hexdigest();lf.write_text(json.dumps(l))
        d=self.doc();self.assertEqual(self.st(d,'LK01'),'PASS');self.assertEqual(self.st(d,'LK06'),'FAIL');self.assertEqual(self.st(d,'LK03'),'WARN');self.assertEqual(self.st(d,'RC01'),'FAIL');self.assertEqual(d['rc'],1)
    def test_newer_framework_that_changes_output(self):
        self.fw_commit('core/policies/routing.md',(self.F/'core/policies/routing.md').read_text(encoding='utf8')+'\nExtra rule.\n','policy')
        d=self.doc();self.assertEqual(self.st(d,'LK06'),'PASS')
        c=d['by']['FW05'][0];self.assertEqual(c['status'],'WARN');self.assertIn('1 newer',c['evidence']);self.assertIn('routing.md',c['evidence']);self.assertEqual(self.st(d,'LK03'),'WARN');self.assertEqual(d['rc'],0)
        self.crewkit('sync');d=self.doc();self.assertEqual(self.st(d,'FW05'),'PASS');self.assertEqual(self.st(d,'LK06'),'PASS')
    def test_newer_framework_without_output_change(self):
        self.fw_commit('NOTES.md','doc only\n','docs')
        c=self.doc()['by']['FW05'][0];self.assertEqual(c['status'],'PASS',c);self.assertIn('1 newer',c['evidence']);self.assertIn('none change generated files',c['evidence'])
    def test_diverged_framework_history(self):
        subprocess.run(['git','-C',str(self.F),*G[1:],'commit','-q','--amend','--allow-empty','-m','rewritten'],check=True,capture_output=True)
        d=self.doc();self.assertEqual(self.st(d,'FW05'),'WARN') if d['by']['FW02'][0]['status']=='PASS' else self.assertEqual(self.st(d,'FW02'),'FAIL')
    def test_dirty_framework_at_install_is_not_verified(self):
        (self.F/'NOTES.md').write_text('uncommitted\n');self.p=self.t/'dirty'
        self.run_('git','init','-q',self.p,cwd=self.t);self.run_('git','config','crewkit.home',str(self.F));self.crewkit('prepare');self.crewkit('bootstrap')
        d=self.doc();self.assertEqual(self.st(d,'LK06'),'SKIP');self.assertEqual(self.st(d,'FW04'),'WARN');self.assertEqual(d['rc'],0)
    def test_ignore_policy(self):
        (self.p/'.git/info/exclude').write_text('')
        self.assertEqual(self.st(self.doc(),'GT01'),'FAIL')
        (self.p/'.gitignore').write_text('/.ai/packet.json\n')
        self.assertEqual(self.st(self.doc(),'GT03'),'FAIL')
    def test_optional_mcp_unavailable(self):
        (self.home/'.claude.json').write_text(json.dumps({'mcpServers':{'rider':{'url':'http://127.0.0.1:1/stream','type':'http'}}}))
        d=self.doc('--deep');mc=d['by']['MC01'][0]
        self.assertEqual((mc['status'],mc['required']),('WARN',False));self.assertEqual(d['rc'],0)
        self.assertEqual(self.st(self.doc(),'MC01'),'SKIP')
    def test_optional_problems_never_hide_required_failures(self):
        (self.home/'.claude.json').write_text(json.dumps({'mcpServers':{'rider':{'url':'http://127.0.0.1:1/stream'}}}))
        self.edit('AGENTS.md',lambda b:b+b'edit\n')
        self.env['PATH']=str(Path(sys.executable).parent)+os.pathsep+str(Path(shutil.which('git')).parent)
        d=self.doc('--deep')
        self.assertEqual(self.st(d,'MC01'),'WARN');self.assertEqual(self.st(d,'LK01'),'FAIL');self.assertEqual(d['rc'],1)
        self.assertTrue(all(c['required'] or c['status']!='FAIL' for c in d['checks']))
        self.assertEqual(self.fails(d),['LK01'])
    def test_optional_check_cannot_fail(self):
        sys.path.insert(0,str(REAL/'scripts'))
        import infra
        with self.assertRaises(ValueError):infra.Report().add('X','x',infra.FAIL,required=False)
    def test_graph_cache_policy_stays_required(self):
        if not (REAL/'.venv').exists():self.skipTest('graphify venv missing')
        (self.p/'example.py').write_text('def example(): return 1\n')
        self.run_(sys.executable,self.F/'scripts/graph.py','build')
        self.run_('git','add','-f','.ai/cache/ast/graph.json')
        d=self.doc();self.assertEqual(self.st(d,'GT02'),'FAIL');self.assertEqual(d['rc'],1)
    def test_unsafe_graph_cache_link_fails(self):
        c=self.p/'.ai/cache/ast';c.mkdir(parents=True);out=self.p/'other';out.write_text('x')
        try:(c/'graph.json').symlink_to(out)
        except OSError:os.link(out,c/'graph.json')
        d=self.doc();self.assertEqual(self.st(d,'GR03'),'FAIL');self.assertEqual(d['rc'],1);self.assertEqual(out.read_text(),'x')
    def test_stale_graph(self):
        if not (REAL/'.venv').exists():self.skipTest('graphify venv missing')
        (self.p/'example.py').write_text('def example(): return 1\n')
        self.run_(sys.executable,self.F/'scripts/graph.py','build')
        self.assertEqual(self.st(self.doc(),'GR02'),'PASS')
        (self.p/'example.py').write_text('def example(): return 2\n')
        d=self.doc();self.assertEqual(self.st(d,'GR02'),'WARN');self.assertEqual(d['rc'],0)
    def test_orphaned_worktree(self):
        child=self.t/'linked';self.run_('git','worktree','add','-q','-b','x',child)
        self.assertEqual(self.st(self.doc(),'WT01'),'PASS')
        shutil.rmtree(child)
        d=self.doc();self.assertEqual(self.st(d,'WT01'),'WARN');self.assertEqual(d['rc'],0)
    def test_stale_claim(self):
        c=self.p/'.ai/claims';c.mkdir(parents=True)
        (c/'active.json').write_text(json.dumps({'7':dict(issue=7,agent='codex',status='IN_PROGRESS',branch='ai/codex/issue-7',worktree=str(self.t/'gone'),scopes=['docs'],pr=None)}))
        before=(c/'active.json').read_bytes()
        d=self.doc();self.assertEqual(self.st(d,'CO02'),'WARN');self.assertEqual((c/'active.json').read_bytes(),before)
    def test_conflicting_plugin(self):
        (self.p/'.claude/settings.local.json').write_text(json.dumps({'enabledPlugins':{'ponytail@ponytail':True}}))
        d=self.doc();self.assertEqual(self.st(d,'PL01'),'WARN');self.assertEqual(d['rc'],0)
    def test_fresh_clone_and_linked_worktree(self):
        clone=self.t/'clone'
        self.run_('git','clone','-q','-c','core.autocrlf=true',self.p,clone,cwd=self.t)
        self.run_('git','config','crewkit.home',str(self.F),cwd=clone)
        self.assertEqual(self.st(self.doc(root=clone),'GT01'),'FAIL')
        self.crewkit('prepare',root=clone)
        d=self.doc(root=clone);self.assertEqual(d['rc'],0,self.fails(d));self.assertEqual(self.st(d,'RC01'),'WARN');self.assertEqual(self.st(d,'LK06'),'PASS')
        self.crewkit('sync',root=clone);self.assertEqual(self.st(self.doc(root=clone),'RC01'),'PASS')
        child=self.t/'child';self.run_('git','worktree','add','-q','-b','y',child)
        d=self.doc(root=child);self.assertEqual(d['rc'],0,self.fails(d))
    def test_windows_line_endings(self):
        self.edit('AGENTS.md',lambda b:b.replace(b'\n',b'\r\n'))
        d=self.doc();self.assertEqual(self.st(d,'LK01'),'PASS');self.assertEqual(self.st(d,'LK02'),'WARN');self.assertEqual(d['rc'],0)
    def test_read_only_and_repeatable(self):
        real_backups=sorted(os.listdir(REAL/'backups')) if (REAL/'backups').exists() else []
        fw_backups=sorted(os.listdir(self.F/'backups')) if (self.F/'backups').exists() else []
        snap=tree(self.p);fwsnap={k:v for k,v in tree(self.F).items() if not k.startswith(('.venv/','backups/','.git/'))}
        a=self.doc('--deep');b=self.doc('--deep')
        self.assertEqual(tree(self.p),snap)
        self.assertEqual({k:v for k,v in tree(self.F).items() if not k.startswith(('.venv/','backups/','.git/'))},fwsnap)
        self.assertEqual(sorted(os.listdir(self.F/'backups')) if (self.F/'backups').exists() else [],fw_backups)
        self.assertEqual(sorted(os.listdir(REAL/'backups')) if (REAL/'backups').exists() else [],real_backups)
        self.assertEqual(a['checks'],b['checks']);self.assertEqual(a['summary'],b['summary'])
if __name__=='__main__':unittest.main()
