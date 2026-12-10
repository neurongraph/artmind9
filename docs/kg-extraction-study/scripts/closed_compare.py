"""Closed vs open: run-to-run agreement. Counts only, no names printed.
argv: open_results.json closed_<arm>.json [closed_<arm2>.json] ; schema dir via argv[-1]? no: uses the
closed file's corpus to pick schemas from the step-0 scratch home."""
import json, re, sys, statistics as st, collections, glob, yaml
from artmind.schema_validate import class_identity


def norm(s):
    s = re.sub(r"[’']s\b", '', str(s or ''))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', s)).strip().casefold()


def jac(a, b):
    return len(a & b) / len(a | b) if a | b else None


def mean(xs):
    xs = [x for x in xs if x is not None]
    return f'{st.mean(xs):.2f}' if xs else ' n/a'


open_d = json.load(open(sys.argv[1]))
closed = [json.load(open(p)) for p in sys.argv[2:]]
corpus = closed[0]['corpus']
home = '/private/tmp/claude-501/s/449199334035/scratchpad/step0/' + ('brain01' if corpus == 'brain01' else 'banking_corpus')
ident = {}
for f in glob.glob(home + '/home/domains/schemas/*_schema.yaml'):
    sc = yaml.safe_load(open(f))
    for c in (sc.get('entity_types') or {}):
        ident.setdefault(c.casefold(), class_identity(sc, c))

# open floor, split by identity
rows = collections.defaultdict(list)
for cid, c in open_d['chunks'].items():
    if cid not in closed[0]['chunks']:
        continue
    def ents(r, occ):
        return {(norm(e.get('name')), norm(e.get('entity_class'))) for e in r['entities']
                if (ident.get(norm(e.get('entity_class')), 'name') == 'occasion') == occ}
    def edges(r):
        nm = {e['id']: norm(e.get('name')) for e in r['entities']}
        return {(nm.get(x['source_id']), norm(x['rel_type']), nm.get(x['target_id'])) for x in r['relationships']}
    a1, a2 = c['A1'], c['A2']
    rows['named'].append(jac(ents(a1, False), ents(a2, False)))
    rows['occ'].append(jac(ents(a1, True), ents(a2, True)))
    rows['edge'].append(jac(edges(a1), edges(a2)))
    rows['n'].append((len(ents(a1, False)) + len(ents(a2, False))) / 2)
    rows['e'].append((len(edges(a1)) + len(edges(a2))) / 2)
    rows['sec'].append((a1['seconds'] + a2['seconds']) / 2)
print(f"corpus {corpus} | chunks {len(rows['named'])} | open model {open_d['model']}")
print(f"OPEN   named-entity agreement {mean(rows['named'])}  occasion-entity {mean(rows['occ'])}  edges {mean(rows['edge'])}"
      f"  | per run: named {sum(rows['n']):.0f}, edges {sum(rows['e']):.0f}, median s/chunk {st.median(rows['sec']):.1f} (3 calls in a row)")

for d in closed:
    R = collections.defaultdict(list)
    stats, src, cut, errs = collections.Counter(), collections.Counter(), 0, 0
    for cid, c in d['chunks'].items():
        r1, r2 = c['C1'], c['C2']
        E = lambda r, k=None: {tuple(x) for x in r['entities'] if k is None or x[0] == k}
        R['ent'].append(jac(E(r1), E(r2)))
        R['link'].append(jac(E(r1, 'L'), E(r2, 'L')))
        R['new'].append(jac(E(r1, 'N'), E(r2, 'N')))
        F = lambda r: {json.dumps(x) for x in r['facts']}
        R['fact'].append(jac(F(r1), F(r2)))
        O = lambda r: {tuple(x[:2]) for x in r['occasions']}
        R['occ'].append(jac(O(r1), O(r2)))
        T = lambda r: {tuple(x) for x in r.get('labels') or []}
        R['lab'].append(jac(T(r1), T(r2)))
        R['nl'] += [len(T(r1)), len(T(r2))]
        for r in (r1, r2):
            stats.update(r['stats']); src.update(r['link_src'])
            cut += r['cand_cut']; errs += bool(r['error'])
            R['n'].append(len(r['entities'])); R['L'].append(len(E(r, 'L'))); R['f'].append(len(r['facts']))
            R['o'].append(len(r['occasions'])); R['sec'].append(r['seconds']); R['cand'].append(r['candidates'])
            R['pc'].append(r['prompt_chars']); R['oc'].append(r['out_chars']); R['raw'].append(r['mentions_raw'])
    half = lambda k: sum(R[k]) / 2
    print(f"CLOSED[{d['arm']}] entity agreement {mean(R['ent'])} (linked {mean(R['link'])}, NEW {mean(R['new'])})"
          f"  facts {mean(R['fact'])}  occasions(class,type) {mean(R['occ'])}  labels {mean(R['lab'])} ({sum(R['nl']) / 2:.0f}/run)")
    print(f"   per run: entities {half('n'):.0f} (linked {half('L'):.0f}), facts {half('f'):.0f}, occasions {half('o'):.0f};"
          f" median s/chunk {st.median(R['sec']):.1f} (1 call); median candidates {st.median(R['cand'])}; cap hit {cut}; errors {errs}")
    print(f"   prompt chars median {st.median(R['pc']):.0f}, output chars per run {half('oc'):.0f}; raw mentions per run {half('raw'):.0f}")
    print(f"   validation drops (both runs): {dict((k, v) for k, v in stats.items() if v)}; mention sources: {dict(src)}")
if len(closed) == 2:
    x = []
    for cid in closed[0]['chunks']:
        for r in ('C1', 'C2'):
            a = {tuple(e) for e in closed[0]['chunks'][cid][r]['entities']}
            b = {tuple(e) for e in closed[1]['chunks'][cid][r]['entities']}
            x.append(jac(a, b))
    print(f"ARM {closed[0]['arm']} vs {closed[1]['arm']} entity agreement (same run index) {mean(x)}")
