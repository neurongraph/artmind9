"""Compare step-0 arms. Counts and overlaps only (no entity names printed)."""
import json, sys, statistics as st, collections, re


def norm(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip().casefold()


def nodes(r):
    return {(norm(e.get('name')), norm(e.get('entity_class'))) for e in r['entities']}


def edges(r):
    names = {e['id']: norm(e.get('name')) for e in r['entities']}
    return {(names.get(x['source_id']), norm(x['rel_type']), names.get(x['target_id'])) for x in r['relationships']}


def jac(a, b):
    return len(a & b) / len(a | b) if a | b else 1.0


d = json.load(open(sys.argv[1]))
rows = []
fails = collections.Counter()
for cid, c in d['chunks'].items():
    arms = {a: c[a] for a in ('A1', 'A2', 'B')}
    for a, r in arms.items():
        for f in r['failed_steps']:
            fails[(a, f)] += 1
    rows.append({
        'chars': c['text_chars'],
        'n': {a: len(r['entities']) for a, r in arms.items()},
        'e': {a: len(r['relationships']) for a, r in arms.items()},
        'out': {a: r['out_chars'] for a, r in arms.items()},
        'sec': {a: r['seconds'] for a, r in arms.items()},
        'jn_AA': jac(nodes(arms['A1']), nodes(arms['A2'])),
        'jn_AB': (jac(nodes(arms['A1']), nodes(arms['B'])) + jac(nodes(arms['A2']), nodes(arms['B']))) / 2,
        'je_AA': jac(edges(arms['A1']), edges(arms['A2'])),
        'je_AB': (jac(edges(arms['A1']), edges(arms['B'])) + jac(edges(arms['A2']), edges(arms['B']))) / 2,
        'cls': {a: collections.Counter(norm(e.get('entity_class')) for e in r['entities']) for a, r in arms.items()},
    })
print('model', d['model'], '| chunks', len(rows), '| median chunk chars', st.median(r['chars'] for r in rows))
for a in ('A1', 'A2', 'B'):
    print(f"{a}: entities {sum(r['n'][a] for r in rows):4d}  relationships {sum(r['e'][a] for r in rows):4d}  "
          f"output chars {sum(r['out'][a] for r in rows):7d}  seconds total {sum(r['sec'][a] for r in rows):6.0f}  "
          f"median s/chunk {st.median(r['sec'][a] for r in rows):5.1f}")
m = lambda k: st.mean(r[k] for r in rows)
print(f"entity (name,class) overlap  A1~A2 {m('jn_AA'):.2f}   A~B {m('jn_AB'):.2f}")
print(f"edge (src,rel,tgt) overlap   A1~A2 {m('je_AA'):.2f}   A~B {m('je_AB'):.2f}")
tot = {a: sum((r['cls'][a] for r in rows), collections.Counter()) for a in ('A1', 'A2', 'B')}
classes = sorted(set().union(*tot.values()), key=lambda c: -tot['A1'][c])
print('class counts A1/A2/B:', ', '.join(f"{c} {tot['A1'][c]}/{tot['A2'][c]}/{tot['B'][c]}" for c in classes))
print('failed steps:', dict(fails) or 'none')
