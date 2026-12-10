"""Graph shape from staging over every banking.* domain, per vault. Counts only. argv: vault names."""
import collections, json, re, sys
from pathlib import Path

ROOT = Path('/Users/surjitdas/artmind_vaults')


def norm(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip().casefold()


for v in sys.argv[1:]:
    kg = ROOT / v / '.artmind/data/kg'
    obs, rels, src, docs = [], [], 0, 0
    for d in sorted(kg.glob('banking*/*')):
        if not (d / 'observations.json').exists():
            continue
        docs += 1
        obs += json.loads((d / 'observations.json').read_text())
        if (d / 'relationships.json').exists():
            rels += json.loads((d / 'relationships.json').read_text())
        if (d / 'chunks.json').exists():
            src += sum(len(c.get('text') or '') for c in json.loads((d / 'chunks.json').read_text()))
    keys = collections.Counter((o.get('entity_class'), o.get('key') or norm(o.get('canonical_name') or o.get('name'))) for o in obs)
    classes = {c for c, _ in keys}
    gen = sum(len(str(o.get('description') or '')) + sum(len(str(x)) for x in (o.get('context') or [])) for o in obs)
    gen += sum(len(str(r.get('description') or '')) + sum(len(str(x)) for x in (r.get('context') or [])) for r in rels)
    rtypes = collections.Counter(r.get('rel_type') for r in rels if r.get('rel_type') != 'EXTRACTED_FROM')
    print(f"== {v}: folders {docs} | source {src} chars")
    print(f"  observations {len(obs)} | entity keys {len(keys)} | classes used {len(classes)} | keys seen once {sum(1 for n in keys.values() if n == 1) / max(1, len(keys)):.0%}")
    print(f"  relations {sum(rtypes.values())} | relation types {len(rtypes)}")
    print(f"  generated text / source {gen / max(1, src):.1f}x")
