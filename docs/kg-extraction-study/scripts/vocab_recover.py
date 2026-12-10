"""How much of the reviewed vocabulary (vocab_b) a fresh proposal pass (vocab_c) recovers, on the pilot notes.
Counts only on stdout.

Gold = vocab_b entries some form of which appears in the pilot notes ("reachable"), split by how many notes
mention them. A gold entry is found when a proposed entry shares a form with it (any class); class agreement,
alias recovery (gold forms present in the notes that the proposal also lists), splits (one gold entry, several
proposals) and over-merges (one proposal covering several gold entries of a class) follow.
Precision: proposed entries that match a gold entry; the rest are new names, generic nouns or noise.
"""
import collections, json, re
from pathlib import Path

import yaml
from artmind.ingest import _parse_md_frontmatter

S = Path('/private/tmp/claude-501/s/449199334035/scratchpad')
V = Path('/Users/surjitdas/artmind_vaults/kgx_brain_a')


def norm(s):
    s = re.sub(r"[’']s\b", '', str(s or ''))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', s)).strip().casefold()


def forms(e):
    return {f for f in (norm(x) for x in [e['name'], *e.get('aliases', [])]) if len(f) >= 3}


texts = []
for rel in (S / 'pilot/notes.txt').read_text().splitlines():
    if rel:
        _, body = _parse_md_frontmatter((V / rel).read_text(encoding='utf-8'))
        texts.append(' ' + norm(body) + ' ')

b = json.loads((S / 'pilot/vocab_b.json').read_text())
c = json.loads((S / 'pilot/vocab_c.json').read_text())
gold = []
for e in b['entries']:
    present = {f for f in forms(e) if any(f' {f} ' in t for t in texts)}
    if present:
        gold.append((e, present, sum(1 for t in texts if any(f' {f} ' in t for f in present))))
prop = [(e, forms(e)) for e in c['entries']]
by_form = collections.defaultdict(list)
for j, (e, fs) in enumerate(prop):
    for f in fs:
        by_form[f].append(j)

stats = collections.Counter()
matched_prop = collections.defaultdict(set)
for i, (e, present, df) in enumerate(gold):
    band = 'df>=2' if df >= 2 else 'df=1'
    stats[f'gold {band}'] += 1
    hits = {j for f in present for j in by_form.get(f, [])}
    if not hits:
        continue
    stats[f'found {band}'] += 1
    for j in hits:
        matched_prop[j].add(i)
    if any(prop[j][0]['cls'] == e['cls'] for j in hits):
        stats[f'class ok {band}'] += 1
    if len({j for j in hits if prop[j][0]['cls'] == e['cls']}) > 1:
        stats['split'] += 1
    got = set().union(*(prop[j][1] for j in hits))
    stats['alias forms present'] += len(present)
    stats['alias forms recovered'] += len(present & got)

over = sum(1 for j, gs in matched_prop.items() if len({gold[i][0]['cls'] for i in gs if gold[i][0]['cls'] == prop[j][0]['cls']}) and
           len([i for i in gs if gold[i][0]['cls'] == prop[j][0]['cls']]) > 1)
for band in ('df>=2', 'df=1'):
    g = stats[f'gold {band}']
    print(f"gold {band}: {g} | found {stats[f'found {band}'] / max(1, g):.0%} | right class {stats[f'class ok {band}'] / max(1, g):.0%}")
print(f"alias forms recovered {stats['alias forms recovered']}/{stats['alias forms present']} "
      f"({stats['alias forms recovered'] / max(1, stats['alias forms present']):.0%}) | splits {stats['split']} | over-merges {over} "
      "(the reviewed list scored against itself gives 22 and 22: entries that share a form)")
print(f"proposed {len(prop)} | matching a reviewed entry {len(matched_prop) / max(1, len(prop)):.0%} | "
      f"new {len(prop) - len(matched_prop)} (new names, generic nouns or noise: inspect privately)")
print('proposed per class', dict(collections.Counter(e['cls'] for e, _ in prop)))

schema = yaml.safe_load(open(V / '.artmind/domains/schemas/personal_journal_schema.yaml'))
for cls, ts in (c.get('types') or {}).items():
    ex = {norm(x) for x in schema['entity_types'][cls].get('type_examples') or []}
    print(f"types {cls}: proposed {len(ts)}, schema examples {len(ex)}, shared {len(set(map(norm, ts)) & ex)}")
for cls, ls in (c.get('labels') or {}).items():
    ref = {norm(x) for x in b['labels'].get(cls, [])}
    print(f"labels {cls}: proposed {len(ls)}, reviewed list {len(ref)}, shared {len(set(map(norm, ls)) & ref)}")
