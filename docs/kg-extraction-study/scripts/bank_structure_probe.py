"""Do A's rule-like entities come from document structure? For each observation of a rule-like class in
kgx_bank_a staging, find which structural unit of its chunk text best holds its name: a heading, a
numbered/bulleted list item, a table row, or only running prose. Also count structural units in the
corpus. Banking corpus is public; prints counts and a few examples."""
import collections, json, re, sys
from pathlib import Path

RULE = {'POLICY_PROVISION', 'PROCESS_STEP', 'CONTROL_MEASURE', 'BUSINESS_RULE', 'METRIC_TARGET',
        'COMPLIANCE_OBLIGATION', 'DECISION_POINT', 'RISK_METRIC', 'ESCALATION_LEVEL', 'ELIGIBILITY_RULE'}
KG = Path('/Users/surjitdas/artmind_vaults/kgx_bank_a/.artmind/data/kg')
STOP = {'the', 'a', 'an', 'of', 'and', 'or', 'for', 'to', 'in', 'on', 'with', 'by', 'at', 'is', 'are', 'be'}


def words(s):
    return [w for w in re.findall(r'[a-z0-9£%]+', s.casefold()) if w not in STOP]


def units(text):
    out = []
    for line in text.splitlines():
        t = line.strip()
        if not t:
            continue
        if t.startswith('#'):
            out.append(('heading', t))
        elif t.startswith('|') and not re.match(r'^\|[\s\-:|]+\|$', t):
            out.append(('table_row', t))
        elif re.match(r'^(\d+[.)]|[-*+]|[a-z][.)])\s', t):
            out.append(('list_item', t))
        else:
            out.append(('prose', t))
    return out


def best_unit(name, us):
    nw = set(words(name))
    if not nw:
        return None, 0
    best, score = None, 0.0
    for kind, t in us:
        s = len(nw & set(words(t))) / len(nw)
        # prefer structure over prose on ties
        if s > score or (s == score and best == 'prose' and kind != 'prose'):
            best, score = kind, s
    return best, score


kinds = collections.Counter()
per_class = collections.defaultdict(collections.Counter)
examples = collections.defaultdict(list)
unit_totals = collections.Counter()
for d in KG.glob('banking*/*'):
    if not (d / 'chunks.json').exists() or not (d / 'observations.json').exists():
        continue
    chunks = {c.get('id') or c.get('chunk_id'): c.get('text') or '' for c in json.loads((d / 'chunks.json').read_text())}
    for t in chunks.values():
        unit_totals.update(k for k, _ in units(t))
    for o in json.loads((d / 'observations.json').read_text()):
        if o.get('entity_class') not in RULE:
            continue
        cid = o.get('chunk_id') or (o.get('chunk_ids') or [None])[0] or o.get('source_chunk')
        text = chunks.get(cid) or '\n'.join(chunks.values())
        kind, sc = best_unit(o.get('name') or '', units(text))
        k = kind if sc >= 0.6 else 'no_match'
        kinds[k] += 1
        per_class[o['entity_class']][k] += 1
        if len(examples[k]) < 4:
            examples[k].append((o['entity_class'], o.get('name')))
print('rule-like observations by best structural unit (>= 60% of name words in one unit):', dict(kinds))
for c, v in sorted(per_class.items(), key=lambda x: -sum(x[1].values())):
    print(f'  {c:24}', dict(v))
print('structural units in all chunks:', dict(unit_totals))
for k, v in examples.items():
    print('eg', k, v)
