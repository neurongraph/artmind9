"""Happening classes and their types per arm, over pilot notes staged in all three (counts and schema type words only)."""
import json, collections, sys
from pathlib import Path

pilot = {Path(l).stem for l in Path('/private/tmp/claude-501/s/449199334035/scratchpad/pilot/notes.txt').read_text().splitlines() if l}
OCC = ['EVENT', 'ACTIVITY', 'PLAN', 'STATE_CHANGE']
SHOW_TYPES = sys.argv[1:] == ['types']


def load(v):
    base = Path(f'/Users/surjitdas/artmind_vaults/{v}/.artmind/data/kg/personal_journal')
    out = {}
    for p in base.iterdir():
        s = p.name.split('~')[0]
        if s in pilot and (p / 'observations.json').exists():
            out[s] = json.loads((p / 'observations.json').read_text())
    return out


data = {v: load(v) for v in ('brain01', 'kgx_brain_a', 'kgx_brain_b', 'kgx_brain_c')}
common = set.intersection(*(set(d) for d in data.values()))
print('notes in all three:', len(common))
for v, d in data.items():
    cls, notes_with = collections.Counter(), collections.Counter()
    typ = collections.defaultdict(collections.Counter)
    for s in common:
        seen = set()
        for o in d[s]:
            c = o.get('entity_class')
            if c in OCC:
                cls[c] += 1
                seen.add(c)
                t = o.get('type') or (o.get('properties') or {}).get('type') or '-'
                typ[c][str(t).lower()] += 1
        for c in seen:
            notes_with[c] += 1
    print(f'\n== {v}: occasions {dict(cls)} | notes having each {dict(notes_with)}')
    for c in OCC:
        if typ[c]:
            print(f'  {c}: {len(typ[c])} distinct types' + (f'; top {typ[c].most_common(10)}' if SHOW_TYPES else ''))
