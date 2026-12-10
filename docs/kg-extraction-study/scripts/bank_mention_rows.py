"""Assemble the mart in memory (no write, no LLM) and summarise fact_mention: rows per class, per type
family, rows with no type, distinct entity keys, and 4 sample rows. Run inside a vault; argv[1] = mart
domain. Banking is public: samples print only for banking."""
import collections, json, sys
from artmind.cli import _parse_domains
from artmind.mart import build
from artmind.mart.declaration import load_declaration

dom = sys.argv[1]
decl = load_declaration(dom)
out = build.assemble_all(decl, _parse_domains((dom,)))
fm = out['fact_mention']
print(json.dumps({
    'rows': len(fm),
    'by_class': dict(collections.Counter(r['class'] for r in fm)),
    'by_family': dict(collections.Counter(r['type_family'] for r in fm)),
    'no_type': sum(1 for r in fm if not r['type']),
    'distinct_types': len({r['type'] for r in fm if r['type']}),
    'distinct_entity_keys': len({r['entity_key'] for r in fm}),
    'with_sentence': sum(1 for r in fm if r['sentence']),
}))
if dom == 'banking':
    for r in [r for r in fm if r['type_family']][:4]:
        print('  eg', {k: r[k] for k in ('class', 'entity_key', 'type', 'type_family', 'date')}, '|', (r['sentence'] or '')[:140])
