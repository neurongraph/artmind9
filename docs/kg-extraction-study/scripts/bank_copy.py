"""Copy the banking corpus (documents, tables, domain config, questions) into a banking pilot vault.
Reads banking_corpus, never writes to it. `--chunksOnly` sets graph_extraction: false in every
banking.* schema of the pilot vault (arm C)."""
import shutil, sys
from pathlib import Path
import yaml

src = Path('/Users/surjitdas/artmind_vaults/banking_corpus')
dst = Path(sys.argv[1])
chunks_only = '--chunksOnly' in sys.argv
assert dst.name.startswith('kgx_bank_') and dst.is_dir()

manifest = yaml.safe_load((src / '.artmind/vault.yaml').read_text())
mappings = manifest['ingest']['mappings']
n = 0
for m in mappings:
    top = m['path'].split('/')[0]
    for f in sorted((src / top).rglob('*')):
        if f.is_file() and not f.name.startswith('.'):
            rel = f.relative_to(src)
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, dst / rel)
            n += 1
dom = src / '.artmind/domains'
for name in ('schemas', 'metadata', 'mart', 'topic_plans', 'plan', 'views', 'table_mappings'):
    if (dom / name).is_dir():
        shutil.copytree(dom / name, dst / '.artmind/domains' / name, dirs_exist_ok=True)
shutil.copy2(dom / 'meta.yaml', dst / '.artmind/domains/meta.yaml')
(dst / 'benchmarking').mkdir(exist_ok=True)
shutil.copy2(src / 'benchmarking/questions.md', dst / 'benchmarking/pilot_questions.md')

vy = dst / '.artmind/vault.yaml'
text = vy.read_text()
assert text.count('  mappings: []\n') == 1
block = yaml.safe_dump({'mappings': mappings}, sort_keys=False, allow_unicode=True)
vy.write_text(text.replace('  mappings: []\n', ''.join('  ' + l + '\n' for l in block.splitlines())))

if chunks_only:
    for f in sorted((dst / '.artmind/domains/schemas').glob('banking.*_schema.yaml')):
        t = f.read_text()
        assert 'graph_extraction' not in t, f
        f.write_text('graph_extraction: false\n' + t)
print(dst.name, 'files', n, 'chunks_only', chunks_only)
