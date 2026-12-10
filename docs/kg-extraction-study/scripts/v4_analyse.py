"""V4 analysis. argv: results.json [banking A-compare: 1]. Prints counts only (no unit text)."""
import collections, json, re, statistics, sys
from pathlib import Path

d = json.load(open(sys.argv[1]))
jobs = d['jobs']
RULE = {'POLICY_PROVISION', 'PROCESS_STEP', 'CONTROL_MEASURE', 'BUSINESS_RULE', 'METRIC_TARGET', 'RISK_METRIC',
        'COMPLIANCE_OBLIGATION', 'DECISION_POINT', 'ESCALATION_LEVEL', 'ELIGIBILITY_RULE'}


def norm(s):
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s%£$.]', ' ', str(s or '').casefold())).strip(' .')


def q(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else 0


def kappa(pairs):
    n = len(pairs)
    if not n:
        return float('nan')
    po = sum(a == b for a, b in pairs) / n
    ca, cb = collections.Counter(a for a, _ in pairs), collections.Counter(b for _, b in pairs)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / n / n
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def cls(a):
    c = (a or {}).get('class') or 'none'
    return 'none' if str(c).lower() == 'none' else str(c)


nu = [len(j['units']) for j in jobs]
print(f"model {d['model']}  chunks {len(jobs)}  units {sum(nu)}  per chunk median {statistics.median(nu)} p90 {q(nu, .9)} max {max(nu)} min {min(nu)}")
print('shapes', dict(collections.Counter(u['shape'] for j in jobs for u in j['units']).most_common()))
runs = [r for j in jobs for r in j['runs']]
secs = [r['secs'] for r in runs]
inc, outc = [r['in_chars'] for r in runs], [r['out_chars'] for r in runs]
print(f"calls {len(runs)}  errors {sum(1 for r in runs if r['err'])}  truncated {sum(r['truncated'] for r in runs)}")
print(f"secs/call median {statistics.median(secs)} p90 {q(secs, .9)} max {max(secs)}")
print(f"prompt chars median {statistics.median(inc)} max {max(inc)}; answer chars median {statistics.median(outc)} max {max(outc)}")
tin, tout = sum(inc) / 4 / len(runs), sum(outc) / 4 / len(runs)
print(f"est tokens/call in {tin:.0f} out {tout:.0f}; est $/call at $1/$5 per Mtok {(tin * 1 + tout * 5) / 1e6:.4f}")
cov = [(len(j['units']), len(r['answers'])) for j in jobs for r in j['runs']]
miss = [(u, a) for u, a in cov if a < u]
print(f"coverage: calls answering every unit {len(cov) - len(miss)}/{len(cov)}; short answers {[(u, a) for u, a in miss]}")

pairs, tpairs, by_shape, kinds = [], [], collections.defaultdict(lambda: [0, 0]), collections.Counter()
bin_ag = collections.defaultdict(lambda: [0, 0])
classified = [0, 0]
key_both = key_one = val_same = 0
jacc = []
cls_counts = collections.Counter()
for j in jobs:
    if len(j['runs']) < 2:
        continue
    a, b = ({int(k): v for k, v in j['runs'][i]['answers'].items()} for i in (0, 1))
    n = len(j['units'])
    bn = '<50' if n < 50 else '50-99' if n < 100 else '100-199' if n < 200 else '200+'
    for i, u in enumerate(j['units'], 1):
        if i not in a or i not in b:
            continue
        ca, cb = cls(a[i]), cls(b[i])
        pairs.append((ca, cb))
        classified[0] += 1
        classified[1] += (ca != 'none') + (cb != 'none')
        cls_counts[ca] += 1
        s = by_shape[u['shape']]
        s[0] += 1; s[1] += ca != cb
        bin_ag[bn][0] += 1; bin_ag[bn][1] += ca != cb
        if ca != cb:
            kinds['class vs none' if 'none' in (ca, cb) else 'class vs other class'] += 1
            if 'none' not in (ca, cb):
                kinds[f'  {min(ca, cb)} / {max(ca, cb)}'] += 1
        elif ca != 'none':
            tpairs.append((norm(a[i].get('type')), norm(b[i].get('type'))))
            pa, pb = a[i].get('properties') or {}, b[i].get('properties') or {}
            if not isinstance(pa, dict): pa = {}
            if not isinstance(pb, dict): pb = {}
            ka, kb = {k for k, v in pa.items() if v not in (None, '', [])}, {k for k, v in pb.items() if v not in (None, '', [])}
            if ka | kb:
                jacc.append(len(ka & kb) / len(ka | kb))
            key_both += len(ka & kb); key_one += len(ka ^ kb)
            val_same += sum(norm(pa[k]) == norm(pb[k]) for k in ka & kb)
P = len(pairs)
print(f"\nunit pairs {P}; classified share (both runs pooled) {classified[1] / 2 / max(1, classified[0]):.3f}")
print('class counts run1', dict(cls_counts.most_common()))
print(f"class agreement {sum(x == y for x, y in pairs) / P:.3f}  kappa {kappa(pairs):.3f}")
bp = [(x != 'none', y != 'none') for x, y in pairs]
print(f"classified-vs-none agreement {sum(x == y for x, y in bp) / P:.3f}  kappa {kappa(bp):.3f}")
both_cls = sum(1 for x, y in pairs if x != 'none' and y != 'none')
print(f"units classified in both runs {both_cls}; same class among them {sum(1 for x, y in pairs if x != 'none' and x == y) / max(1, both_cls):.3f}")
print(f"type agreement (same class) {sum(x == y for x, y in tpairs) / max(1, len(tpairs)):.3f} of {len(tpairs)}")
print(f"property keys: in both {key_both}, in one only {key_one} (key agreement {key_both / max(1, key_both + key_one):.3f}); "
      f"mean key Jaccard {statistics.mean(jacc) if jacc else 0:.3f}; values equal (normalised) {val_same / max(1, key_both):.3f} of {key_both}")
print('disagreement kinds', dict(kinds.most_common(12)))
print('disagreement by shape (units, disagree, rate):')
for k, (n, x) in sorted(by_shape.items(), key=lambda kv: -kv[1][0]):
    print(f'  {k:18} {n:5} {x:4} {x / n:.3f}')
print('disagreement by chunk size:')
for k in ('<50', '50-99', '100-199', '200+'):
    if k in bin_ag:
        n, x = bin_ag[k]; print(f'  {k:8} units {n:5} disagree {x / n:.3f}')
by_size = collections.defaultdict(list)
for j in jobs:
    for r in j['runs']:
        by_size['<50' if len(j['units']) < 50 else '50-99' if len(j['units']) < 100 else '100-199' if len(j['units']) < 200 else '200+'].append(r['secs'])
print('secs by chunk size', {k: (len(v), statistics.median(v)) for k, v in sorted(by_size.items())})

if len(sys.argv) > 2:  # banking: A's rule-like entities in the sampled chunks
    KG = Path('/Users/surjitdas/artmind_vaults/kgx_bank_a/.artmind/data/kg')
    tot = found = same1 = same_both = same_any = unit_hit = 0
    a_cls = collections.Counter(); miss_why = collections.Counter()
    per_chunk = []
    for j in jobs:
        obs = json.load(open(KG / j['domain'] / j['folder'] / 'observations.json'))
        chunks = {c['id']: c for c in json.load(open(KG / j['domain'] / j['folder'] / 'chunks.json'))}
        text = norm(chunks[j['chunk_id']]['text'])
        mine = [o for o in obs if o.get('chunk_id') == j['chunk_id'] and o.get('entity_class') in RULE]
        r = [{int(k): v for k, v in x['answers'].items()} for x in j['runs']]
        ours = sum(1 for i in range(1, len(j['units']) + 1) if r and cls(r[0].get(i)) != 'none')
        per_chunk.append((len(mine), ours))
        for o in mine:
            tot += 1; a_cls[o['entity_class']] += 1
            nm = norm(o.get('name'))
            if not nm or nm not in text:
                continue
            found += 1
            hits = [i for i, u in enumerate(j['units'], 1) if nm in norm(u['text']) or norm(u['name']) == nm]
            if not hits:
                miss_why['no unit holds the name'] += 1
                continue
            unit_hit += 1
            got = [[cls(rr.get(i)) for i in hits] for rr in r]
            s1 = o['entity_class'] in got[0]
            sb = all(o['entity_class'] in g for g in got)
            sa = any(o['entity_class'] in g for g in got)
            same1 += s1; same_both += sb; same_any += sa
            if not sa:
                other = {c for g in got for c in g} - {'none'}
                miss_why['units only none' if not other else 'units other class'] += 1
    print(f"\nA (staging) rule-like entities in sampled chunks {tot} {dict(a_cls)}")
    print(f"  name found in chunk text {found}; a unit holds it {unit_hit}; same class run1 {same1}, both runs {same_both}, either {same_any}")
    print('  misses', dict(miss_why))
    print(f"  per chunk A entities vs units classified (run1): A {sum(x for x, _ in per_chunk)} ours {sum(y for _, y in per_chunk)}")
