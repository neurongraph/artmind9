"""Graph shape from staging, per vault, over the pilot notes staged in every vault given.
Counts only. argv: vault names (brain01 = the source vault's open extraction)."""
import collections, json, re, sys
from pathlib import Path

ROOT = Path('/Users/surjitdas/artmind_vaults')
pilot = {Path(l).stem for l in Path('/private/tmp/claude-501/s/449199334035/scratchpad/pilot/notes.txt').read_text().splitlines() if l}


def norm(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip().casefold()


def folders(v):
    base = ROOT / v / '.artmind/data/kg/personal_journal'
    return {p.name.split('~')[0]: p for p in base.iterdir()
            if p.is_dir() and p.name.split('~')[0] in pilot and (p / 'observations.json').exists()}


fs = {v: folders(v) for v in sys.argv[1:]}
common = set.intersection(*(set(f) for f in fs.values()))
print('notes staged in all:', len(common))
for v, f in fs.items():
    obs, rels, src_chars = [], [], 0
    for stem in common:
        d = f[stem]
        obs += json.loads((d / 'observations.json').read_text())
        rels += json.loads((d / 'relationships.json').read_text())
        for c in json.loads((d / 'chunks.json').read_text()):
            src_chars += len(c.get('text') or '')
    keys = collections.Counter((o.get('entity_class'), o.get('key') or norm(o.get('canonical_name') or o.get('name'))) for o in obs)
    per_class = collections.Counter(c for c, _k in keys)
    gen = sum(len(str(o.get('description') or '')) + sum(len(str(x)) for x in (o.get('context') or [])) for o in obs)
    gen += sum(len(str(r.get('description') or '')) + sum(len(str(x)) for x in (r.get('context') or [])) for r in rels)
    rtypes = collections.Counter(r.get('rel_type') for r in rels if r.get('rel_type') != 'EXTRACTED_FROM')
    persons = [k for (c, k) in keys if c == 'PERSON']
    first = collections.Counter(str(k).split()[0] for k in persons if str(k).split())
    shared_first = sum(n for n in first.values() if n > 1)
    print(f"\n== {v}")
    print(f"  observations {len(obs)} | entity keys {len(keys)} | keys seen once {sum(1 for n in keys.values() if n == 1) / max(1, len(keys)):.0%}")
    print(f"  relations {sum(rtypes.values())} | relation types {len(rtypes)} | top {rtypes.most_common(5)}")
    print(f"  generated text / source text {gen / max(1, src_chars):.1f}x (source {src_chars} chars)")
    print(f"  person keys {len(persons)} | person keys sharing a first word {shared_first}")
    print(f"  keys per class {dict(per_class.most_common())}")
