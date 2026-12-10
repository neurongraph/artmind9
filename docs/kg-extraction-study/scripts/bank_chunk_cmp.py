"""Chunk counts and sizes per document: banking_corpus staging vs a pilot vault's staging. Counts only."""
import json, statistics, sys
from pathlib import Path

def load(vault):
    out = {}
    for f in Path(vault, '.artmind/data/kg').glob('*/*/chunks.json'):
        d = json.loads((f.parent / 'document.json').read_text())
        src = d.get('source_path')
        if not src or not src.endswith('.md'):
            continue
        out[src] = [len(c.get('text') or '') for c in json.loads(f.read_text())]
    return out

old, new = load(sys.argv[1]), load(sys.argv[2])
both = sorted(old.keys() & new.keys())
print(f'documents: old {len(old)}, new {len(new)}, both {len(both)}')
for name, s in (('old', old), ('new', new)):
    sizes = [x for k in both for x in s[k]]
    print(f'{name}: chunks {len(sizes)}, per doc mean {len(sizes)/len(both):.1f}, chars median {statistics.median(sizes):.0f}, '
          f'mean {statistics.mean(sizes):.0f}, p90 {sorted(sizes)[int(.9*len(sizes))]}, max {max(sizes)}')
diff = [(len(new[k]) - len(old[k]), k) for k in both]
print('docs with fewer chunks now', sum(d < 0 for d, _ in diff), '| same', sum(d == 0 for d, _ in diff),
      '| more', sum(d > 0 for d, _ in diff))
for d, k in sorted(diff)[:5] + sorted(diff)[-3:]:
    print(f'  {k}: {len(old[k])} -> {len(new[k])}')
