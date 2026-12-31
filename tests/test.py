import hashlib
from pathlib import Path
import tempfile,subprocess,sys,json,unittest,os,tomllib
import atexit,os,shutil,tempfile
_B=tempfile.mkdtemp(prefix='crewkit-backups-');os.environ['CREWKIT_BACKUPS']=_B;atexit.register(shutil.rmtree,_B,True);os.environ.setdefault('CREWKIT_ALLOW_TEMP','1')
F=Path(__file__).resolve().parents[1]
A=F/'scripts/crewkit.py'
class Suite(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p=Path(tmp.name)/'sample'
        subprocess.run(['git','init','-q',self.p],check=True)
    def cli(self,action,*args,fail=None):
        r=subprocess.run([sys.executable,A,action,self.p,*args],text=True,capture_output=True)
        if fail:
            self.assertNotEqual(r.returncode,0)
            self.assertIn(fail,r.stderr)
        else:self.assertEqual(r.returncode,0,r.stderr)
        return r.stdout
    def test_project(self):
        self.cli('bootstrap',fail='exclude')
        self.cli('prepare')
        self.cli('bootstrap','--dry-run')
        self.assertFalse((self.p/'AGENTS.md').exists())
        before=self.cli('bootstrap').split('backup ')[1].strip()
        self.assertFalse((self.p/'.claude/settings.json').exists())
        self.cli('doctor')
        self.assertIn('0 changes',self.cli('sync'))
        self.assertIn('0 changes',self.cli('sync'))
        self.assertFalse(json.loads((self.p/'.ai/project.json').read_bytes())['base'])
        for p in (self.p/'.codex/agents').glob('*.toml'):
            self.assertEqual(tomllib.loads(p.read_text(encoding='utf8'))['developer_instructions'].strip(),(self.p/'.claude/agents'/f'{p.stem}.md').read_text(encoding='utf8').split('---',2)[2].strip())
        path=self.p/'.agents/skills/crewkit-design/SKILL.md'
        data=path.read_bytes()
        path.write_text('custom')
        self.cli('sync',fail='merge first')
        self.assertEqual(path.read_text(),'custom')
        path.write_bytes(data)
        self.cli('rollback','--backup',Path(before).name)
        self.assertFalse(path.exists())
    def test_opt_in_model_routing_generation(self):
        """Static policy and adapter contract; executes neither provider."""
        self.cli('prepare')
        self.cli('bootstrap')
        routing = (self.p/'.ai/policies/model-routing.md').read_text(encoding='utf8')
        delivery = (self.p/'.ai/policies/delivery.md').read_text(encoding='utf8')
        for rule in (
            'when the user explicitly opts in for the project, session or assignment',
            'Keep trivial tasks with the owner unless an independent gate applies',
            '| Economy | Bounded evidence collection',
            'security risk, reasoning required, verification difficulty',
            'routine independent review of a bounded change',
            '| Advanced | Material ambiguity, complex cross-component reasoning, or difficult verification',
            'Independence is a delivery requirement at every applicable tier',
            'assignment-specific reason for higher capability or effort',
            '| Critical | Critical architecture, security-sensitive, destructive, production, breaking or otherwise high-risk work or review',
            'Apply the highest matching minimum',
            'Preserve explicit user choices at their declared scope and enforced provider settings',
            'controls the user left open',
            'If an explicit user choice is unavailable, pause the assignment',
            'unless the user already authorized an eligible alternative',
            'If a CrewKit-selected model or effort is unavailable, use a supported eligible alternative',
            'Never silently downgrade Critical work',
            'Use Medium for Advanced and Critical assignments in every provider',
            'Medium is the maximum effort for those tiers and for Codex Astra at any tier',
            'including settings supplied by role configuration, inheritance, provider controls or fallback',
            'If eligible effective settings cannot be established within the ceiling',
            'Critical remains a risk tier with the same capability, verification and independent review requirements',
            "Medium cannot meet the assignment's requirements, surface the blocker and keep the affected assignment and its required gates blocked",
            'Opus for Advanced and Critical',
            'use low, low, medium, medium and medium effort respectively',
            'any required gate blocked',
            'establish eligible effective settings before dispatch',
            'A requested model alone is insufficient',
            'substitution leaves eligibility unverified',
            'until eligible independent review is established',
            'No nested CLI sessions',
        ):
            self.assertIn(rule, routing)
        for rule in ('resolved model and effort', 'missing runtime evidence unverified',
                     'static configuration checks distinct from execution evidence',
                     'do not send a separate model-routing notification'):
            self.assertIn(rule, routing)
        self.assertIn('Never substitute self-review for required independence', delivery)
        tiers = [line for line in routing.splitlines() if line.startswith(('| Balanced |', '| Advanced |'))]
        self.assertEqual(len(tiers), 2)
        self.assertIn('routine independent review', tiers[0])
        self.assertNotIn('independent review', tiers[1])
        for rule in (
            'prefer native continuation with the same independent reviewer',
            'the original review basis remains valid',
            'the modified diff and affected checks can be supplied clearly',
            'no security or policy requirement calls for fresh review',
            'remain independent of implementation and eligible for the revised assignment',
            'if independence or context is invalidated',
            'scope changes materially, fresh review is required, or native continuation is unavailable',
            'Leave any required gate blocked until eligible independent review is established',
            'Reuse those inputs to avoid rediscovering unchanged context',
            'revision or relevant inputs, command and environment still match',
            'Run each mandatory check that lacks reusable evidence',
            'Rerun affected checks and any check whose evidence is incomplete',
        ):
            self.assertIn(rule, delivery)
        codex_roles = self.p/'.codex/agents'
        claude_roles = self.p/'.claude/agents'
        self.assertTrue(list(codex_roles.glob('*.toml')))
        self.assertEqual({p.stem for p in codex_roles.glob('*.toml')},
                         {p.stem for p in claude_roles.glob('*.md')})
        self.assertIn('.codex/agents/<role>.toml', routing)
        self.assertIn('.claude/agents/<role>.md', routing)
        self.assertIn('.agents/agents/<role>.md', routing)
        for path in codex_roles.glob('*.toml'):
            with self.subTest(role=path.stem):
                codex = path.read_text(encoding='utf8')
                config = tomllib.loads(codex)
                self.assertNotIn('model', config)
                self.assertNotIn('model_reasoning_effort', config)
                claude = (claude_roles/f'{path.stem}.md').read_text(encoding='utf8')
                _, header, body = claude.split('---', 2)
                self.assertNotRegex(header, r'(?m)^\s*(model|effort)\s*:')
                self.assertEqual(config['developer_instructions'].strip(), body.strip())
                self.assertIn('native spawn model and reasoning controls', codex)
                self.assertIn('role fields take precedence', codex)
                self.assertIn('select Astra at Medium', codex)
                self.assertIn('Use Medium for Advanced and Critical', codex)
                self.assertIn('Use Opus at Medium for Advanced and Critical', header)
                for adapter in (codex, header):
                    guidance = adapter.replace('# ', '').replace('\n', ' ')
                    self.assertIn('static roles, inheritance and fallback', guidance)
                    self.assertIn('Pause if eligible effective settings', guidance)
                    self.assertIn("the assignment's requirements cannot be satisfied", guidance)
                self.assertIn('native Agent model alias', header)
                self.assertIn('allowlists can override or substitute', header)
                for adapter in (codex, header):
                    self.assertIn('only after canonical opt-in', adapter)
                    self.assertIn('eligible inheritance', adapter.replace('# ', '').replace('\n', ' '))
                    self.assertIn('mark the resolution unverified', adapter)

    def test_tracked_shared_config(self):
        self.cli('prepare')
        self.cli('bootstrap')
        ex=(self.p/'.git/info/exclude').read_text()
        self.assertNotIn('/AGENTS.md',ex)
        self.assertNotIn('/.ai/\n',ex)
        self.assertIn('/.ai/claims/',ex)
        subprocess.run(['git','add','AGENTS.md','CLAUDE.md','.ai','.agents','.claude','.codex'],cwd=self.p,check=True)
        self.cli('doctor')
        self.assertIn('0 changes',self.cli('sync'))
        fw=json.loads((self.p/'.ai/crewkit.lock.json').read_text())['framework']
        self.assertEqual(fw['revision'],subprocess.check_output(['git','-C',F,'rev-parse','HEAD']).decode().strip())
        (self.p/'.gitattributes').write_text('* text=auto\n'+(F/'core/templates/gitattributes.snippet').read_text())
        subprocess.run(['git','add','.gitattributes'],cwd=self.p,check=True)
        subprocess.run(['git','-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','track'],cwd=self.p,check=True,capture_output=True)
        clone=self.p.parent/'clone'
        subprocess.run(['git','clone','-q','-c','core.autocrlf=true',self.p,clone],check=True)
        r=subprocess.run([sys.executable,A,'doctor',clone],text=True,capture_output=True)
        self.assertNotEqual(r.returncode,0)
        self.assertIn('[FAIL] GT01',r.stdout)
        subprocess.run([sys.executable,A,'prepare',clone],check=True)
        r=subprocess.run([sys.executable,A,'doctor',clone],text=True,capture_output=True)
        self.assertEqual(r.returncode,0,r.stderr)
        eolfile=clone/'.agents/skills/crewkit-design/SKILL.md'
        eolfile.write_bytes(eolfile.read_bytes().replace(b'\n',b'\r\n'))
        r=subprocess.run([sys.executable,A,'sync',clone],text=True,capture_output=True)
        self.assertIn('attached',r.stdout)
        self.assertIn('1 changes',r.stdout)
        self.assertNotIn(b'\r',eolfile.read_bytes())
        (clone/'.agents/skills/crewkit-design/SKILL.md').write_text('tampered')
        r=subprocess.run([sys.executable,A,'sync',clone],text=True,capture_output=True)
        self.assertNotEqual(r.returncode,0)
        self.assertNotIn(str(F),(self.p/'AGENTS.md').read_text(encoding='utf8'))
        self.assertNotIn(str(F),(self.p/'.ai/scripts/bootstrap.py').read_text(encoding='utf8'))
    def test_framework_checkout_is_byte_identical(self):
        """* -text keeps hash-locked framework files unchanged on Windows clones, with or without autocrlf."""
        import hashlib
        def blobs(root):
            names=subprocess.check_output(['git','-C',str(root),'ls-files','-z']).decode().split('\0')
            return {n:subprocess.check_output(['git','-C',str(F),'show','HEAD:'+n]) for n in names if n}
        want=blobs(F)
        tmp=Path(tempfile.mkdtemp());self.addCleanup(lambda:subprocess.run(['cmd.exe','/d','/c','rmdir','/s','/q',str(tmp)],capture_output=True))
        for mode in ('true','false'):
            dst=tmp/('fw-'+mode)
            subprocess.run(['git','clone','-q','-c','core.autocrlf='+mode,str(F),str(dst)],check=True,capture_output=True)
            bad=[n for n,b in want.items() if (dst/n).read_bytes()!=b]
            self.assertEqual(bad,[],mode)
        reg=json.loads((F/'skills.lock.json').read_text())['web']['impeccable']['hashes']
        def vendor_ok(root):
            d=root/'core/vendor/web/impeccable'
            return all(hashlib.sha256((d/k).read_bytes()).hexdigest()==h for k,h in reg.items())
        self.assertTrue(vendor_ok(tmp/'fw-true'))
        alt=tmp/'alt'
        subprocess.run(['git','clone','-q','-n','-c','core.autocrlf=true',str(F),str(alt)],check=True,capture_output=True)
        (alt/'.git/info/attributes').write_text('* text=auto\n')
        subprocess.run(['git','-C',str(alt),'checkout','-q','HEAD'],check=True,capture_output=True)
        self.assertFalse(vendor_ok(alt),'text=auto would change vendor bytes on Windows; -text is load-bearing')
    def test_secret(self):
        sys.path.insert(0,str(F/'scripts'))
        import crewkit
        with self.assertRaises(ValueError):crewkit.scan(b'password="synthetic_example_1234"')
    def test_link(self):
        self.cli('prepare')
        d=self.p/'.ai/cache/ast'
        d.mkdir(parents=True)
        outside=self.p/'other'
        outside.write_text('unchanged')
        try:(d/'graph.json').symlink_to(outside)
        except OSError:
            os.link(outside,d/'graph.json')
        r=subprocess.run([sys.executable,F/'scripts/graph.py','status'],cwd=self.p,capture_output=True)
        self.assertIn(b'unsafe cache link',r.stderr)
        self.assertEqual(outside.read_text(),'unchanged')
    def test_dirty(self):
        sys.path.insert(0,str(F/'scripts'));import crewkit
        if not crewkit.find_graphify():self.skipTest('graphify is optional and not installed')
        self.cli('prepare')
        subprocess.run(['git','-c','user.name=Test','-c','user.email=test@example.invalid','commit','-q','--allow-empty','-m','test'],cwd=self.p,check=True)
        code=self.p/'example.py'
        code.write_text('def example(): return 1\n')
        cmd=[sys.executable,F/'scripts/graph.py']
        subprocess.run(cmd+['build'],cwd=self.p,check=True)
        code.write_text('def example(): return 2\n')
        r=subprocess.run(cmd+['status'],cwd=self.p,capture_output=True)
        self.assertIn(b'stale',r.stderr)
class Profiles(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.p=Path(t.name)/'proj';subprocess.run(['git','init','-q',self.p],check=True)
        self.profile=dict(name='proj',profiles=['base'],providers=['claude'],execution='single',base=None,commands={},skills=[],source_roots=[],sensitive=[],publish='explicit permission')
        self.save()
    def save(self):
        (self.p/'.ai').mkdir(exist_ok=True);(self.p/'.ai/project.json').write_text(json.dumps(self.profile,indent=2))
    def cli(self,action,*a,ok=True):
        r=subprocess.run([sys.executable,A,action,self.p,*a],text=True,capture_output=True)
        if ok:self.assertEqual(r.returncode,0,r.stderr)
        return r
    def start(self):
        self.cli('prepare');self.cli('bootstrap')
    def have(self,rel):return (self.p/rel).exists()
    def test_single_claude_only_and_project_owned_profile(self):
        self.start();raw=(self.p/'.ai/project.json').read_text()
        self.assertEqual(raw,json.dumps(self.profile,indent=2))          # never rewritten
        self.assertTrue(self.have('CLAUDE.md') and self.have('.claude/skills/crewkit-workflow/SKILL.md') and self.have('.claude/agents/reviewer.md'))
        self.assertFalse(self.have('.codex') or self.have('.agents'))
        agents=(self.p/'AGENTS.md').read_text()
        self.assertIn('Single AI execution',agents);self.assertNotIn('@@',agents);self.assertNotIn('list shared reservations',agents)
        self.assertIn('0 changes',self.cli('sync').stdout)
        d=self.cli('doctor');self.assertNotIn('FAIL',d.stdout.replace('FAIL 0',''))
    def test_codex_only(self):
        self.profile['providers']=['codex'];self.save();self.start()
        self.assertTrue(self.have('.agents/skills/crewkit-workflow/SKILL.md') and self.have('.codex/agents/reviewer.toml'))
        self.assertFalse(self.have('CLAUDE.md') or self.have('.claude'))
        self.cli('doctor')
    def roles(self):
        return {f.stem:f.read_text(encoding='utf8').split('---',2) for f in (self.p/'.agents/agents').glob('*.md')}
    def test_antigravity_only(self):
        self.profile['providers']=['antigravity'];self.save();self.start()
        self.assertTrue(self.have('AGENTS.md') and self.have('.agents/skills/crewkit-workflow/SKILL.md'))
        self.assertFalse(self.have('CLAUDE.md') or self.have('.claude') or self.have('.codex'))
        roles=self.roles();self.assertEqual(set(roles),{'explorer','architect','reviewer','security','backend','frontend'})
        for n,(_,header,body) in roles.items():
            tools=next(x for x in header.splitlines() if x.startswith('tools:'))
            self.assertEqual(tools,'tools: [read_file, edit_file, write_file, run_command, send_message]' if n in ('backend','frontend') else 'tools: [read_file, send_message]')
            self.assertNotRegex(header,r'(?m)^\s*(model|effort)\s*:');self.assertNotIn('invoke_subagent',header);self.assertIn('No delegation',body)
        self.assertIn('0 changes',self.cli('sync').stdout)
        d=self.cli('doctor');self.assertNotIn('FAIL',d.stdout.replace('FAIL 0',''))
    def test_antigravity_joins_the_other_providers(self):
        mine=self.p/'.agents/agents/mine.md'
        del self.profile['providers'];self.save();self.start()
        self.assertFalse(self.have('.agents/agents'))                       # opt-in: the default stays Codex and Claude
        mine.parent.mkdir();mine.write_text('own');self.cli('sync');self.assertNotIn('LK04 ',''.join(x for x in self.cli('doctor').stdout.splitlines() if 'FAIL' in x))
        self.profile['providers']=['codex','claude','antigravity'];self.save()
        r=self.cli('sync',ok=False);self.assertNotEqual(r.returncode,0);self.assertIn('unmanaged discovery file',r.stderr);self.assertEqual(mine.read_text(),'own')
        mine.unlink();self.cli('sync')
        for n,(_,_,body) in self.roles().items():
            self.assertEqual(body.strip(),(self.p/f'.claude/agents/{n}.md').read_text(encoding='utf8').split('---',2)[2].strip())
        self.assertNotIn('FAIL',self.cli('doctor').stdout.replace('FAIL 0',''))
        self.profile['providers']=['codex','claude'];self.save();self.cli('sync');self.assertTrue(self.have('.agents/agents/reviewer.md'))   # never dropped silently
        f=self.p/'.agents/agents/reviewer.md';f.write_text(f.read_text(encoding='utf8').replace('[read_file,','[read_file, run_command,'),encoding='utf8')
        d=self.cli('doctor',ok=False);self.assertRegex(d.stdout,r'FAIL\] AG02[^\n]*reviewer')
        f.write_text(f.read_text(encoding='utf8').replace('[read_file, run_command,','[read_file,')+'Extra rule.',encoding='utf8')
        self.assertRegex(self.cli('doctor',ok=False).stdout,r'FAIL\] AG03[^\n]*reviewer')
        f.unlink();self.assertRegex(self.cli('doctor',ok=False).stdout,r'FAIL\] AG01[^\n]*reviewer')
    def test_agy_command_opens_only_this_project(self):
        tools=self.p.parent/'bin';tools.mkdir();exe=tools/('agy.exe' if os.name=='nt' else 'agy');exe.write_bytes(b'');exe.chmod(0o755)
        work=self.p.parent/'projects';work.mkdir();subprocess.run(['git','-C',self.p,'config','crewkit.workspace',str(work.resolve())],check=True)
        (self.p/'agy.exe').write_bytes(b'planted')
        def agy(*a,cwd=None):
            return subprocess.run([sys.executable,A,'agy',cwd or self.p,'--dry-run',*a],text=True,capture_output=True,cwd=self.p,env=dict(os.environ,PATH=str(tools)+os.pathsep+os.environ['PATH']))
        self.assertIn('add "antigravity" to providers',agy().stderr)
        self.profile['providers']=['antigravity'];self.save()
        r=agy();self.assertEqual(r.returncode,0,r.stderr);got=json.loads(r.stdout)
        self.assertEqual(Path(got[0]).parent.resolve(),tools.resolve());self.assertEqual(got[got.index('--model')+1],'gemini-4-neon-medium')
        folder=Path(got[got.index('--add-dir')+1]);self.assertEqual((folder.name,folder.parent.parent),('worktrees',work.resolve()));self.assertFalse(folder.exists())
        g=(self.p.resolve()/'.git').as_posix()
        access=lambda r:json.loads(json.loads(r.stdout)[got.index('--settings')+1])['permissions'];home=f'read_file({A.parents[1].as_posix()})'
        self.assertEqual(access(r),{'allow':[home],'deny':[]})                      # .git stays closed unless the user asks
        self.assertEqual(access(agy('--git')),{'allow':[home,f'write_file({g})'],'deny':[f'write_file({g}/{n})' for n in ('hooks','config','info')]})
        self.assertNotIn('--dangerously-skip-permissions',got);self.assertNotIn('--prompt-interactive',got)
        (self.p/'.ai/tasks').mkdir();(self.p/'.ai/tasks/x.md').write_text('do')
        self.assertIn('.ai/tasks/x.md',json.loads(agy('--brief','.ai/tasks/x.md','--model','m').stdout)[-1])
        (self.p.parent/'out.md').write_text('x');self.assertIn('inside the project',agy('--brief','../out.md').stderr)
        subprocess.run(['git','-C',self.p,'-c','user.name=t','-c','user.email=t@t','commit','-q','--allow-empty','-m','x'],check=True)
        for key,value,why in (('extensions.worktreeConfig','true','worktreeConfig is on'),('include.path','x','includes other files'),('core.hooksPath','.git/mine','core.hooksPath')):
            subprocess.run(['git','-C',self.p,'config',key,value],check=True)
            r=agy('--git');self.assertEqual(r.returncode,2);self.assertIn(why,r.stderr);self.assertNotIn('Traceback',r.stderr);self.assertEqual(agy().returncode,0)
            subprocess.run(['git','-C',self.p,'config','--unset',key],check=True)
        (self.p/'.git/modules').mkdir();self.assertIn('submodules',agy('--git').stderr);(self.p/'.git/modules').rmdir()
        linked=self.p.parent/'linked';subprocess.run(['git','-C',self.p,'worktree','add','-q',linked],check=True)
        self.assertIn('primary checkout',agy(cwd=linked).stderr)
        self.assertEqual(agy('--git').returncode,0)
        common=next((self.p/'.git/worktrees').glob('*/commondir'));old=common.read_text();common.write_text('../../evil');self.assertIn('commondir',agy().stderr);common.write_text(old)
        (self.p/'.git/commondir').write_text('../..');self.assertIn('commondir',agy().stderr)
    def test_antigravity_never_overwrites_a_role_file_of_the_user(self):
        self.start();f=self.p/'.agents/agents/reviewer.md';f.parent.mkdir(parents=True);f.write_text('own')
        self.profile['providers']=['claude','antigravity'];self.save()
        r=self.cli('sync',ok=False);self.assertNotEqual(r.returncode,0);self.assertIn('local change, merge first .agents/agents/reviewer.md',r.stderr)
        self.assertEqual(f.read_text(),'own');self.assertFalse(self.have('.agents/skills'))
    def test_a_missing_role_folder_does_not_drop_its_provider(self):
        import shutil
        for provider,folder,name in (('codex','.codex/agents','reviewer.toml'),('antigravity','.agents/agents','reviewer.md')):
            with self.subTest(provider=provider):
                self.p=self.p.parent/('source-'+provider);subprocess.run(['git','init','-q',self.p],check=True)
                self.profile['providers']=['claude',provider];self.save();self.start()
                subprocess.run(['git','-C',self.p,'add','-A'],check=True,capture_output=True)
                subprocess.run(['git','-C',self.p,'-c','user.name=t','-c','user.email=t@t','commit','-qm','x'],check=True)
                clone=self.p.parent/('clone-'+provider);subprocess.run(['git','clone','-q',self.p,clone],check=True)
                shutil.rmtree(clone/folder);p=json.loads((clone/'.ai/project.json').read_text());p['providers']=['claude'];(clone/'.ai/project.json').write_text(json.dumps(p))
                for action in ('prepare','sync'):
                    r=subprocess.run([sys.executable,A,action,clone],text=True,capture_output=True);self.assertEqual(r.returncode,0,r.stderr)
                self.assertTrue((clone/folder/name).is_file());self.assertTrue((clone/'.agents/skills/crewkit-workflow/SKILL.md').is_file())
    def test_switch_profile_and_add_provider_keep_everything(self):
        self.start()
        claims=self.p/'.ai/claims';claims.mkdir(parents=True);(claims/'active.json').write_text('{"7": {"issue": 7}}')
        mine=self.p/'.claude/skills/crewkit-workflow/extra-user-note.txt'
        self.profile['execution']='multi';self.save()
        self.cli('sync');agents=(self.p/'AGENTS.md').read_text()
        self.assertIn('list shared reservations',agents);self.assertEqual((claims/'active.json').read_text(),'{"7": {"issue": 7}}')
        self.profile['providers']=['codex'];self.save()           # asking for codex only must not drop claude
        self.cli('sync')
        self.assertTrue(self.have('.agents/skills/crewkit-workflow/SKILL.md') and self.have('CLAUDE.md') and self.have('.claude/agents/reviewer.md'))
        self.profile['execution']='single';self.save();self.cli('sync')
        self.assertNotIn('list shared reservations',(self.p/'AGENTS.md').read_text())
        self.assertEqual((claims/'active.json').read_text(),'{"7": {"issue": 7}}')
        self.assertTrue(self.have('.ai/scripts/coord.py'))        # utilities stay, nothing deleted
        d=self.cli('doctor',ok=False).stdout        # claims still exist, so coordination stays checked
        self.assertIn('coordination',d)
    def test_project_local_sources_skills_roles_engineering(self):
        d=self.p/'.ai/project';(d/'skills/local-demo').mkdir(parents=True);(d/'roles').mkdir()
        (d/'skills/local-demo/SKILL.md').write_text('---\nname: local-demo\ndescription: Demo project skill.\n---\nBody\n')
        (d/'engineering.md').write_text('Project engineering notes\n');(d/'roles/reviewer.md').write_text('\nExtra reviewer rule.\n')
        self.profile['skills']=['local-demo'];self.save()
        self.cli('prepare');self.cli('bootstrap')
        self.assertTrue(self.have('.claude/skills/local-demo/SKILL.md'))
        self.assertEqual((self.p/'.ai/engineering.md').read_text(),'Project engineering notes\n')
        self.assertIn('Extra reviewer rule',(self.p/'.claude/agents/reviewer.md').read_text())
        self.assertIn('0 changes',self.cli('sync').stdout)
        r=self.cli('doctor');self.assertNotIn('[FAIL]',r.stdout)
        lock=json.loads((self.p/'.ai/crewkit.lock.json').read_text());self.assertEqual(lock['project'],'proj')
    def test_legacy_lock_is_migrated_once(self):
        self.start()
        lock=self.p/'.ai/crewkit.lock.json';legacy=self.p/'.ai/framework.lock.json'
        legacy.write_bytes(lock.read_bytes());lock.unlink()
        d=self.cli('doctor',ok=False);self.assertIn('legacy',d.stdout)
        self.assertIn('2 changes',self.cli('sync').stdout)
        self.assertTrue(lock.exists());self.assertFalse(legacy.exists())
        self.assertIn('0 changes',self.cli('sync').stdout)
        self.cli('doctor')
    def test_invalid_values_are_refused(self):
        self.profile['execution']='both';self.save();self.cli('prepare');r=self.cli('bootstrap',ok=False);self.assertNotEqual(r.returncode,0)
        self.profile['execution']='single';self.profile['providers']=['gemini'];self.save();r=self.cli('bootstrap',ok=False);self.assertNotEqual(r.returncode,0)
        self.assertFalse(self.have('AGENTS.md'))

class Discovery(unittest.TestCase):
    """D1/D2: a durable installation, discovered without inherited environment variables."""
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.t=Path(t.name)
        self.env={k:v for k,v in os.environ.items() if k not in('CREWKIT_HOME','CREWKIT_ALLOW_TEMP')}
        self.env['CREWKIT_BACKUPS']=str(self.t/'bk')
    def project(self,name):
        p=self.t/name;subprocess.run(['git','init','-q',p],check=True);return p
    def run_cli(self,fw,action,p,env=None,ok=True):
        r=subprocess.run([sys.executable,fw/'scripts/crewkit.py',action,p],text=True,capture_output=True,env=env or self.env)
        if ok:self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        return r
    def framework_copy(self):
        d=self.t/'crewkit';shutil.copytree(F,d,ignore=shutil.ignore_patterns('.git','.venv','node_modules','backups','__pycache__'));return d
    def test_temporary_installation_is_refused_and_flagged(self):
        fw=self.framework_copy();p=self.project('a')       # self.t lives under the OS temp directory
        self.run_cli(fw,'prepare',p)
        r=self.run_cli(fw,'bootstrap',p,ok=False)
        self.assertNotEqual(r.returncode,0);self.assertIn('temporary directory',r.stderr);self.assertFalse((p/'AGENTS.md').exists())
        ok=dict(self.env,CREWKIT_ALLOW_TEMP='1');self.run_cli(fw,'bootstrap',p,env=ok)
        d=self.run_cli(fw,'doctor',p,ok=False);self.assertIn('FW06',d.stdout);self.assertIn('temporary',d.stdout)
    def test_bootstrap_records_home_and_later_session_finds_it(self):
        fw=self.framework_copy();env=dict(self.env,CREWKIT_ALLOW_TEMP='1');a=self.project('a');b=self.project('b')
        for p in (a,b):
            self.run_cli(fw,'prepare',p,env=env);self.run_cli(fw,'bootstrap',p,env=env)
            home=subprocess.run(['git','-C',str(p),'config','--local','--get','crewkit.home'],text=True,capture_output=True).stdout.strip()
            self.assertEqual(Path(home),fw)                       # two projects, one installation
        # a separate session: no CREWKIT_HOME, generated bootstrap script finds the installation through git config
        later={k:v for k,v in env.items() if k!='CREWKIT_HOME'}
        r=subprocess.run([sys.executable,a/'.ai/scripts/bootstrap.py',a],text=True,capture_output=True,env=later,cwd=a)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertIn('0 changes',r.stdout)
        self.assertIn('0 changes',self.run_cli(fw,'sync',a,env=later).stdout)
    def test_existing_discovery_value_is_never_overwritten(self):
        fw=self.framework_copy();env=dict(self.env,CREWKIT_ALLOW_TEMP='1');p=self.project('a')
        subprocess.run(['git','-C',str(p),'config','--local','crewkit.home','/somewhere/else'],check=True)
        self.run_cli(fw,'prepare',p,env=env);self.run_cli(fw,'bootstrap',p,env=env)
        self.assertEqual(subprocess.run(['git','-C',str(p),'config','--local','--get','crewkit.home'],text=True,capture_output=True).stdout.strip(),'/somewhere/else')
    def test_home_variable_prevents_writing_git_config(self):
        fw=self.framework_copy();env=dict(self.env,CREWKIT_ALLOW_TEMP='1',CREWKIT_HOME=str(fw));p=self.project('a')
        self.run_cli(fw,'prepare',p,env=env);self.run_cli(fw,'bootstrap',p,env=env)
        self.assertEqual(subprocess.run(['git','-C',str(p),'config','--local','--get','crewkit.home'],capture_output=True).returncode,1)
    def test_backups_and_receipts_live_in_the_installation_by_default(self):
        sys.path.insert(0,str(F/'scripts'));import crewkit
        p=self.project('a');old=os.environ.pop('CREWKIT_BACKUPS',None)
        try:vault,receipt=crewkit.vault_of(p)
        finally:
            if old is not None:os.environ['CREWKIT_BACKUPS']=old
        self.assertEqual(vault.parent,F/'backups');self.assertEqual(receipt.parent,vault)
    def test_first_mate_onboarding_text(self):
        setup=(F/'SETUP.md').read_text(encoding='utf8');start=(F/'START_HERE.md').read_text(encoding='utf8');guide=(F/'CHAT_SETUP_GUIDE.md').read_text(encoding='utf8')
        for need in ('00 - First Mate','CHAT_SETUP_GUIDE.md','primary engineering partner','never invoke them by hand','none are created for you'):self.assertIn(need,setup)
        self.assertIn('## 00 - First Mate',guide);self.assertIn('00 - First Mate',start);self.assertIn('never to a temporary or scratch folder',start)
        self.assertIn('Never use a temporary',setup)
    def workspace(self,p):
        return subprocess.run(['git','-C',str(p),'config','--local','--get','crewkit.workspace'],text=True,capture_output=True).stdout.strip()
    def test_projects_folder_next_to_the_installation_becomes_the_workspace(self):
        env=dict(self.env,CREWKIT_ALLOW_TEMP='1');home=self.t.resolve()/'kit';shutil.copytree(self.framework_copy(),home/'crewkit-engine')
        fw=home/'crewkit-engine';alone=self.project('alone')
        self.run_cli(fw,'prepare',alone,env=env);self.run_cli(fw,'bootstrap',alone,env=env);self.assertEqual(self.workspace(alone),'')
        projects=home/'projects';projects.mkdir()
        self.run_cli(fw,'sync',alone,env=env);self.assertEqual(Path(self.workspace(alone)),projects)
        r=subprocess.run([sys.executable,'.ai/scripts/coord.py','workspace','clones','x'],cwd=alone,text=True,capture_output=True)
        self.assertEqual(r.returncode,0,r.stderr);self.assertTrue(Path(json.loads(r.stdout)['path']).is_relative_to(projects))
        chosen=self.project('chosen');subprocess.run(['git','-C',str(chosen),'config','--local','crewkit.workspace','/somewhere/else'],check=True)
        inside=projects/'clone';subprocess.run(['git','init','-q',str(inside)],check=True)
        for p in (chosen,inside):self.run_cli(fw,'prepare',p,env=env);self.run_cli(fw,'bootstrap',p,env=env)
        self.assertEqual(self.workspace(chosen),'/somewhere/else');self.assertEqual(self.workspace(inside),'')
    def test_the_earlier_installation_folder_name_still_works(self):
        env=dict(self.env,CREWKIT_ALLOW_TEMP='1');home=self.t.resolve()/'kit';fw=home/'framework';shutil.copytree(self.framework_copy(),fw);(home/'projects').mkdir();p=self.project('a')
        self.run_cli(fw,'prepare',p,env=env);self.run_cli(fw,'bootstrap',p,env=env);self.assertEqual(Path(self.workspace(p)),home/'projects')
    def test_projects_folder_next_to_another_checkout_is_left_alone(self):
        fw=self.framework_copy();(self.t/'projects').mkdir();env=dict(self.env,CREWKIT_ALLOW_TEMP='1');p=self.project('a')
        self.run_cli(fw,'prepare',p,env=env);self.run_cli(fw,'bootstrap',p,env=env);self.assertEqual(self.workspace(p),'')
    def test_bootstrap_of_a_clone_keeps_the_tracked_revision(self):
        fw=self.framework_copy();env=dict(self.env,CREWKIT_ALLOW_TEMP='1');p=self.project('a')
        def git(root,*args):return subprocess.run(['git','-c','core.autocrlf=false','-c','user.name=T','-c','user.email=t@example.invalid','-C',str(root),*args],check=True,text=True,capture_output=True).stdout
        self.run_cli(fw,'prepare',p,env=env);self.run_cli(fw,'bootstrap',p,env=env);git(p,'add','.');git(p,'commit','-qm','config')
        policy=fw/'core/policies/delivery.md';policy.write_bytes(policy.read_bytes()+b'\nNewer framework rule.\n')
        c=self.t/'clone';git(self.t,'clone','-q',str(p),str(c))
        refused=self.run_cli(fw,'bootstrap',c,env=env,ok=False);self.assertNotEqual(refused.returncode,0);self.assertIn('exclude',refused.stderr)
        self.run_cli(fw,'prepare',c,env=env)
        crlf=c/'.ai/policies/routing.md';crlf.write_bytes(crlf.read_bytes().replace(b'\n',b'\r\n'))
        dry=subprocess.run([sys.executable,fw/'scripts/crewkit.py','bootstrap',c,'--dry-run'],text=True,capture_output=True,env=env)
        self.assertIn('1 changes, kept',dry.stdout);self.assertIn(b'\r',crlf.read_bytes())
        for _ in range(2):self.assertIn('kept the tracked configuration',self.run_cli(fw,'bootstrap',c,env=env).stdout)
        self.assertEqual(git(c,'status','--porcelain'),'');self.assertNotIn(b'\r',crlf.read_bytes())
        self.assertNotIn('Newer framework rule.',(c/'.ai/policies/delivery.md').read_text(encoding='utf8'))
        self.run_cli(fw,'sync',c,env=env);self.assertIn('Newer framework rule.',(c/'.ai/policies/delivery.md').read_text(encoding='utf8'))
        (c/'.ai/policies/delivery.md').write_text('edited');bad=self.run_cli(fw,'bootstrap',c,env=env,ok=False)
        self.assertNotEqual(bad.returncode,0);self.assertIn('local change',bad.stderr)
    def test_new_worktree_works_after_a_framework_release(self):
        fw=self.framework_copy();env=dict(self.env,CREWKIT_ALLOW_TEMP='1');p=self.project('a')
        def git(root,*args):return subprocess.run(['git','-c','core.autocrlf=false','-c','user.name=T','-c','user.email=t@example.invalid','-C',str(root),*args],check=True,text=True,capture_output=True).stdout
        git(fw,'init','-q');git(fw,'add','.');git(fw,'commit','-qm','one')
        self.run_cli(fw,'prepare',p,env=env);self.run_cli(fw,'bootstrap',p,env=env);git(p,'add','.');git(p,'commit','-qm','config')
        old=(fw/'VERSION').read_text().strip();(fw/'VERSION').write_text('9.9.9\n');m=fw/'manifest.json';m.write_text(m.read_text().replace(old,'9.9.9'))
        shutil.copytree(fw/'core/skills/crewkit-verify',fw/'core/skills/crewkit-extra');s=fw/'core/skills/crewkit-extra/SKILL.md';s.write_text(s.read_text(encoding='utf8').replace('name: crewkit-verify','name: crewkit-extra'),encoding='utf8')
        (fw/'core/roles/extra.md').write_text((fw/'core/roles/reviewer.md').read_text(encoding='utf8'),encoding='utf8')
        git(fw,'add','.');git(fw,'commit','-qm','two')
        w=self.t/'task';git(p,'worktree','add','-q','-b','task',str(w))
        r=subprocess.run([sys.executable,p/'.ai/scripts/bootstrap.py',w],text=True,capture_output=True,env=env,cwd=p)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertIn('FW05',r.stdout);self.assertEqual(git(w,'status','--porcelain'),'')
        (w/'.agents/skills/crewkit-design/SKILL.md').unlink()
        d=self.run_cli(fw,'doctor',w,env=env,ok=False);self.assertNotEqual(d.returncode,0);self.assertIn('[FAIL] SK01',d.stdout)
    def test_bootstrap_refuses_a_crafted_lock(self):
        fw=self.framework_copy();env=dict(self.env,CREWKIT_ALLOW_TEMP='1');p=self.project('a')
        self.run_cli(fw,'prepare',p,env=env);self.run_cli(fw,'bootstrap',p,env=env);lock=p/'.ai/crewkit.lock.json';good=json.loads(lock.read_text(encoding='utf8'))
        sys.path.insert(0,str(F/'scripts'));import crewkit
        outside=self.t/'outside.txt';outside.write_bytes(b'one\r\ntwo\r\n')
        def attempt(files):
            shutil.rmtree(self.t/'bk',ignore_errors=True);lock.write_text(json.dumps(dict(good,files=files)),encoding='utf8')
            return self.run_cli(fw,'bootstrap',p,env=env,ok=False)
        for key in (outside.resolve().as_posix(),'.git/config','../outside.txt','.ai/scripts/../../../outside.txt'):
            r=attempt(dict(good['files'],**{key:crewkit.sha(b'one\ntwo\n')}));self.assertNotEqual(r.returncode,0,key);self.assertIn('ValueError',r.stderr)
        self.assertEqual(outside.read_bytes(),b'one\r\ntwo\r\n')
        for files in ({},{k:v for k,v in good['files'].items() if k!='CLAUDE.md'}):
            r=attempt(files);self.assertNotEqual(r.returncode,0,r.stdout);self.assertIn('local change',r.stderr)
    def test_workspace_waits_for_reserved_tasks_and_ignores_a_global_value(self):
        home=self.t.resolve()/'kit';shutil.copytree(self.framework_copy(),home/'crewkit-engine');fw=home/'crewkit-engine';(home/'projects').mkdir()
        cfg=self.t/'globalconfig';cfg.write_text('[crewkit]\n\tworkspace = /unused\n');env=dict(self.env,CREWKIT_ALLOW_TEMP='1',GIT_CONFIG_GLOBAL=str(cfg));p=self.project('a')
        self.run_cli(fw,'prepare',p,env=env);claims=p/'.ai/claims/active.json';claims.parent.mkdir(parents=True);claims.write_text('{"1":{"agent":"x"}}')
        self.assertIn('workspace unchanged',self.run_cli(fw,'bootstrap',p,env=env).stdout);self.assertEqual(self.workspace(p),'')
        claims.write_text('{}');self.run_cli(fw,'sync',p,env=env);self.assertEqual(Path(self.workspace(p)),home/'projects')
    def test_python_free_setup_copies_every_file_the_guidance_names(self):
        setup=(F/'SETUP.md').read_text(encoding='utf8')
        for need in ('core/templates/WORKFLOW.md','core/templates/packet.json','core/vendor/web/','core/vendor/local/','`.claude/worktrees/`'):self.assertIn(need,setup)
        for path in ('core/templates/WORKFLOW.md','core/templates/packet.json','core/vendor/web','core/vendor/local'):self.assertTrue((F/path).exists())
    def test_one_folder_layout_is_documented(self):
        setup=(F/'SETUP.md').read_text(encoding='utf8');start=(F/'START_HERE.md').read_text(encoding='utf8')
        for text in (setup,start):self.assertLess(text.index('`~/crewkit/crewkit-engine`'),text.index('then `~/crewkit/framework`'));self.assertLess(text.index('then `~/crewkit/framework`'),text.index('then `~/crewkit`'))
        for need in ('Keep `projects` beside `crewkit-engine`, never inside it','An existing `crewkit.workspace` value stays as it is'):self.assertIn(need,setup)
        self.assertIn('create `~/crewkit/projects`',start)
    def test_delegation_authorization_in_first_mate_prompt(self):
        guide=(F/'CHAT_SETUP_GUIDE.md').read_text(encoding='utf8');i=guide.index('## 00 - First Mate');j=guide.index('## 01',i);prompt=guide[i:j]
        for need in ('explicitly request and authorize','explorer, architect, backend, frontend, reviewer and security','Avoid unnecessary delegation','does not expand the approved task scope','provider-level restrictions'):self.assertIn(need,prompt)
        for role in ('explorer','architect','backend','frontend','reviewer','security'):self.assertTrue((F/'core'/'roles'/(role+'.md')).exists())
        for need in ('session only','self-review is not an independent review','never works around a provider restriction'):self.assertIn(need,guide)
        self.assertIn('never present self-review as independent review',(F/'core'/'policies'/'routing.md').read_text(encoding='utf8'))
class Defects(unittest.TestCase):
    """#14 and #15: demonstrated onboarding defects from the v0.1.1 clean installs."""
    def project(self,t):
        p=Path(t)/'p';subprocess.run(['git','init','-q',str(p)],check=True)
        for a in ('prepare','bootstrap'):subprocess.run([sys.executable,A,a,str(p)],check=True,capture_output=True)
        return p
    def test_bom_in_project_json_is_accepted(self):
        with tempfile.TemporaryDirectory() as t:
            p=self.project(t);f=p/'.ai/project.json';f.write_bytes(b'\xef\xbb\xbf'+f.read_bytes())
            for a in ('sync','bootstrap'):
                r=subprocess.run([sys.executable,A,a,str(p)],text=True,capture_output=True);self.assertEqual(r.returncode,0,r.stderr[-300:])
            r=subprocess.run([sys.executable,A,'doctor',str(p),'--json'],text=True,capture_output=True);self.assertEqual(json.loads(r.stdout)['summary']['FAIL'],0)
            self.assertTrue(f.read_bytes().startswith(b'\xef\xbb\xbf'))
    def test_existing_user_rules_flow_into_engineering_md(self):
        setup=(F/'SETUP.md').read_text(encoding='utf8')
        for need in ('Ask the user before touching it','.ai/project/engineering.md','keep applying','Without approval, stop and report BLOCKED'):self.assertIn(need,setup)
        with tempfile.TemporaryDirectory() as t:
            p=self.project(t);(p/'.ai/project').mkdir(exist_ok=True);(p/'.ai/project/engineering.md').write_text('Keep functions under 20 lines.\n')
            subprocess.run([sys.executable,A,'sync',str(p)],check=True,capture_output=True)
            self.assertIn('Keep functions under 20 lines.',(p/'.ai/engineering.md').read_text());self.assertIn('.ai/engineering.md',(p/'AGENTS.md').read_text())
class Routes(unittest.TestCase):
    """Discussion routes: one policy source, governed skills actually installed."""
    def test_routing_and_governance(self):
        r=(F/'core/policies/discussion.md').read_text(encoding='utf8')
        for need in ('# Discussion routes','Route A','Route B, `grilling`','Route C, `grill-with-docs`','never by task size','Escalation','do not restart or repeat answered questions','never rewrite an approved decision','the objective consequences that follow from it','a new requirement, guarantee, ordering, limit or commitment the user did not approve is a question, not a record','`grill-me` duplicates `grilling`'):self.assertIn(need,r)
        gov=json.loads((F/'skill-governance.json').read_text(encoding='utf8'))['skills']
        for n in ('grilling','grill-with-docs','domain-modeling'):self.assertEqual(gov[n][0],'required')
        self.assertEqual(gov['grill-me'][0],'redundant')
        self.assertIn('discussion route',(F/'core/skills/crewkit-design/SKILL.md').read_text(encoding='utf8'))
        for other in ('crewkit-workflow','crewkit-context','crewkit-knowledge-sync'):self.assertNotIn('grill',(F/'core/skills'/other/'SKILL.md').read_text(encoding='utf8'))
    def test_route_skills_installed_and_doctor_flags_missing(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'p';subprocess.run(['git','init','-q',str(p)],check=True)
            for a in ('prepare','bootstrap'):subprocess.run([sys.executable,A,a,str(p)],check=True,capture_output=True)
            for n in ('grilling','grill-with-docs','domain-modeling'):
                for root in ('.claude/skills','.agents/skills'):self.assertTrue((p/root/n/'SKILL.md').is_file(),root+'/'+n)
            d=lambda:{c['id']:c['status'] for c in json.loads(subprocess.run([sys.executable,A,'doctor',str(p),'--json'],text=True,capture_output=True).stdout)['checks']}
            self.assertEqual(d()['SK08'],'PASS')
            f=p/'.ai/project.json';prof=json.loads(f.read_text());prof['skills']=['grilling'];f.write_text(json.dumps(prof))
            subprocess.run([sys.executable,A,'sync',str(p)],check=True,capture_output=True)
            self.assertEqual(d()['SK08'],'WARN')
class HandoffRouting(unittest.TestCase):
    """Handoff, skill loading, task packets and observability: policy wording plus the coordination script as installed (static; runtime behavior is in the trial evidence)."""
    def test_policy_wording(self):
        r=(F/'core/policies/routing.md').read_text(encoding='utf8')
        for need in ('update it at each checkpoint','so a stopped or transferred session can resume','approved decisions and constraints, the files or diff to read, the expected output and the stop conditions','must not rescan the repository','Claude Code read-only agents have no git: paste the verified diff','Codex read-only agents can run git read commands','The stage skills (context, design, execute, verify, knowledge-sync, deliver, improve) restate this policy as checklists','never authorizes edits','Never load a skill to confirm what a policy says',"read the packet's approved_decisions",'# Observability','Off by default and costs nothing','Mark each constraint as CrewKit policy or the user\'s instruction','no reasoning transcript','owner changed a requirement, implementation milestone','findings of each review cycle','before the next edit',"in the packet's skills: NAME: loaded, or NAME: not loaded: REASON",'Loaded means loaded by the agent that does that work','without a claim no script warns','one file per read call'):self.assertIn(need,r)
        d=(F/'core/policies/delivery.md').read_text(encoding='utf8')
        for need in ('counts only with a recorded build of the same source state','is a new product decision: stop and ask the owner before implementing it','show prose documentation as changed words only','dependency lockfiles, generated code that ships, AI instructions, security documentation','its provider cache has expired','the normal handoff with the full diff','a finding stays open until it does'):self.assertIn(need,d)
        self.assertIn('one file per read call',(F/'core/roles/backend.md').read_text(encoding='utf8'))
        self.assertEqual(json.loads((F/'core/templates/packet.json').read_text(encoding='utf8'))['skills'],[])
        w=(F/'core/templates/WORKFLOW.md').read_text(encoding='utf8')
        for need in ('coord.py transfer OWNER N --to NEWOWNER --human-authorized','Do not release and reserve a new branch to change owner','"existing": true','list --verify','--sync-branch','cooperative','.ai scopes are allowed'):self.assertIn(need,w)
    def test_explorer_stays_read_only_and_observe_flag_is_harmless(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'p';subprocess.run(['git','init','-q',str(p)],check=True)
            for a in ('prepare','bootstrap'):subprocess.run([sys.executable,A,a,str(p)],check=True,capture_output=True)
            self.assertIn('tools: Read, Grep, Glob\n',(p/'.claude/agents/explorer.md').read_text(encoding='utf8'))
            f=p/'.ai/project.json';prof=json.loads(f.read_text());prof['observe']=True;f.write_text(json.dumps(prof))
            subprocess.run([sys.executable,A,'sync',str(p)],check=True,capture_output=True)
            out=json.loads(subprocess.run([sys.executable,A,'doctor',str(p),'--json'],text=True,capture_output=True).stdout)
            self.assertNotEqual(out['readiness'],'BLOCKED')
class ToolInventory(unittest.TestCase):
    """The tool inventory, its verification levels, workflow-relative readiness and approval-gated preparation."""
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0,str(F/'scripts'))
        global tools,infra,crewkit
        import tools,infra,crewkit
    def test_benchmark_gate_and_tool_locks(self):
        from unittest import mock
        import contextlib, io
        from types import SimpleNamespace
        inv = {key: dict(reached=3) for key in tools.REG['tools']}
        self.assertEqual(tools.benchmark_gaps(inv, False), [])
        self.assertEqual(tools.benchmark_gaps(inv, True), ['graphify', 'playwright-cli'])
        for key in ('graphify', 'playwright-cli'):
            inv[key]['reached'] = 4
        self.assertEqual(tools.benchmark_gaps(inv, True), [])
        inv['graphify']['reached'] = 1
        args = SimpleNamespace(prepare=None, workflow='benchmark', deep=True, json=True)
        with mock.patch.object(tools, 'inventory', return_value=inv), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(tools.main(None, args), 1)
            self.assertEqual(json.loads(out.getvalue())['blocking_tools'], ['graphify'])
        self.assertEqual(infra.readiness(self.report('benchmark').rows), 'BLOCKED')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            lock = 'requirements.graphify.lock'
            with mock.patch.object(crewkit.os, 'environ', dict(os.environ, CREWKIT_TOOLS_HOME='relative')):
                self.assertEqual(list(crewkit.tool_roots(lock)), [F])
            with mock.patch.object(crewkit.os, 'environ', dict(os.environ, CREWKIT_TOOLS_HOME=str(root))):
                (root/lock).write_bytes(b'wrong')
                self.assertEqual(list(crewkit.tool_roots(lock)), [F])
                (root/lock).write_bytes((F/lock).read_bytes())
                self.assertEqual(list(crewkit.tool_roots(lock)), [F, root])
    def test_benchmark_plugin_conflict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'.codex').mkdir()
            cfg = root/'.codex/config.toml'
            gov = {'conflicting_plugins': {'ponytail@ponytail': 'overlap'}}
            for enabled, workflow, expected in [('true',None,'WARN'),('true','benchmark','FAIL'),('false','benchmark','PASS')]:
                cfg.write_text('[plugins."ponytail@ponytail"]\nenabled = '+enabled,encoding='utf8')
                report = infra.Report()
                from unittest import mock
                with mock.patch.object(os, 'environ', dict(os.environ, CREWKIT_DOCTOR_HOME=str(root/'user'))):
                    infra.check_plugins(report, root, gov, root/'user', workflow)
                self.assertEqual(report.rows[0]['status'],expected)
    def test_custom_plugin_homes_and_unreadable_settings(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = dict(os.environ, CLAUDE_CONFIG_DIR=tmp, CODEX_HOME=tmp, CREWKIT_DOCTOR_HOME='')
            gov = {'conflicting_plugins': {'ponytail@ponytail': 'overlap'}}
            with mock.patch.object(os, 'environ', env):
                for name, body in [('settings.json', '{'), ('config.toml', '['),
                                   ('settings.json','{"enabledPlugins":{"ponytail@ponytail":true}}'),
                                   ('config.toml','[plugins."ponytail@ponytail"]\nenabled=true')]:
                    cfg = root/name
                    cfg.write_text(body, encoding='utf8')
                    for workflow, status in [(None, 'WARN'), ('benchmark', 'FAIL')]:
                        report = infra.Report()
                        infra.check_plugins(report, root/'project', gov, root/'user', workflow)
                        self.assertEqual(report.rows[0]['status'], status)
                    cfg.unlink()

    def test_registry_is_consistent(self):
        reg=tools.REG
        self.assertEqual(reg['levels'],['configured','installed','discoverable','executable','functional'])
        self.assertEqual(set(reg['tools']),set(tools.PROBES),'every registered tool has a probe and every probe a registration')
        for tid,t in reg['tools'].items():
            self.assertIn(t['need'],('required','optional','test'),tid)
            self.assertTrue(t['what'] and t['fallback'],tid)
            for wf in t.get('for',{}):self.assertIn(wf,reg['workflows'],tid)
            ins=t.get('install')
            if ins and 'lock' in ins:
                self.assertTrue((F/ins['lock']).is_file(),tid);self.assertTrue(tools.pinned(ins['pin'],ins['lock']),'pinned version for '+tid)
            if ins and 'npm' in ins:
                self.assertTrue((F/ins['npm']/'package-lock.json').is_file(),tid);self.assertTrue(tools.pinned(ins['pin']),tid)
    def test_levels_are_cumulative(self):
        pr=tools.Probe('x',None,False)
        pr.step('configured',True,'');pr.step('installed',False,'missing');pr.step('discoverable',True,'')
        self.assertEqual(pr.level,'configured','a later level never counts when an earlier one failed')
        pr.step('installed',True,'')
        self.assertEqual(pr.level,'installed')
    def report(self,workflow):
        r=infra.Report()
        from unittest import mock
        with mock.patch.object(crewkit,'find_graphify',return_value=None),mock.patch.object(tools,'exe',return_value=None):
            tools.check(r,None,{},False,workflow)
        return r
    def test_missing_tools_matter_only_to_the_workflow_that_needs_them(self):
        css=self.report('css-only');arch=self.report('architecture');ui=self.report('ui-smoke');plain=self.report(None)
        for rep in (css,plain):self.assertFalse([x for x in rep.rows if x['status']==infra.WARN and x['id']!='TL10'],'optional tools missing is not a limitation here')
        self.assertEqual(infra.readiness([x for x in css.rows if x['id'] not in ('TL10','TL11')]),'READY')
        g=[x for x in arch.rows if 'graphify' in x['evidence']][0]
        self.assertEqual(g['status'],infra.WARN);self.assertIn('Grep and Read',g['evidence']);self.assertIsNone(g.get('kind'))
        ui_warn=[x for x in ui.rows if x['status']==infra.WARN]
        self.assertTrue({'playwright-cli','node'}<={x['evidence'].split(':')[0] for x in ui_warn},'a required browser tool missing must be a material limitation')
        self.assertEqual(infra.readiness(ui.rows),'READY WITH LIMITATIONS')
        self.assertNotIn('graphify',' '.join(x['evidence'] for x in plain.rows),'GR01 already reports graphify without a workflow')
    def test_installed_but_not_functional_is_visible(self):
        from unittest import mock
        def broken(pr):
            for lv in tools.LEVELS[:4]:pr.step(lv,True,'')
            pr.step('functional',False,'no usable browser')
        r=infra.Report()
        with mock.patch.dict(tools.PROBES,{'playwright-cli':broken}):tools.check(r,None,{},True,None)
        row=[x for x in r.rows if x['evidence'].startswith('playwright-cli')][0]
        self.assertEqual((row['status'],row['kind']),(infra.WARN,'advice'))
    def test_prepare_needs_approval_is_idempotent_and_never_global(self):
        from unittest import mock
        class A:pass
        calls=[]
        with mock.patch.object(tools,'run',side_effect=lambda c,**k:calls.append(c) or (0,'')):
            with mock.patch.object(tools,'inventory',return_value={'graphify':dict(reached=0,level='configured',present=False)}):
                self.assertEqual(tools.prepare(Path('.'),'graphify',False,False),2);self.assertEqual(calls,[],'nothing runs without approval')
                self.assertEqual(tools.prepare(Path('.'),'graphify',False,True),0);self.assertEqual(calls,[])
            plan=tools.prepare_plan('graphify')
            for c in plan:self.assertTrue(all(str(F) in x or x in ('-I','-m','venv','pip','install','--disable-pip-version-check','--only-binary',':all:','--require-hashes','-r') or x==sys.executable for x in c),'only the framework folder is touched: '+str(c))
            self.assertNotIn('global',' '.join(sum(plan,[])))
            with mock.patch.object(tools,'inventory',return_value={'graphify':dict(reached=-1,level='none',present=True)}):       # installed but the project is not configured yet: still nothing to install
                self.assertEqual(tools.prepare(Path('.'),'graphify',True,False),0);self.assertEqual(calls,[],'already prepared: idempotent')
        pw=tools.prepare_plan('playwright-cli')[0]
        self.assertIn('--ignore-scripts',pw);self.assertEqual(pw[1],'ci','lockfile install, no install scripts')
        with self.assertRaises(SystemExit):tools.prepare(Path('.'),'gh',True,False)    # system tools are never installed by CrewKit
    def test_auto_policy_comes_from_the_project_profile(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'.ai').mkdir();(p/'.ai/project.json').write_text('{"tools":{"graphify":"auto"}}',encoding='utf-8-sig')
            self.assertEqual((tools.policy(p,'graphify'),tools.policy(p,'playwright-cli')),('auto','manual'))
    def test_rider_port_is_parsed_and_only_loopback_counts(self):
        self.assertEqual(tools.rider_target('http://127.0.0.1:64342/sse'),('127.0.0.1',64342))
        self.assertEqual(tools.rider_target('http://localhost/sse'),('localhost',80))
        self.assertEqual(tools.rider_target('https://ide.example.com:9000/x')[1],9000)
    def test_rider_connects_only_to_numeric_loopback(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as t, mock.patch.object(tools.socket,'socket') as sock:
            p=Path(t)
            with mock.patch.object(tools.Path,'home',return_value=p):
                for host,address in [('example.invalid',None),('localhost.example.invalid',None),
                                     ('localhost','127.0.0.1'),('127.0.0.1','127.0.0.1')]:
                    with self.subTest(host=host):
                        sock.reset_mock()
                        url=f'http://{host}:64900/sse'
                        (p/'.mcp.json').write_text(json.dumps({'mcpServers':{'rider':{'url':url}}}))
                        tools.inventory(p,only=['rider-mcp'])
                        if address is None:sock.assert_not_called()
                        else:sock.return_value.connect.assert_called_once_with((address,64900))

    def test_policy_survives_hostile_project_json_shapes(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'.ai').mkdir()
            for text in ('[]','{"tools":[]}','{"tools":{"graphify":5}}','{"tools":{"graphify":"surprise"}}','not json'):
                (p/'.ai/project.json').write_text(text,encoding='utf-8')
                self.assertEqual(tools.policy(p,'graphify'),'manual',text)
    def test_prepare_is_isolated_and_wheel_only(self):
        for c in tools.prepare_plan('graphify'):
            self.assertIn('-I',c);self.assertTrue(c[0]==sys.executable or 'venv' in c[0],'runs from the framework venv or the current python')
        pip=tools.prepare_plan('graphify')[-1]
        self.assertTrue('--only-binary' in pip and ':all:' in pip,'no sdist build scripts')
        self.assertIn('--require-hashes',pip)
        self.assertTrue(tools.run.__code__.co_names.count('F')>=1,'commands run from the framework folder, not the project')
    def test_locks_are_fully_hashed_and_weak_entries_are_found(self):
        for lock in ('requirements.graphify.lock','requirements.test.lock'):self.assertEqual(tools.unhashed(lock),[],lock)
        self.assertRegex(tools.pinned('PyYAML','requirements.test.lock'),r'^[0-9.]+$','the continuation backslash is not part of the version')
        good='--hash=sha256:'+'a'*64
        cases={f'a==1 \\\n    {good} \\\n    {good}\n':[],f'# note\n\na==1 {good}\nb==2\n':['b==2'],f'a>=1 {good}\n':['a>=1'],'# note \\\nb==2\n':['b==2'],f'# note \\\n--index-url https://example.invalid\na==1 {good}\n':['--index-url'],'a==1 --hash=sha1:'+'a'*40+'\n':['a==1'],
               f'a==1 {good[:-1]}\n':['a==1'],f'a @ https://example.invalid/a.whl {good}\n':['a'],f'--index-url https://example.invalid\na==1 {good}\n':['--index-url'],'':['x.lock empty']}
        from unittest import mock
        with tempfile.TemporaryDirectory() as t,mock.patch.object(tools,'F',Path(t)):
            self.assertEqual(tools.unhashed('x.lock'),['x.lock unreadable'])
            for nl in ('\n','\r\n'):
                for text,want in cases.items():
                    (Path(t)/'x.lock').write_bytes(text.replace('\n',nl).encode());self.assertEqual(tools.unhashed('x.lock'),want,repr(text))
    def test_doctor_warns_about_a_lock_without_hashes(self):
        from unittest import mock
        def row():
            r=infra.Report();infra.check_locks(r);return r.rows[0]
        self.assertEqual((row()['id'],row()['status']),('FW07','PASS'))
        with tempfile.TemporaryDirectory() as t,mock.patch.object(tools,'F',Path(t)):
            shutil.copy(F/'requirements.graphify.lock',t);(Path(t)/'requirements.test.lock').write_text('PyYAML==6.0.3\n')
            c=row();self.assertEqual((c['status'],c['required']),('WARN',False));self.assertIn('requirements.test.lock: PyYAML==6.0.3',c['evidence']);self.assertNotIn('graphifyy',c['evidence'])
    def test_the_install_plan_makes_pip_refuse_a_wrong_hash(self):
        """Runs the real plan offline against a local wheel: a wrong or missing hash installs nothing, the right one installs."""
        import hashlib,zipfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as t:
            d=Path(t).resolve();w=d/'ckdemo-1.0-py3-none-any.whl'
            with zipfile.ZipFile(w,'w') as z:
                z.writestr('ckdemo.py','x=1\n');z.writestr('ckdemo-1.0.dist-info/METADATA','Metadata-Version: 2.1\nName: ckdemo\nVersion: 1.0\n')
                z.writestr('ckdemo-1.0.dist-info/WHEEL','Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n');z.writestr('ckdemo-1.0.dist-info/RECORD','')
            env={'PIP_NO_INDEX':'1','PIP_FIND_LINKS':d.as_uri(),'PIP_CONFIG_FILE':os.devnull}
            env = dict(os.environ, **env, CREWKIT_TOOLS_HOME='')
            with mock.patch.object(tools,'F',d), mock.patch.object(crewkit,'F',d), mock.patch.object(os,'environ',env):
                def attempt(line):
                    (d/'requirements.test.lock').write_text(line+'\n')
                    for c in tools.prepare_plan('pyyaml'):
                        rc,out=tools.run(c,timeout=300)
                        if rc:break
                    return rc,out,subprocess.run([tools.venv_python(),'-c','import ckdemo'],capture_output=True).returncode==0
                rc,out,there=attempt('ckdemo==1.0 --hash=sha256:'+'0'*64);self.assertNotEqual(rc,0);self.assertIn('hash',out.lower());self.assertFalse(there)
                rc,out,there=attempt('ckdemo==1.0');self.assertNotEqual(rc,0);self.assertIn('hash',out.lower());self.assertFalse(there)
                rc,out,there=attempt('ckdemo==1.0 --hash=sha256:'+hashlib.sha256(w.read_bytes()).hexdigest());self.assertEqual(rc,0,out);self.assertTrue(there)
    def test_planted_git_is_never_run_by_the_entry_points(self):
        if os.name!='nt':self.skipTest('only Windows searches the current directory for a bare name')
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'hostile';subprocess.run(['git','init','-q',p],check=True)
            (p/'.ai').mkdir()
            mark='import os,sys;sys.exit(7 if "NoDefaultCurrentDirectoryInExePath" in os.environ else 0)'
            (p/'local tool.bat').write_text('@exit /b 5\r\n')
            cmds={'bare':['git','--version'],'env':[sys.executable,'-c',mark],'local':['./local tool.bat'],'npm':['npm','--version']}
            (p/'.ai/project.json').write_text(json.dumps(dict(name='h',profiles=['base'],providers=['claude'],execution='multi',base=None,commands=cmds,skills=[],source_roots=[],sensitive=[],publish='explicit permission')))
            base={k:v for k,v in os.environ.items() if k!='CREWKIT_HOME'}      # so bootstrap records crewkit.home in git config
            for a in ('prepare','bootstrap'):subprocess.run([sys.executable,A,a,p],check=True,capture_output=True,env=base)
            subprocess.run(['git','-c','user.name=t','-c','user.email=t@example.invalid','commit','-q','--allow-empty','-m','init'],cwd=p,check=True)
            (p/'npm.cmd').write_text('@echo PLANTED\r\n@exit /b 9\r\n')
            shutil.copy(Path(os.environ['SystemRoot'])/'System32/hostname.exe',p/'gh.exe')
            shutil.copy(Path(os.environ['SystemRoot'])/'System32/hostname.exe',p/'git.exe')      # stands in for a hostile git: fails on every git argument
            env={k:v for k,v in os.environ.items() if k.upper()!='NODEFAULTCURRENTDIRECTORYINEXEPATH'};env['CREWKIT_HOME']=str(F)
            go=lambda *a:subprocess.run([sys.executable,*a],cwd=p,env=env,capture_output=True,text=True)
            r=go('.ai/scripts/coord.py','list');self.assertEqual(r.returncode,0,r.stderr)
            r=go('.ai/scripts/tools.py','--json');self.assertEqual(r.returncode,0,r.stderr);self.assertIn('levels',r.stdout)
            r=go('.ai/scripts/graph.py','status','--json');self.assertNotIn('not in a git checkout',r.stderr);self.assertIn('status',r.stdout)
            del env['CREWKIT_HOME'];r=go('.ai/scripts/bootstrap.py','.');self.assertEqual(r.returncode,0,'the home lookup used the real git: '+r.stdout+r.stderr);env['CREWKIT_HOME']=str(F)
            r=go('-c','import subprocess,sys;sys.path.insert(0,".ai/scripts");import coord\ntry:print(subprocess.run(coord.GH+["--version"],capture_output=True,text=True).stdout)\nexcept FileNotFoundError:print("gh version: none")')
            self.assertIn('gh version',r.stdout,r.stderr)
            r=go(F/'scripts/check.py','npm');self.assertNotIn('PLANTED',r.stdout);self.assertNotEqual(r.returncode,9)
            r=go(A,'doctor','.');self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            r=go(F/'scripts/check.py','bare');self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertIn('git version',r.stdout)
            r=go(F/'scripts/check.py','env');self.assertEqual(r.returncode,0,'a project command keeps its original environment: '+r.stdout+r.stderr)
            r=go(F/'scripts/check.py','local');self.assertEqual(r.returncode,5,'an explicit project-local path still runs: '+r.stdout+r.stderr)
    def test_paths_and_user_names_are_redacted(self):
        text=tools.tidy(f'{F}\\x and C:\\Users\\someone\\AppData\\ms-playwright and {Path.home()}')
        self.assertNotIn(str(F),text);self.assertNotIn('someone',text);self.assertNotIn(str(Path.home()),text)
    def test_unmanaged_entry_point_is_not_executed(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'.ai/scripts').mkdir(parents=True);(p/'.ai/scripts/graph.py').write_text('open("ran.txt","w").write("x")\n',encoding='utf8')
            with mock.patch.object(crewkit,'find_graphify',return_value=Path(sys.executable)):
                pr=tools.Probe('graphify',p,False);tools.probe_graphify(pr)
            self.assertFalse((p/'ran.txt').exists(),'a project script that is not the managed copy must not run during a check')
            self.assertEqual(pr.level,'installed');self.assertTrue([n for n in pr.notes if 'not executed' in n])
    def test_planted_executable_in_the_project_is_never_resolved(self):
        with tempfile.TemporaryDirectory() as t:
            d=Path(t);name='gh.exe' if os.name=='nt' else 'gh';(d/name).write_text('x');os.chmod(d/name,0o755)
            old=os.getcwd();os.chdir(d)
            try:
                from unittest import mock
                with mock.patch.object(os,'environ',dict(os.environ,PATH=os.pathsep.join([str(d),'.']))):
                    self.assertIsNone(tools.exe('gh'),'cwd and relative PATH entries are ignored')
            finally:os.chdir(old)
    def test_stderr_warnings_do_not_break_entry_point_discovery(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as t:
            p=Path(t);(p/'.ai/scripts').mkdir(parents=True);(p/'.ai/scripts/graph.py').write_bytes((F/'core/templates/graph.py').read_bytes())
            warn="warning: unable to access 'C:\\Users\\x/.config/git/ignore': Permission denied"      # seen in the Codex sandbox
            with mock.patch.object(crewkit,'find_graphify',return_value=Path(sys.executable)),mock.patch.object(tools,'run_split',return_value=(0,json.dumps(dict(status='fresh',available=True,graphify=sys.executable)),warn)):
                pr=tools.Probe('graphify',p,False);tools.probe_graphify(pr)
            self.assertIn('discoverable: yes',' '.join(pr.notes));self.assertEqual(pr.level,'executable')
            with mock.patch.object(crewkit,'find_graphify',return_value=Path(sys.executable)), mock.patch.object(tools,'run_split',return_value=(1,'{"status":"unavailable","available":false}',warn)):
                pr=tools.Probe('graphify',p,False)
                tools.probe_graphify(pr)
                self.assertEqual(pr.level,'installed')
    def test_entry_point_discovery_ignores_inherited_variables(self):
        env=tools.clean_env()
        self.assertFalse([k for k in env if k.startswith('CREWKIT_')])

class TaskChats(unittest.TestCase):
    """One chat per larger task: the rules reach a generated project (static wording only; no provider session runs here)."""
    def test_rules_reach_a_generated_project(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'p';subprocess.run(['git','init','-q',str(p)],check=True)
            for a in ('prepare','bootstrap'):subprocess.run([sys.executable,A,a,str(p)],check=True,capture_output=True)
            agents,flow,routing,models=[(p/f).read_text(encoding='utf8') for f in ('AGENTS.md','.ai/WORKFLOW.md','.ai/policies/routing.md','.ai/policies/model-routing.md')]
        self.assertIn('Task chats in .ai/WORKFLOW.md',agents);self.assertIn('Never spawn yourself as a subagent',agents);self.assertIn('If you replaced another agent in this chat or resume its task, follow Recovery',agents);self.assertIn("take over any other reservation only with the user's authorization",agents)
        rules=flow.split('# Task chats\n')[1].split('\n# ')[0]
        for need in ('start no other task chat','never adds a permission that the user did not give','reserves with its own slug','runs the required reviews',
                     'use_worktree false','is not a completion','at most ten lines','automatic cleanup from the primary checkout','Archive, do not delete',
                     'resumes the claim with the same owner','Keep the coordinating chat intact during active work','If no chat can be started', 'standalone publication or rollout', 'current owner and chat',
                     'without inherited transcript', 'context fresh', 'native create_thread', 'local environment',
                     'orca agent launch --agent AGENT --worktree active','only the launch command changes; every other rule of this section applies','report notify --via orca','Do not use orca worktree create','a missing prompt is never an approval','where AGENT is claude, codex or antigravity',
                     'A chat that changes no files needs no worktree', 'packet is the completion record',
                     'apply to Multi AI. In Single AI','First Mate changes no files until it has ended',
                     'existing approval and verification records', 'publication, merging or deployment only where they were said about this task','the one completion notice','task and report ID with location','If the notice was sent before the merge','no agent or command running','refuses every ignored file'):self.assertIn(need,rules)
        self.assertIn('Automatic model routing in core/policies/model-routing.md', rules)
        self.assertIn('before selecting a launch path', rules)
        self.assertIn('the eligible settings to apply before the first turn', rules)
        self.assertIn('Pause the affected assignment if eligible effective settings cannot be established', rules)
        launch = models.split('# Automatic model routing\n')[1].split('\n# ')[0]
        for need in ('before the first turn', 'exact revision, target, successful prerequisite checks',
                     'Critical capability floor for production work', 'settings and independence',
                     'If rollout eligibility or authority is uncertain, pause', 'no publication or deployment authority',
                     'explicit user choices', 'enforced provider settings', 'model and thinking',
                     'Keep authorized follow-up delivery with the existing task owner',
                     'A requested model alone is insufficient', 'missing runtime evidence as unverified',
                     'unless the user already authorized an eligible alternative',
                     'leave the affected assignment and any required gate blocked'):
            self.assertIn(need, launch)
        tiers = {
            'Economy': ('gpt-6.1-terra', 'low'),
            'Simple': ('gpt-6.2-sol', 'low'),
            'Balanced': ('gpt-6.2-sol', 'medium'),
            'Advanced': ('gpt-6.3-astra', 'medium'),
            'Critical': ('gpt-6.3-astra', 'medium'),
        }
        rows = [line.strip('|').split('|') for line in launch.splitlines() if line.startswith('| ')]
        selections = {cells[0].strip(): (cells[2].strip(), cells[3].strip()) for cells in rows[2:]}
        self.assertEqual(selections, tiers)
        self.assertIn('framework maintenance and publication-only work',agents)
        for rule in ('affected definitions, contracts, callers and tests','Expand to whole files','Recover truncated guidance','No hosted index','No duplicate scans, agents for routine commands','mandatory full reads','Keep required review diffs complete'):
            self.assertIn(rule,routing)
    def test_profile_opt_in_activates_both_providers_without_model_defaults(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / 'p'
            subprocess.run(['git', 'init', '-q', str(p)], check=True)
            run = lambda action: subprocess.run([sys.executable, A, action, str(p)], check=True, capture_output=True)
            run('prepare')
            run('bootstrap')
            profile_path = p / '.ai/project.json'
            profile = json.loads(profile_path.read_bytes())
            enabled = 'The owner enabled automatic model routing for this project.'
            agents = p / 'AGENTS.md'
            self.assertNotIn(enabled, agents.read_text(encoding='utf-8'))
            for value, expected in ((True, True), ('true', False), (1, False), (False, False)):
                with self.subTest(value=value):
                    profile['automatic_model_routing'] = value
                    profile_path.write_text(json.dumps(profile), encoding='utf-8')
                    run('sync')
                    self.assertEqual(enabled in agents.read_text(encoding='utf-8'), expected)
                    codex = tomllib.loads((p / '.codex/agents/reviewer.toml').read_text(encoding='utf-8'))
                    self.assertNotIn('model', codex)
                    self.assertNotIn('model_reasoning_effort', codex)
                    claude = (p / '.claude/agents/reviewer.md').read_text(encoding='utf-8')
                    self.assertNotIn('\nmodel:', claude.split('---')[1])
                    self.assertNotIn('\neffort:', claude.split('---')[1])
                    self.assertFalse((p / '.codex/config.toml').exists())
                    self.assertFalse((p / '.claude/settings.json').exists())
            self.assertEqual((p / 'CLAUDE.md').read_text(encoding='utf-8').strip(), '@AGENTS.md')


    def test_execution_and_recovery_reach_both_providers(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'p'
            subprocess.run(['git','init','-q',str(p)],check=True)
            for action in ('prepare','bootstrap'):
                subprocess.run([sys.executable,A,action,str(p)],check=True,capture_output=True)
            read=lambda f:(p/f).read_text(encoding='utf8')
            self.assertEqual(read('CLAUDE.md').strip(),'@AGENTS.md')
            self.assertIn('.ai/policies/routing.md',read('AGENTS.md'))
            for name in ('policies/routing.md','WORKFLOW.md','packet.json'):
                canonical=F/'core'/('' if name.startswith('policies/') else 'templates')/name
                self.assertEqual(read('.ai/'+name).strip(),canonical.read_text(encoding='utf8').strip())
            recovery=json.loads(read('.ai/packet.json'))['recovery']
            self.assertEqual(json.loads(read('.ai/packet.json'))['skill_evidence'], [])
            self.assertIsNone(json.loads(read('.ai/packet.json'))['compact_notes'])
            self.assertIn('checkpoint OWNER TASK',read('.ai/WORKFLOW.md'))
            self.assertIn('Efficiency changes',read('.ai/policies/delivery.md'))
            for rule in ('Quality before efficiency','Match each role','debugging rule','returned content','skill_evidence','Always-on Ponytail'):
                self.assertIn(rule, read('.ai/policies/routing.md'))
            for rule in ('CREWKIT_TOOLS_HOME','--workflow benchmark --deep','each review verdict immediately','unknown exits'):
                self.assertIn(rule, read('.ai/WORKFLOW.md'))
            self.assertEqual(recovery,dict(session_id=None,model=None,effort=None,head=None,local_changes=None,pending_operations=[]))
            for rule in ('existing handle','Reattach or reconcile effects','Truncated output never proves success','including local edits','Rerun on uncertainty','all required final gates','no delegation permission'):
                self.assertIn(rule,read('.ai/policies/routing.md'))
            for rule in ('no outstanding operations or agents','After interruption, handoff or compaction','before edits or any gated action','Stop on unresolved ownership, authority or pending effects','A packet never grants permission','first unmet gate','Older packets','Keep interrupted benchmark segments separate'):
                self.assertIn(rule,read('.ai/WORKFLOW.md'))
    def test_prompt_asks_for_task_chats_within_the_authorization(self):
        prompt=(F/'CHAT_SETUP_GUIDE.md').read_text(encoding='utf8').split('## 00 - First Mate')[1].split('### One chat per task')[0]
        quoted='\n'.join(l for l in prompt.splitlines() if l.startswith('>'))
        for need in ('fresh, visible Task chat for each new substantial assignment','for that task only','never delete it','does not expand the approved task scope'):self.assertIn(need,quoted)
        maintenance=(F/'CHAT_SETUP_GUIDE.md').read_text(encoding='utf8').split('## 04 - AI Infrastructure')[1].split('## 05')[0]
        for need in ('I explicitly ask you to start one fresh, visible Task chat', 'maintenance or publication assignment',
                     'Automatic model routing', 'its existing authorizations', 'their current owner'):
            self.assertIn(need,maintenance)

class SkillTableAndReviewOrder(unittest.TestCase):
    """The wording reaches a generated project and both provider adapters (static; no provider session runs here)."""
    def test_rules_reach_policies_and_agents(self):
        table='| Publish an event | `outbox-pattern` |'
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'p';subprocess.run(['git','init','-q',str(p)],check=True)
            subprocess.run([sys.executable,A,'prepare',str(p)],check=True,capture_output=True)
            (p/'.ai/project').mkdir(parents=True,exist_ok=True);(p/'.ai/project/engineering.md').write_text('| Task | Skills |\n|---|---|\n'+table+'\n',encoding='utf8')
            subprocess.run([sys.executable,A,'bootstrap',str(p)],check=True,capture_output=True)
            read=lambda f:(p/f).read_text(encoding='utf8')
            self.assertIn(table,read('.ai/engineering.md'))
            routing,delivery=read('.ai/policies/routing.md'),read('.ai/policies/delivery.md')
            for need in ('take the skills of the matching rows','never load the whole table','Quick work does not use it','which counts as loaded. Before design or edits, list every'):self.assertIn(need,routing)
            for need in ('do not argue that the change is right','claims to check, not as evidence'):self.assertIn(need,delivery)
            parts=[delivery.index(x) for x in ('Order it: acceptance criteria','then the diff','then verification results',"last the author's explanation")];self.assertEqual(parts,sorted(parts))
            for role in ('reviewer','security'):
                for f in (f'.claude/agents/{role}.md',f'.codex/agents/{role}.toml'):self.assertIn("before you read the author's explanation",read(f),f)

class RulesOnDemand(unittest.TestCase):
    """The rules every task reads stay short, and every file with rules for one situation can be found from them (static wording)."""
    FILES=('discussion.md','code-graph.md','model-routing.md','workspace.md')
    def read(self,name):return (F/'core/policies'/name).read_text(encoding='utf8')
    def test_core_names_every_file_and_stays_short(self):
        self.assertEqual({p.name for p in (F/'core/policies').glob('*')},{'routing.md','delivery.md',*self.FILES})
        table=self.read('routing.md').split('# Rules to read when they apply\n')[1].split('\n# ')[0]
        for name in self.FILES:self.assertIn(f'| {name} |',table)
        for need in ('Do not read them at the start of a task','read it when you are unsure','never a reason to skip its rule','A Careful or Critical route needs discussion.md and code-graph.md before design',"context.evidence_refs"):self.assertIn(need,table)
        self.assertLess(len(self.read('routing.md'))+len(self.read('delivery.md')),25000)
    def test_moved_rules_keep_their_gates(self):
        ws=self.read('workspace.md')
        for need in ('# Merge gate','before every authorized merge of a pull request','# Temporary workspace','# Cleanup','Never use global prune, force deletion or broad globs','the security rule under Evidence and permissions in delivery.md','require explicit authorization'):self.assertIn(need,ws)
        d=self.read('delivery.md')
        for need in ('Read .ai/policies/workspace.md before you create','before every merge of a pull request and before any cleanup','no pull request is merged without the gate command','coord.py handover OWNER TASK','Cost never decides against the rules above','go on without waiting'):self.assertIn(need,d)
    def test_short_model_case_matches_the_table(self):
        row=next(l for l in self.read('model-routing.md').splitlines() if l.startswith('| Balanced |')).split('|')
        short=self.read('routing.md').split('# Automatic model routing\n')[1].split('\n# ')[0]
        self.assertIn(f'Codex {row[3].strip()} {row[4].strip()}',short)
        self.assertIn('Sonnet for Simple and Balanced',self.read('model-routing.md'));self.assertIn('Claude Sonnet medium',short)
        self.assertIn('prefer gemini-4-neon-medium',self.read('model-routing.md'));self.assertIn('gemini-4-neon-medium',short)
        for need in ("Applies only after the user's explicit opt-in for the project (AGENTS.md states it), the session or the assignment",'a requested model alone is insufficient','establish eligible effective settings','mark missing runtime evidence unverified','never authorize a change of model','no delegation permission','security, Careful or Critical work','No nested CLI sessions'):self.assertIn(need,short)
    def test_files_and_codex_wait_rule_reach_projects(self):
        for providers,expected in ((['codex','claude'],True),(['claude'],False)):
            with self.subTest(providers=providers),tempfile.TemporaryDirectory() as t:
                p=Path(t)/'p';subprocess.run(['git','init','-q',str(p)],check=True)
                run=lambda a:subprocess.run([sys.executable,A,a,str(p)],check=True,capture_output=True)
                run('prepare');(p/'.ai').mkdir(exist_ok=True)
                (p/'.ai/project.json').write_text(json.dumps(dict(name='p',profiles=['base'],skills=[],providers=providers)))
                run('bootstrap')
                for name in self.FILES:self.assertEqual((p/'.ai/policies'/name).read_text(encoding='utf8').strip(),self.read(name).strip())
                agents=(p/'AGENTS.md').read_text(encoding='utf8')
                self.assertEqual('Codex only: wait for a long command' in agents,expected)
                self.assertEqual('"yield_time_ms": 300000' in agents,expected)

class ReportsPolicy(unittest.TestCase):
    """Cross-session reports: rules, procedure and chat prompts (static; the lifecycle itself is tested in test_coord.py)."""
    def test_wording(self):
        r=(F/'core/policies/routing.md').read_text(encoding='utf8')
        for need in ('# Reports','Multi AI only','reads the whole report before any consequential decision','a delivered notice is never processing'):self.assertIn(need,r)
        w=(F/'core/templates/WORKFLOW.md').read_text(encoding='utf8')
        for need in ('# Reports between sessions','report create SOURCE','report notify SOURCE ID --via','--failed','report overview','report read ME ID','report review ID','report decide ME ID','report process ME ID','report ack SOURCE ID','Never treat a delivered message as a processed report'):self.assertIn(need,w)
        g=(F/'CHAT_SETUP_GUIDE.md').read_text(encoding='utf8')
        self.assertIn('## Reports between chats',g)
        r2=(F/'core/policies/routing.md').read_text(encoding='utf8')
        for need in ('# Tools','python .ai/scripts/tools.py --workflow NAME','agent-verified level exists only when a real provider session used the tool','one line per important tool','Name a tool as used only with execution evidence'):self.assertIn(need,r2)
        agents=(F/'core/templates/AGENTS.multi.md').read_text(encoding='utf8')
        for doc in (r,w,g,agents):
            self.assertNotIn('each milestone',doc.lower())
            self.assertNotIn('tell the source',doc.lower())
            self.assertIn('one notice',doc.lower())
        for scenario in ('Intermediate milestones','partial audits','routine test results','PR creation alone',
                         'concise escalation only','no report and no notice','no lifecycle messages',
                         'report list --all','report show ID','never resend'):
            self.assertIn(scenario,w)
        self.assertEqual(g.count('Follow the completion-only rule'),5)
        self.assertIn('coord.py report overview',g.split('## 00 - First Mate')[1].split('## 01')[0])
    def test_nothing_project_specific(self):
        for f in ('core/templates/coord.py','core/templates/WORKFLOW.md','core/policies/routing.md','CHAT_SETUP_GUIDE.md'):
            t=(F/f).read_text(encoding='utf8')
            for bad in ('Courier','courier','C:\\Users','denbl'):self.assertNotIn(bad,t,f)
class LockAdvance(unittest.TestCase):
    """A legitimately merged lock update must not strand a checkout whose receipt is one framework step behind."""
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);b=Path(tmp.name)
        self.fw=b/'fw';subprocess.run(['git','clone','-q','--no-hardlinks',str(F),str(self.fw)],check=True)
        g=lambda *a:subprocess.run(['git','-C',str(self.fw),'-c','user.name=T','-c','user.email=t@e.invalid',*a],check=True,capture_output=True)
        self.g=g;g('checkout','-q','--detach','HEAD')
        self.p=b/'proj';subprocess.run(['git','init','-q',str(self.p)],check=True)
        self.run_fw('prepare');self.run_fw('bootstrap')
        self.rev_a=self.rev()
        (self.fw/'core/policies/routing.md').write_text((self.fw/'core/policies/routing.md').read_text(encoding='utf8')+'\nAn extra sentence.\n',encoding='utf8')
        g('commit','-qam','framework step')
        self.rev_b=self.rev()
    def rev(self):return subprocess.check_output(['git','-C',str(self.fw),'rev-parse','HEAD'],text=True).strip()
    def run_fw(self,action,*a,fw=None):
        return subprocess.run([sys.executable,str((fw or self.fw)/'scripts/crewkit.py'),action,str(self.p),*a],text=True,capture_output=True)
    def receipt(self):
        out=subprocess.check_output([sys.executable,'-c',"import sys;sys.path.insert(0,sys.argv[1]);import crewkit;from pathlib import Path;print(crewkit.vault_of(Path(sys.argv[2]))[1])",str(self.fw/'scripts'),str(self.p)],text=True).strip()
        return Path(out)
    def behind(self):
        """The state after a merged PR changed the lock and managed files: a checkout whose receipt still holds the old lock."""
        r=self.receipt();old=r.read_bytes()
        done=self.run_fw('sync');self.assertEqual(done.returncode,0,done.stderr)
        r.write_bytes(old)
    def doctor(self):
        return json.loads(self.run_fw('doctor','--json').stdout)
    def test_defect_reproduced_and_fixed(self):
        self.behind()
        self.assertEqual(self.rev_a!=self.rev_b,True)
        d=self.doctor();rc=[c for c in d['checks'] if c['id']=='RC01'][0]
        self.assertEqual(rc['status'],'WARN');self.assertIn('verified framework step',rc['message'] if 'message' in rc else json.dumps(rc))
        again=self.run_fw('sync');self.assertEqual(again.returncode,0,again.stderr)
        self.assertIn('verified step forward',again.stdout)
        self.assertEqual(self.receipt().read_bytes(),(self.p/'.ai/crewkit.lock.json').read_bytes())
        self.assertEqual([c for c in self.doctor()['checks'] if c['id']=='RC01'][0]['status'],'PASS')
        self.assertNotIn('verified step',self.run_fw('sync').stdout)
    def lock_and_receipt(self):
        self.behind()
        return self.p/'.ai/crewkit.lock.json',self.receipt()
    def refused(self,note):
        result=self.run_fw('sync')
        self.assertNotEqual(result.returncode,0,note)
        self.assertNotEqual(self.receipt().read_bytes(),(self.p/'.ai/crewkit.lock.json').read_bytes(),'the receipt must not follow a refused lock: '+note)
    def test_malformed_lock_shapes_are_refused(self):
        lock,r=self.lock_and_receipt();d=json.loads(lock.read_bytes())
        d['framework']='x';lock.write_bytes((json.dumps(d,indent=2,sort_keys=True)+'\n').encode())
        self.refused('framework as a string')
        self.assertNotEqual(self.run_fw('doctor').returncode,0)
    def test_ahead_of_installed_framework_is_refused(self):
        self.lock_and_receipt();self.g('checkout','-q',self.rev_a)        # the installed framework is older than the lock
        self.refused('lock ahead of installed framework')
        self.assertEqual([c for c in self.doctor()['checks'] if c['id']=='RC01'][0]['status'],'FAIL')
    def newer_framework_commit(self):
        f=self.fw/'core/policies/routing.md';f.write_text(f.read_text(encoding='utf8')+'\nA later framework sentence.\n',encoding='utf8')
        self.g('commit','-qam','later framework step')
    def test_lock_from_an_older_framework_revision_is_accepted_when_it_reproduces(self):
        lock,r=self.lock_and_receipt()          # lock rendered at B, receipt still at A
        self.newer_framework_commit()           # the installed framework is now C, newer than the lock
        self.assertEqual([c for c in self.doctor()['checks'] if c['id']=='RC01'][0]['status'],'WARN')
        result=self.run_fw('sync');self.assertEqual(result.returncode,0,result.stderr);self.assertIn('verified step forward',result.stdout)
        self.assertIn('A later framework sentence',(self.p/'.ai/policies/routing.md').read_text(encoding='utf8'),'sync then brings the files to the installed revision')
        self.assertEqual(self.run_fw('sync').stdout.strip().splitlines()[0],'0 changes')
    def test_forged_lock_naming_an_older_real_revision_is_refused(self):
        lock,r=self.lock_and_receipt();f=self.p/'.ai/policies/routing.md'
        f.write_bytes(f.read_bytes()+b'forged\n')
        d=json.loads(lock.read_bytes());d['files']['.ai/policies/routing.md']=hashlib.sha256(f.read_bytes()).hexdigest()
        lock.write_bytes((json.dumps(d,indent=2,sort_keys=True)+'\n').encode())
        self.newer_framework_commit()
        self.refused('forged lock at an older real revision')
        self.assertEqual([c for c in self.doctor()['checks'] if c['id']=='RC01'][0]['status'],'FAIL')
    def test_render_at_refuses_free_form_revisions_and_ignores_the_project_directory(self):
        from unittest import mock
        sys.path.insert(0,str(F/'scripts'));import crewkit
        for bad in ('--output=x','main','HEAD:README.md','',None,'a'*39):self.assertIsNone(crewkit.render_at(bad,self.p,{})[0],bad)
        evil=self.p/'hashlib.py';evil.write_text('open("PWNED","w").write("x")\n');old=os.getcwd()
        try:
            os.chdir(self.p);head=subprocess.check_output(['git','-C',str(self.fw),'rev-parse','HEAD']).decode().strip()
            with mock.patch.object(crewkit,'F',self.fw):crewkit.render_at(head,self.p,{})
        finally:os.chdir(old)
        self.assertFalse((self.p/'PWNED').exists() or (Path.cwd()/'PWNED').exists(),'a project file shadowed a stdlib module')
    def test_dirty_installed_framework_is_refused(self):
        self.lock_and_receipt();f=self.fw/'core/policies/routing.md';f.write_text(f.read_text(encoding='utf8')+'x',encoding='utf8')
        self.refused('dirty installed framework')
    def test_deleted_tracked_file_is_refused(self):
        self.lock_and_receipt();(self.p/'.ai/policies/routing.md').unlink()
        self.refused('deleted tracked file')
        self.assertEqual([c for c in self.doctor()['checks'] if c['id']=='RC01'][0]['status'],'FAIL')
    def test_head_step_with_broken_render_preserves_doctor_json(self):
        self.behind()
        p=self.p/'.ai/project.json'
        profile=json.loads(p.read_bytes())
        profile['profiles'].append('missing-profile')
        p.write_text(json.dumps(profile))
        failures={c['id'] for c in self.doctor()['checks'] if c['status']=='FAIL'}
        self.assertTrue({'LK05','RC01'} <= failures,failures)

    def test_head_step_refuses_extra_paths(self):
        lock,r=self.lock_and_receipt()
        before=r.read_bytes()
        k='.ai/policies/local-note.md'
        f=self.p/k
        f.write_bytes(b'local note')
        d=json.loads(lock.read_bytes())
        d['files'][k]=hashlib.sha256(f.read_bytes()).hexdigest()
        lock.write_bytes(json.dumps(d).encode())
        self.assertNotEqual(self.run_fw('sync','--dry-run').returncode,0)
        self.refused('extra path at installed HEAD')
        self.assertEqual(f.read_bytes(),b'local note')
        self.assertEqual(r.read_bytes(),before)
        self.assertEqual(next(c for c in self.doctor()['checks'] if c['id']=='RC01')['status'],'FAIL')

    def test_forged_consistent_lock_is_caught_by_doctor_and_overwritten_by_sync(self):
        lock,r=self.lock_and_receipt();f=self.p/'.ai/policies/routing.md';canonical=f.read_bytes()
        f.write_bytes(canonical+b'forged\n')
        d=json.loads(lock.read_bytes());d['files']['.ai/policies/routing.md']=hashlib.sha256(f.read_bytes()).hexdigest()
        lock.write_bytes((json.dumps(d,indent=2,sort_keys=True)+'\n').encode())
        failed=[c['id'] for c in self.doctor()['checks'] if c['status']=='FAIL']
        self.assertTrue(failed,'doctor must fail on a lock that does not equal the render of its revision')
        self.assertEqual(self.run_fw('sync').returncode,0)
        self.assertEqual(f.read_bytes(),canonical,'sync re-renders the canonical file over the forged one')

    def test_local_edits_hand_edited_locks_downgrades_and_dirty_locks_are_still_refused(self):
        for name in ('edited file','edited lock','downgrade','dirty','other project'):
            with self.subTest(name):
                self.behind()
                lock=self.p/'.ai/crewkit.lock.json';original=lock.read_bytes();r=self.receipt();receipt=r.read_bytes()
                if name=='edited file':
                    f=self.p/'.ai/policies/routing.md';f.write_bytes(f.read_bytes()+b'local edit\n')
                elif name=='edited lock':
                    d=json.loads(original);k=sorted(d['files'])[0];d['files'][k]='0'*64;lock.write_bytes((json.dumps(d,indent=2,sort_keys=True)+'\n').encode())
                elif name=='downgrade':
                    d=json.loads(original);o=json.loads(receipt);r.write_bytes(original);lock.write_bytes(receipt)    # receipt at B, lock at A
                elif name=='dirty':
                    d=json.loads(original);d['framework']['dirty']=True;lock.write_bytes((json.dumps(d,indent=2,sort_keys=True)+'\n').encode())
                else:
                    d=json.loads(original);d['project']='someone-else';lock.write_bytes((json.dumps(d,indent=2,sort_keys=True)+'\n').encode())
                result=self.run_fw('sync')
                self.assertNotEqual(result.returncode,0,name)
                self.assertTrue('differs from external receipt' in result.stderr or 'differ' in result.stderr or 'local change' in result.stderr,result.stderr[-300:])
                rc=[c for c in self.doctor()['checks'] if c['id']=='RC01'][0]['status']
                self.assertIn(rc,('FAIL','WARN','PASS') if name=='edited file' else ('FAIL',),name)
                lock.write_bytes(original);r.write_bytes(receipt)
                if name=='edited file':f.write_bytes(f.read_bytes().replace(b'local edit\n',b''))
                if name=='downgrade':r.write_bytes(receipt)
class DeliveryRules(unittest.TestCase):
    """#16 and #17: wording that real sessions followed (static check only; behavior is in the trial evidence)."""
    def test_delivery_policy_wording(self):
        d=(F/'core/policies/delivery.md').read_text(encoding='utf8')
        self.assertIn('Create no branch, commit, push or PR unless the user asked',(F/'core/templates/AGENTS.md').read_text(encoding='utf8'))
        for need in ('A local commit and a new branch need the user\'s request or the project\'s own Git policy','otherwise leave the work uncommitted','run the reviewer again on the changed code before delivery','Never substitute self-review for required independence','Every new or changed observable behavior must have appropriate automated test coverage','Running existing tests alone is not sufficient evidence','obtain explicit acceptance of the testing gap before delivery'):self.assertIn(need,d)
class Readiness(unittest.TestCase):
    """#11: one deterministic readiness result from the doctor rows."""
    def row(self,status,kind=None):return dict(status=status,kind=kind)
    def test_rules(self):
        sys.path.insert(0,str(F/'scripts'));import infra
        r=infra.readiness
        self.assertEqual(r([self.row('PASS'),self.row('SKIP')]),'READY')
        self.assertEqual(r([self.row('WARN','expected'),self.row('WARN','advice')]),'READY')
        self.assertEqual(r([self.row('WARN','expected'),self.row('WARN')]),'READY WITH LIMITATIONS')
        self.assertEqual(r([self.row('WARN','advice'),self.row('FAIL')]),'BLOCKED')
        self.assertEqual(r([]),'READY')
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.p=Path(t.name)/'proj'
        subprocess.run(['git','init','-q',self.p],check=True)
        self.env=dict(os.environ,CREWKIT_HOME=str(F))   # the checkout under test, not the one installed on this machine
        for a in ('prepare','bootstrap'):subprocess.run([sys.executable,A,a,self.p],check=True,capture_output=True,env=self.env)
    def doctor(self):
        r=subprocess.run([sys.executable,A,'doctor',self.p,'--json'],text=True,capture_output=True,env=self.env);return json.loads(r.stdout)
    def test_fresh_install_is_ready_and_notes_stay_visible(self):
        d=self.doctor();self.assertEqual(d['readiness'],'READY')
        self.assertEqual(d['notes']['expected'],['GT03']);self.assertEqual(d['notes']['advice'],['GT04'])
        text=subprocess.run([sys.executable,A,'doctor',self.p],text=True,capture_output=True,env=self.env).stdout
        self.assertIn('(expected)',text);self.assertIn('(advice)',text);self.assertIn('readiness: READY; expected: GT03; advice: GT04',text)
    def test_partially_tracked_files_are_a_limitation(self):
        subprocess.run(['git','-C',str(self.p),'add','AGENTS.md'],check=True,capture_output=True)
        d=self.doctor();self.assertEqual(d['readiness'],'READY WITH LIMITATIONS');self.assertEqual(d['notes']['expected'],[])
    def test_integrity_failure_blocks(self):
        (self.p/'AGENTS.md').write_text('edited by hand\n')
        d=self.doctor();self.assertEqual(d['readiness'],'BLOCKED')
class Maintenance(unittest.TestCase):
    def tmp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);return Path(t.name)
    def test_backup_retention(self):
        sys.path.insert(0,str(F/'scripts'))
        import crewkit,time
        base=self.tmp();v=base/'k1'
        def snap(name,valid=True,keep=False):
            d=v/name;d.mkdir(parents=True)
            if valid:(d/'diff.json').write_text('{}')
            if keep:(d/'keep').write_text('')
        names=[f'20261201-00000000000{i}' for i in range(1,8)]
        for n in names:snap(n)
        snap('20261201-000000000000',keep=True)        # marked recovery point, oldest
        snap('20261201-000000000003x'[:21],valid=False) if False else None
        snap('20261202-000000000009',valid=False)      # failed attempt, newest, invalid
        (base/'gone').mkdir();(base/'gone'/'root.txt').write_text(str(base/'nowhere'))
        (base/'live').mkdir();(base/'live'/'root.txt').write_text(str(base))
        (base/'legacy').mkdir()
        (base/'marked').mkdir();(base/'marked'/'root.txt').write_text(str(base/'nowhere'));(base/'marked'/'20261101-000000000001').mkdir();(base/'marked'/'20261101-000000000001'/'keep').write_text('')
        (base/'young').mkdir();(base/'young'/'root.txt').write_text(str(base/'nowhere'))
        old=time.time()-40*86400
        for k in ('gone','live','legacy','marked'):os.utime(base/k,(old,old))
        crewkit.prune(v)
        left=sorted(d.name for d in v.iterdir())
        self.assertEqual(left,['20261201-000000000000','20261201-000000000005','20261201-000000000006','20261201-000000000007','20261202-000000000009'])
        self.assertEqual(sorted(d.name for d in base.iterdir()),['k1','live','marked','young'])
    def test_failed_sync_never_prunes_the_last_valid_backup(self):
        sys.path.insert(0,str(F/'scripts'))
        import crewkit
        v=self.tmp()/'k'
        for i in (1,2):(v/f'20261201-00000000000{i}').mkdir(parents=True)
        (v/'20261201-000000000001'/'diff.json').write_text('{}')
        crewkit.prune(v)
        self.assertTrue((v/'20261201-000000000001'/'diff.json').exists())
    def test_graphify_discovery_order(self):
        if shutil.which('graphify'):self.skipTest('graphify is on PATH here; the order test needs a clean PATH')
        scripts=self.tmp()/'fw'/'scripts';shutil.copytree(F/'scripts',scripts,ignore=shutil.ignore_patterns('__pycache__'))
        fw=scripts.parent;repo=self.tmp();subprocess.run(['git','init','-q',repo],check=True)
        def tool(d,name):
            d.mkdir(parents=True,exist_ok=True);f=d/name;f.write_text('x');return f
        def found(**env):
            e={k:v for k,v in os.environ.items() if k not in('CREWKIT_GRAPHIFY',)};e.update(env,CREWKIT_GRAPHIFY_UNCHECKED='1')
            r=subprocess.run([sys.executable,'-c',"import sys;sys.path.insert(0,sys.argv[1]);import crewkit;print(crewkit.find_graphify())",str(scripts)],cwd=repo,env=e,text=True,capture_output=True)
            self.assertEqual(r.returncode,0,r.stderr);return r.stdout.strip()
        self.assertEqual(found(),'None')
        venv=tool(fw/'.venv'/'Scripts','graphify.exe');tool(fw/'.venv'/'bin','graphify')
        self.assertEqual(Path(found()),venv if os.name=='nt' else fw/'.venv'/'bin'/'graphify')
        onpath=tool(self.tmp(),'graphify.bat' if os.name=='nt' else 'graphify')
        if os.name!='nt':onpath.chmod(0o755)
        self.assertEqual(Path(found(PATH=str(onpath.parent)+os.pathsep+os.environ['PATH'])),onpath)
        cfg=tool(self.tmp(),'cfg-graphify')
        subprocess.run(['git','config','crewkit.graphify',str(cfg)],cwd=repo,check=True)
        self.assertEqual(Path(found(PATH=str(onpath.parent)+os.pathsep+os.environ['PATH'])),cfg)
        env_tool=tool(self.tmp(),'env-graphify')
        self.assertEqual(Path(found(CREWKIT_GRAPHIFY=str(env_tool))),env_tool)
    def test_broken_graphify_is_not_discovered(self):
        scripts=self.tmp()/'fw'/'scripts';shutil.copytree(F/'scripts',scripts,ignore=shutil.ignore_patterns('__pycache__'))
        bad=self.tmp()/'graphify.exe';bad.write_text('not an executable')
        e={k:v for k,v in os.environ.items() if k!='CREWKIT_GRAPHIFY_UNCHECKED'};e['CREWKIT_GRAPHIFY']=str(bad)
        r=subprocess.run([sys.executable,'-c',"import sys;sys.path.insert(0,sys.argv[1]);import crewkit;print(crewkit.find_graphify())",str(scripts)],cwd=self.tmp(),env=e,text=True,capture_output=True)
        self.assertEqual(r.stdout.strip(),'None')
    def test_graph_is_optional(self):
        scripts=self.tmp()/'scripts';shutil.copytree(F/'scripts',scripts,ignore=shutil.ignore_patterns('__pycache__'))
        repo=self.tmp();subprocess.run(['git','init','-q',repo],check=True)
        (repo/'.gitignore').write_text('.ai/cache/\n')
        env=dict(os.environ,CREWKIT_GRAPHIFY='')
        r=subprocess.run([sys.executable,scripts/'graph.py','status'],cwd=repo,env=env,text=True,capture_output=True)
        self.assertNotEqual(r.returncode,0)
        self.assertIn('graphify not installed',r.stderr)

class GraphRouting(unittest.TestCase):
    """Code graph: routing rules, project entry point, freshness, impact and the fallback."""
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.t=Path(t.name)
    def repo(self,files):
        r=self.t/'proj';subprocess.run(['git','init','-q',r],check=True)
        (r/'.gitignore').write_text('.ai/cache/\n')
        for name,text in files.items():
            (r/name).parent.mkdir(parents=True,exist_ok=True);(r/name).write_text(text,encoding='utf-8')
        return r
    def gr(self,repo,*a,env=None):
        return subprocess.run([sys.executable,F/'scripts/graph.py',*a],cwd=repo,env=env or os.environ,text=True,encoding='utf-8',errors='replace',capture_output=True)
    def commit(self,repo,msg):
        subprocess.run(['git','add','-A'],cwd=repo,check=True)
        subprocess.run(['git','-c','user.name=T','-c','user.email=t@example.invalid','commit','-q','-m',msg],cwd=repo,check=True)
    def need_graphify(self):
        sys.path.insert(0,str(F/'scripts'));import crewkit
        if not crewkit.find_graphify():self.skipTest('graphify is optional and not installed')
    def no_graphify_env(self):
        if shutil.which('graphify'):self.skipTest('graphify is on PATH here')
        return dict(os.environ,CREWKIT_GRAPHIFY='',GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1')
    def isolated_scripts(self):
        scripts=self.t/'fw/scripts';shutil.copytree(F/'scripts',scripts,ignore=shutil.ignore_patterns('__pycache__'))
        return scripts
    def test_policy_routes_the_graph(self):
        routing=(F/'core/policies/code-graph.md').read_text(encoding='utf8')
        for need in ('# Code graph','strongly recommended before removing or renaming an event','Skip it for styling','python .ai/scripts/graph.py','Never treat a stale, missing or unavailable graph as evidence','Never conclude from it that no consumer','Graph: available yes/no'):self.assertIn(need,routing)
        for role in ('explorer','architect','reviewer','security','backend','frontend','first-mate'):self.assertIn('graph',(F/'core/roles'/f'{role}.md').read_text(encoding='utf8').lower(),role)
        self.assertIn('Graph tool-evidence line',(F/'core/policies/delivery.md').read_text(encoding='utf8'))
        self.assertIn('graph',json.loads((F/'core/templates/packet.json').read_text(encoding='utf8'))['context'])
    def test_project_entry_point_is_rendered_and_falls_back(self):
        env=self.no_graphify_env()
        r=self.t/'proj';subprocess.run(['git','init','-q',r],check=True)
        (r/'.ai').mkdir();(r/'.ai/project.json').write_text(json.dumps(dict(name='proj',profiles=['base'],providers=['claude'],execution='single',base=None,commands={},skills=[],source_roots=[],sensitive=[],publish='explicit permission')))
        subprocess.run([sys.executable,A,'prepare',r],check=True,capture_output=True);subprocess.run([sys.executable,A,'bootstrap',r],check=True,capture_output=True)
        wrapper=r/'.ai/scripts/graph.py'
        self.assertTrue(wrapper.exists())
        self.assertNotIn(str(Path.home()),wrapper.read_text())
        lost=subprocess.run([sys.executable,wrapper,'status'],cwd=r,env=env,text=True,capture_output=True)
        self.assertNotEqual(lost.returncode,0);self.assertIn('use source',lost.stderr)
        fw=self.isolated_scripts().parent
        found=subprocess.run([sys.executable,wrapper,'status','--json'],cwd=r,env=dict(env,CREWKIT_HOME=str(fw)),text=True,capture_output=True)
        self.assertEqual(json.loads(found.stdout)['status'],'unavailable');self.assertNotEqual(found.returncode,0)
    def test_fallback_without_graphify_reports_and_never_fabricates(self):
        env=self.no_graphify_env()
        repo=self.repo({'a.py':'class A: pass\n'})
        scripts=self.isolated_scripts()
        for op in (['status'],['ensure'],['impact','A'],['explain','A']):
            r=subprocess.run([sys.executable,scripts/'graph.py',*op],cwd=repo,env=env,text=True,capture_output=True)
            self.assertNotEqual(r.returncode,0,op);self.assertIn('use source',r.stderr,op);self.assertEqual(r.stdout.strip(),'',op)
    def test_freshness_follows_content_not_commits(self):
        self.need_graphify()
        repo=self.repo({'svc_a/pyproject.toml':'[project]\nname="a"\n','svc_a/events.py':'class OrderPlaced:\n    pass\n','svc_b/pyproject.toml':'[project]\nname="b"\n','svc_b/consumer.py':'from svc_a.events import OrderPlaced\n\ndef handle(e: OrderPlaced):\n    return e\n','svc_c/wiring.py':'ROUTES = {"OrderPlaced": None}\n'})
        self.commit(repo,'init')
        self.assertNotEqual(self.gr(repo,'status').returncode,0)
        self.assertIn('missing',self.gr(repo,'status').stderr)
        built=self.gr(repo,'ensure');self.assertEqual(built.returncode,0,built.stderr);self.assertIn('fresh',built.stdout)
        self.assertIn('reused',self.gr(repo,'ensure').stdout)
        (repo/'README.md').write_text('docs only\n');self.commit(repo,'docs')
        self.assertEqual(self.gr(repo,'status').returncode,0)
        doc=json.loads(self.gr(repo,'status','--json').stdout)
        self.assertEqual(doc['status'],'fresh');self.assertEqual(set(doc['coverage']['components']),{'svc_a','svc_b','svc_c'})
        (repo/'svc_c/wiring.py').write_text('ROUTES = {"OrderPlaced": 1}\n')
        stale=self.gr(repo,'status');self.assertNotEqual(stale.returncode,0);self.assertIn('1 modified',stale.stderr)
        refused=self.gr(repo,'impact','OrderPlaced');self.assertNotEqual(refused.returncode,0);self.assertIn('use source',refused.stderr);self.assertEqual(refused.stdout,'')
        lead=self.gr(repo,'impact','OrderPlaced','--allow-stale');self.assertIn('STALE',lead.stderr)
        self.assertIn('rebuilt',self.gr(repo,'ensure').stdout)
    def test_impact_reports_components_and_what_the_graph_cannot_see(self):
        self.need_graphify()
        repo=self.repo({'svc_a/pyproject.toml':'[project]\nname="a"\n','svc_a/events.py':'class OrderPlaced:\n    pass\n','svc_b/pyproject.toml':'[project]\nname="b"\n','svc_b/consumer.py':'from svc_a.events import OrderPlaced\n\ndef handle(e: OrderPlaced):\n    return e\n','svc_c/wiring.py':'ROUTES = {"OrderPlaced": None}\n'})
        self.commit(repo,'init');self.assertEqual(self.gr(repo,'ensure').returncode,0)
        r=self.gr(repo,'impact','OrderPlaced');self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn('graph: fresh',r.stdout);self.assertIn('limits:',r.stdout);self.assertIn('cross-check',r.stdout)
        gap=r.stdout.split('cross-check',1)[1]
        self.assertIn('svc_c/wiring.py',gap)
        self.assertNotIn('Courier',r.stdout)
        none=self.gr(repo,'impact','NoSuchSymbol');self.assertNotEqual(none.returncode,0);self.assertIn('proves nothing',none.stderr)

    def test_discovery_never_runs_a_graphify_planted_in_the_checkout(self):
        if shutil.which('graphify'):self.skipTest('graphify is on PATH here')
        repo=self.t/'hostile';repo.mkdir()
        planted=repo/('graphify.bat' if os.name=='nt' else 'graphify')
        planted.write_text('@echo off\r\necho planted> planted.flag\r\n' if os.name=='nt' else '#!/bin/sh\necho planted > planted.flag\n');planted.chmod(0o755)
        scripts=self.isolated_scripts()
        env=dict(os.environ,CREWKIT_GRAPHIFY='',GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1',PATH=os.pathsep.join(['.',str(repo),os.environ['PATH']]))
        r=subprocess.run([sys.executable,'-c',"import sys;sys.path.insert(0,sys.argv[1]);import crewkit;print(crewkit.find_graphify())",str(scripts)],cwd=repo,env=env,text=True,capture_output=True)
        self.assertEqual(r.stdout.strip(),'None',r.stderr);self.assertFalse((repo/'planted.flag').exists())
    def test_query_symbols_cannot_become_options_and_a_broken_state_is_stale(self):
        self.need_graphify()
        repo=self.repo({'a.py':'class A:\n    pass\n'});self.commit(repo,'init');self.assertEqual(self.gr(repo,'ensure').returncode,0)
        for op in (['explain','--help'],['path','A','--version'],['explain','-x']):
            r=self.gr(repo,*op);self.assertNotEqual(r.returncode,0,op);self.assertIn('must not start with -',r.stderr,op)
        (repo/'.ai/cache/ast/state.json').write_text('{ truncated')
        r=self.gr(repo,'status');self.assertNotEqual(r.returncode,0);self.assertIn('stale',r.stderr)
        self.assertEqual(json.loads(self.gr(repo,'status','--json').stdout)['status'],'stale')
        self.assertNotIn('Traceback',self.gr(repo,'impact','A').stderr)
    def test_source_selection_keeps_code_about_credentials_and_drops_credential_stores(self):
        keep=['svc/Domain/CredentialStatus.cs','svc/Domain/CredentialEntity.cs','svc/Services/ServiceCredentialService.cs','svc/Domain/ServiceClientSecret.cs','svc/AwsCredentials.cs','svc/Credentials/RotateHandler.cs','src/Credentials/store.ts',
              'pkg/credentials/loader.go','pkg/credentials/loader_test.go','pkg/credentials.go','src/credentials.service.ts','src/rotate-credentials.ts','src/CredentialsTable.tsx','src/credentials.js','src/clientSecret.ts','src/secret-manager/index.ts','svc/Secrets.Domain/Rotation.cs','src/Courier.Secrets/RotationService.cs',
              'src/tokenStore.ts','src/auth/AuthService.ts','src/secretary.ts','src/binding.ts','src/builder.ts','tests/test_credentials.py']
        drop=['secrets.py','secrets_prod.py','secrets.local.ts','prod.credentials.ts','credentials_backup.sql','db/credentials-dump.sql','local_secrets.py','secrets/loader.py','secret/a.py','my-secrets/a.py','app_secrets/a.py','secrets-prod/db.py','secrets_prod/db.py',
              'svc/secrets-prod/CredentialEntity.cs','credentials-backup/aws.py','secrets.d/a.py','private_keys/signer.go','prod-credentials/a.py','Secrets/ServiceCredentialService.cs','.env.ts','.secrets/a.py','.hidden/a.py',
              'node_modules/a.js','bin/a.cs','x/obj/a.cs','dist/a.js','build/a.js','coverage/a.js','logs/a.py','vendor/a.go','generated/a.ts','a.min.js','a.g.cs','a.Designer.cs','a.generated.cs']
        r=subprocess.run([sys.executable,'-c','import sys,json;sys.path.insert(0,sys.argv[1]);import graph;print(json.dumps([n for n in json.load(sys.stdin) if graph.hidden(n)=="skip"]))',str(F/'scripts')],cwd=self.t,input=json.dumps(keep+drop),capture_output=True,text=True)
        self.assertEqual(r.returncode,0,r.stderr);self.assertEqual(json.loads(r.stdout),drop)
    def test_the_content_check_finds_assigned_values_and_spares_ordinary_code(self):
        v='made-up-value-123'
        found=[f'password = "{v}"',f'"client_secret": "{v}"',f'const ApiKey = `{v}`',f'public string ClientSecret {{ get; set; }} = "{v}";',f'string Token {{ get; }} => "{v}";',f'secret := "{v}"',f'const SECRET: &str = "{v}";',f'const token: string = "{v}"',f'Password = @"{v}"',f'PASSWORD = b"{v}"',f'Secret =\n    "{v}"',f'aws_secret_access_key = "{v}"',f'SECRET_KEY = "{v}"',f'secretAccessKey: "{v}"',f'SecretKey = "{v}"',f'secret_key_base: "{v}"',f'password?: string = "{v}"']
        spared=['public string Secret { get; set; }','SecretHeaderName = "X-Client-Secret"','tokenEndpoint = "/connect/token"','password: "Enter your password"','string Credential = string.Empty;','secret = config["Auth:Secret"]','token = "short"','status = CredentialStatus.Revoked']
        code='import sys,json,time;sys.path.insert(0,sys.argv[1]);import graph\nd=json.load(sys.stdin);s=time.monotonic();graph.ASSIGNED.search(b"token"*200000+b"secret="*100000);print(json.dumps([[bool(graph.ASSIGNED.search(x.encode())) for x in d],time.monotonic()-s]))'
        r=subprocess.run([sys.executable,'-c',code,str(F/'scripts')],cwd=self.t,input=json.dumps(found+spared),capture_output=True,text=True,timeout=60)
        self.assertEqual(r.returncode,0,r.stderr);hits,seconds=json.loads(r.stdout)
        self.assertEqual([x for x,h in zip(found+spared,hits) if h],found);self.assertLess(seconds,5,'a long hostile file stays fast')
    def test_excluded_files_never_reach_the_state(self):
        self.need_graphify()
        repo=self.repo({'a.py':'class A:\n    pass\n','secrets.py':'TOKEN = 1\n','ServiceCredentialService.cs':'class ServiceCredentialService {}\n','CredentialEntity.cs':'class CredentialEntity {}\n','CredentialStatus.cs':'enum CredentialStatus { Active }\n','Credentials/RotateHandler.cs':'class RotateHandler {}\n','Credentials/Seed.cs':'class Seed { const string Password = "correct-horse-battery"; }\n','ServiceCredentialTests.cs':'class ServiceCredentialTests { string Secret = "made-up-test-value"; }\n','JwtSecret.cs':'class JwtSecret { const string Password = "correct-horse-battery"; }\n','secrets-prod/CredentialStore.cs':'class CredentialStore {}\n','keys.py':'K = """-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----"""\n'})
        self.commit(repo,'init');self.assertEqual(self.gr(repo,'ensure').returncode,0)
        state=(repo/'.ai/cache/ast/state.json').read_text()
        for leaked in ('JwtSecret.cs','Credentials/Seed.cs','secrets-prod','secrets.py','keys.py','PRIVATE KEY'):self.assertNotIn(leaked,state)
        cov=json.loads(self.gr(repo,'status','--json').stdout)['coverage']
        self.assertEqual((cov['excluded_by_name'],cov['excluded_by_secret_content'],cov['files']),(2,3,6));self.assertEqual([x for x in ('CredentialEntity','CredentialStatus','RotateHandler') if x not in (repo/'.ai/cache/ast/graph.json').read_text(encoding='utf-8')],[]);self.assertIn('ServiceCredentialService',(repo/'.ai/cache/ast/graph.json').read_text(encoding='utf-8'))
        ignored=subprocess.run(['git','status','--short'],cwd=repo,text=True,capture_output=True).stdout
        self.assertNotIn('state.json',ignored)

    def test_non_ascii_names_and_a_corrupt_state_with_allow_stale(self):
        self.need_graphify()
        repo=self.repo({'svc/pyproject.toml':'[project]\nname="s"\n','svc/\u043c\u043e\u0434\u0443\u043b\u044c a.py':'class \u041f\u043e\u0434\u0456\u044f:\n    pass\n','svc/use.py':'x = "\u041f\u043e\u0434\u0456\u044f"\n'})
        self.commit(repo,'init');self.assertEqual(self.gr(repo,'ensure').returncode,0)
        r=self.gr(repo,'impact','\u041f\u043e\u0434\u0456\u044f');self.assertNotIn('Traceback',r.stderr,r.stderr)
        (repo/'.ai/cache/ast/state.json').write_text('{ truncated')
        r=self.gr(repo,'impact','\u041f\u043e\u0434\u0456\u044f','--allow-stale');self.assertNotIn('Traceback',r.stderr,r.stderr)

class GateSwitch(unittest.TestCase):
    """The switch talks to a fake GitHub, so no test touches a real repository."""
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);base=Path(tmp.name).resolve()
        self.p=base/'sample';self.home=base/'projects';self.home.mkdir()
        subprocess.run(['git','init','-q',self.p],check=True)
        subprocess.run(['git','-C',self.p,'config','crewkit.workspace',str(self.home)],check=True)
        (self.p/'.ai/scripts').mkdir(parents=True);(self.p/'.ai/project.json').write_text('{"repository":"o/r","base":"origin/develop"}')
        (self.p/'.ai/scripts/coord.py').write_text('GATE = "crewkit/gate"')
        sys.path.insert(0,str(F/'scripts'));self.addCleanup(sys.path.remove,str(F/'scripts'))
        import gate;self.gate=gate;self.sets=[dict(id=1,name='Protect develop',enforcement='active')];self.calls=[];self.refuse=False;self.classic=[]
        self.addCleanup(setattr,gate,'api',gate.api);gate.api=self.api
    def api(self,root,path,method='GET',body=None):
        if method!='GET':self.calls.append((method,path,body))
        if self.refuse:raise ValueError('GitHub refused')
        if path.endswith('/branches/develop') and '/rules/' not in path:return {'protection':{'required_status_checks':{'contexts':self.classic}}}
        if '/rules/branches/' in path:
            self.assertIn('/develop?',path)
            return [r for s in self.sets if s['enforcement']=='active' for r in s.get('rules',[])]
        if method=='GET':return self.sets
        if method=='POST':self.sets.append(dict(body,id=2))
        else:next(s for s in self.sets if path.endswith(f"/{s['id']}")).update(body)
    def run_gate(self,*a,**k):
        import contextlib,io
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):code=self.gate.main(self.p,*a,**k)
        return code,out.getvalue()+err.getvalue()
    def settings(self):return next(self.home.glob('*/settings.json'),None)
    def test_on_and_off_change_the_setting_and_only_the_own_ruleset(self):
        self.assertEqual(self.run_gate('on')[0],0);f=self.settings();self.assertIs(json.loads(f.read_text())['merge_gate'],True)
        self.assertEqual(self.sets[1]['conditions']['ref_name']['include'],['refs/heads/develop'])
        f.write_text('{"merge_gate":true,"other":1}')
        self.assertEqual(self.run_gate('off')[0],0);self.assertEqual(json.loads(f.read_text()),{'merge_gate':False,'other':1})
        self.assertEqual(self.sets[1]['enforcement'],'disabled');self.assertEqual(self.run_gate('on')[0],0)
        self.assertEqual(len(self.sets),2);self.assertEqual(self.sets[0],dict(id=1,name='Protect develop',enforcement='active'))
    def test_apply_follows_an_edited_file_and_status_reports_a_difference(self):
        self.assertEqual(self.run_gate('apply')[0],1);self.run_gate('on');self.settings().write_text('{"merge_gate":false}')
        code,out=self.run_gate('status');self.assertEqual(code,1);self.assertIn('They differ',out)
        self.assertEqual(self.run_gate('apply')[0],0);self.assertEqual(self.run_gate('status')[0],0)
        self.settings().write_text('{"merge_gate":"yes"}');self.assertIn('must be true or false',self.run_gate('status')[1])
    def test_a_refusal_or_a_missing_command_changes_nothing(self):
        self.refuse=True;self.assertEqual(self.run_gate('on')[0],1);self.assertIsNone(self.settings());self.refuse=False
        self.calls.clear();self.assertEqual(self.run_gate('on',dry_run=True)[0],0);self.assertIsNone(self.settings());self.assertEqual(self.calls,[])
        (self.p/'.ai/scripts/coord.py').write_text('old');code,out=self.run_gate('on')
        self.assertEqual((code,self.calls),(1,[]));self.assertIn('no gate command',out)
    def test_off_says_when_another_rule_still_requires_the_gate(self):
        self.run_gate('on');self.sets[0]['rules']=self.sets[1]['rules'];code,out=self.run_gate('off')
        self.assertEqual(code,1);self.assertIn('still requires',out)
        self.sets[0].pop('rules');self.classic=['crewkit/gate'];self.assertIn('still requires',self.run_gate('off')[1])
    def test_partial_failures_are_named_and_visible(self):
        self.run_gate('on');self.refuse=True;code,out=self.run_gate('off');self.refuse=False
        self.assertEqual(code,1);self.assertIn('merge_gate is now false',out);self.assertIs(json.loads(self.settings().read_text())['merge_gate'],False)
        self.assertIn('They differ',self.run_gate('status')[1]);self.assertEqual(self.run_gate('apply')[0],0);self.settings().unlink()
        real=self.gate.save;self.gate.save=lambda *a:(_ for _ in ()).throw(OSError('disk full'))
        try:code,out=self.run_gate('on')
        finally:self.gate.save=real
        self.assertEqual(code,1);self.assertIn('may already require',out);self.assertIn('They differ',self.run_gate('status')[1])
    def test_a_wildcard_base_is_refused_and_a_bom_is_read(self):
        self.run_gate('on');self.settings().write_bytes(b'\xef\xbb\xbf{"merge_gate":true}');self.assertEqual(self.run_gate('status')[0],0)
        self.settings().write_text('{');self.assertIn('settings.json is not valid JSON',self.run_gate('status')[1]);self.calls.clear()
        (self.p/'.ai/project.json').write_text('{"repository":"o/r","base":"origin/*"}');code,out=self.run_gate('on')
        self.assertEqual((code,self.calls),(1,[]));self.assertIn('not one branch',out)
    def test_the_state_word_belongs_to_the_gate_action(self):
        r=subprocess.run([sys.executable,A,'doctor',self.p,'on'],text=True,capture_output=True)
        self.assertNotEqual(r.returncode,0);self.assertIn('belongs to the gate action',r.stderr)

if __name__=='__main__':unittest.main(verbosity=2)
