"""Cross-class duplicates in a proposed vocabulary, split by whether the two classes share a schema
(experiment only; study note 09).

A form kept under two classes is a real duplicate when one domain schema declares both classes
(the closed task would offer both for one chunk); when no schema declares both, it is the same
thing under each domain's own class (DEPARTMENT in risk_governance, ORGANIZATIONAL_UNIT in
organization), which a per-domain vocabulary keeps apart. Also traces which raw proposals put a
given form into a group (--trace FORM), to find the link behind an over-merge.

  python vocab_cross_class.py --vocab banking_vocab.json --schema '<glob>' [--raw DIR --trace 'com-pol-006']
"""
import argparse, collections, glob, json, re
from pathlib import Path

import yaml

ap = argparse.ArgumentParser()
ap.add_argument('--vocab', required=True, type=Path)
ap.add_argument('--schema', required=True)
ap.add_argument('--raw', type=Path)
ap.add_argument('--trace', action='append', default=[])
A = ap.parse_args()


def norm(s):
    s = re.sub(r"[’']s\b", '', str(s or ''))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', s)).strip().casefold()


schemas = [set((yaml.safe_load(open(f)).get('entity_types') or {})) for f in sorted(glob.glob(A.schema))]
together = lambda a, b: any(a in s and b in s for s in schemas)

E = json.loads(A.vocab.read_text())['entries']
fcls = collections.defaultdict(set)
for e in E:
    for f in {norm(x) for x in [e['name'], *e['aliases']]}:
        if len(f) >= 3:
            fcls[f].add((e['cls'], e['name']))
same, across = collections.defaultdict(list), collections.defaultdict(list)
for f, s in fcls.items():
    cl = sorted({c for c, _ in s})
    if len(cl) < 2:
        continue
    pair_same = any(together(a, b) for i, a in enumerate(cl) for b in cl[i + 1:])
    key = ' | '.join(sorted(f'{c}:{n}' for c, n in s))
    (same if pair_same else across)[key].append(f)
print(f'cross-class groups: {len(same) + len(across)}; classes in one schema {len(same)}, '
      f'only across schemas {len(across)}')
print('-- in one schema (sample)')
for k, fs in list(same.items())[:40]:
    print('  ', k, '  forms:', fs[:3])
pairs = collections.Counter(' / '.join(sorted({c for c in re.findall(r'(\w+):', k)})) for k in across)
print('-- across schemas, class pairs', pairs.most_common(12))

for t in A.trace:
    print(f'-- proposals containing form {t!r}')
    for f in sorted(A.raw.glob('*.json')):
        for th in json.loads(f.read_text()).get('things') or []:
            if t in {norm(x) for x in [th.get('name'), *(th.get('forms') or [])]}:
                print('  ', f.name, th.get('class'), th.get('name'), '|', th.get('forms'))
