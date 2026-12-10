"""Why recurring reviewed entries were missed: never proposed, or proposed but dropped by the df>=2 filter. Counts only."""
import collections, json, re
from pathlib import Path
from artmind.ingest import _parse_md_frontmatter

S = Path('/private/tmp/claude-501/s/449199334035/scratchpad')
V = Path('/Users/surjitdas/artmind_vaults/kgx_brain_a')


def norm(s):
    s = re.sub(r"[’']s\b", '', str(s or ''))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', s)).strip().casefold()


def forms(names):
    return {f for f in map(norm, names) if len(f) >= 3}


texts = []
for rel in (S / 'pilot/notes.txt').read_text().splitlines():
    if rel:
        texts.append(' ' + norm(_parse_md_frontmatter((V / rel).read_text(encoding='utf-8'))[1]) + ' ')
raw = [t for f in sorted((S / 'pilot/vocab_c_raw').glob('*.json')) for t in json.loads(f.read_text()).get('things') or []]
raw_forms = set().union(*(forms([t.get('name'), *(t.get('forms') or [])]) for t in raw))
kept = set().union(*(forms([e['name'], *e['aliases']]) for e in json.loads((S / 'pilot/vocab_c.json').read_text())['entries']))
why = collections.Counter()
by_cls = collections.Counter()
for e in json.loads((S / 'pilot/vocab_b.json').read_text())['entries']:
    present = {f for f in forms([e['name'], *e.get('aliases', [])]) if any(f' {f} ' in t for t in texts)}
    if not present or sum(1 for t in texts if any(f' {f} ' in t for f in present)) < 2 or present & kept:
        continue
    k = 'proposed, then dropped' if present & raw_forms else 'never proposed'
    why[k] += 1
    by_cls[(k, e['cls'], e['src'])] += 1
print(dict(why))
for (k, c, src), n in sorted(by_cls.items(), key=lambda x: -x[1]):
    print(f'  {k:24} {c:13} {src:8} {n}')

tot, hit = collections.Counter(), collections.Counter()
for e in json.loads((S / 'pilot/vocab_b.json').read_text())['entries']:
    present = {f for f in forms([e['name'], *e.get('aliases', [])]) if any(f' {f} ' in t for t in texts)}
    if present and sum(1 for t in texts if any(f' {f} ' in t for f in present)) >= 2:
        k = (e['src'], 'PERSON' if e['cls'] == 'PERSON' else 'other classes')
        tot[k] += 1
        hit[k] += bool(present & kept)
for k in sorted(tot):
    print('recall', k, f'{hit[k]}/{tot[k]}')
