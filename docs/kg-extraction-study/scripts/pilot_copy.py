"""Copy the pilot notes and brain01's domain config into a pilot vault. Never writes to brain01."""
import shutil, sys
from pathlib import Path

src = Path('/Users/surjitdas/artmind_vaults/brain01')
dst = Path(sys.argv[1])
assert dst.name.startswith('kgx_') and dst.is_dir()
notes = Path('/private/tmp/claude-501/s/449199334035/scratchpad/pilot/notes.txt').read_text().split()
notes = [n for n in Path('/private/tmp/claude-501/s/449199334035/scratchpad/pilot/notes.txt').read_text().splitlines() if n]
for rel in notes:
    (dst / rel).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src / rel, dst / rel)
for name in ('schemas', 'plan', 'metadata'):
    if (src / '.artmind/domains' / name).is_dir():
        shutil.copytree(src / '.artmind/domains' / name, dst / '.artmind/domains' / name, dirs_exist_ok=True)
shutil.copy2(src / '.artmind/domains/meta.yaml', dst / '.artmind/domains/meta.yaml')
vy = dst / '.artmind/vault.yaml'
text = vy.read_text()
assert text.count('  mappings: []\n') == 1
vy.write_text(text.replace('  mappings: []\n', '  mappings:\n    - path: 02. Journal/**\n      domain: personal_journal\n'))
print(dst.name, 'notes', len(notes))
