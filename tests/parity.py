import json,sys,tomllib,yaml
from pathlib import Path
p=Path(sys.argv[1])
a=p/'.agents/skills'
b=p/'.claude/skills'
def files(d):return {f.relative_to(d):f.read_bytes() for f in d.rglob('*') if f.is_file()}
assert files(a)==files(b)
skills=set()
for path in a.glob('*/SKILL.md'):
    front=yaml.safe_load(path.read_text(encoding='utf8').split('---',2)[1])
    assert front['name']==path.parent.name and front['description']
    skills.add(front['name'])
assert len([s for s in skills if s.startswith('crewkit-')])==8
roles=set()
for role in (p/'.codex/agents').glob('*.toml'):
    config=tomllib.loads(role.read_text(encoding='utf8'))
    _,y,body=(p/'.claude/agents'/f'{role.stem}.md').read_text(encoding='utf8').split('---',2)
    header=yaml.safe_load(y)
    assert header['name']==config['name'] and header['description']==config['description']
    assert body.strip()==config['developer_instructions'].strip()
    roles.add(role.stem)
assert len(roles)==6
assert (p/'CLAUDE.md').read_text().strip()=='@AGENTS.md'
assert 'CLAUDE.md' not in (p/'AGENTS.md').read_text()
print('parity',len(roles),'roles',len(skills),'skills')

