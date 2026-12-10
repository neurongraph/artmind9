"""PERSON keys sharing a first word, per vault: classify each group. Counts only, no names.
argv: vault names. Classes per group:
  bare+full   one key is a single word and another starts with it (likely one person split)
  vocab-same  two keys of the group are forms of one vocab_b entry (closed task failed to link)
  distinct    all keys multi-word with different rest (likely different people)
  kin         first word is a kin/role word (my, mom, uncle...)"""
import collections, json, re, sys
from pathlib import Path

SP = Path('/private/tmp/claude-501/s/449199334035/scratchpad')
ROOT = Path('/Users/surjitdas/artmind_vaults')
pilot = {Path(l).stem for l in (SP / 'pilot/notes.txt').read_text().splitlines() if l}
KIN = {'my', 'mom', 'dad', 'mother', 'father', 'uncle', 'aunt', 'brother', 'sister', 'the', 'mr', 'mrs', 'dr', 'ms'}


def norm(s):
    return re.sub(r'\s+', ' ', str(s or '')).strip().casefold()


vocab = json.loads((SP / 'pilot/vocab_b.json').read_text())['entries']
form_to_entry = {}
for i, e in enumerate(vocab):
    if e['cls'] != 'PERSON':
        continue
    for f in [e['name'], *e['aliases']]:
        form_to_entry.setdefault(norm(f), set()).add(i)

for v in sys.argv[1:]:
    base = ROOT / v / '.artmind/data/kg/personal_journal'
    persons = collections.Counter()
    for p in base.iterdir():
        if p.is_dir() and p.name.split('~')[0] in pilot and (p / 'observations.json').exists():
            for o in json.loads((p / 'observations.json').read_text()):
                if o.get('entity_class') == 'PERSON':
                    persons[o.get('key') or norm(o.get('canonical_name') or o.get('name'))] += 1
    groups = collections.defaultdict(list)
    for k in persons:
        w = str(k).split()
        if w:
            groups[w[0]].append(str(k))
    kinds = collections.Counter()
    keys_in = collections.Counter()
    for first, ks in groups.items():
        if len(ks) < 2:
            continue
        ents = [form_to_entry.get(norm(k), set()) for k in ks]
        shared = any(a & b for i, a in enumerate(ents) for b in ents[i + 1:])
        if first in KIN:
            kind = 'kin'
        elif shared:
            kind = 'vocab-same'
        elif any(len(k.split()) == 1 for k in ks):
            kind = 'bare+full'
        else:
            kind = 'distinct'
        kinds[kind] += 1
        keys_in[kind] += len(ks)
    print(f'== {v}: person keys {len(persons)}, groups {sum(kinds.values())}, keys in groups {sum(keys_in.values())}')
    for k in ('bare+full', 'vocab-same', 'distinct', 'kin'):
        print(f'  {k:11} groups {kinds[k]:3}  keys {keys_in[k]:3}')
