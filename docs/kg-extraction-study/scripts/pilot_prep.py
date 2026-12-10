"""Pilot prep (counts only on stdout): the arm-B vocabulary JSON and the note list.
Vocabulary = reviewed my_life seed + brain01 graph names seen in >= 2 notes that are not a
single dictionary word and not already in the seed; narrator; kin groups; EMOTION labels."""
import csv, datetime as dt, json, re, yaml
from pathlib import Path

S = Path('/private/tmp/claude-501/s/449199334035/scratchpad')
B = Path('/Users/surjitdas/artmind_vaults/brain01')


def norm(s):
    s = re.sub(r"[’']s\b", '', str(s or ''))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', s)).strip().casefold()


entries = []
seed = '/Users/surjitdas/artmind_vaults/my_life/.artmind/data/structured_text/personal_journal/identity_seed.csv'
for r in csv.DictReader(open(seed, encoding='utf-8')):
    if r['include'] != 'y':
        continue
    try:
        obs = int(float(r['notes_count']))
    except ValueError:
        obs = 0
    entries.append({'name': r['canonical_name'], 'cls': r['class'],
                    'aliases': [a.strip() for a in r['aliases'].split('|') if a.strip()][:3],
                    'type': r['type'] or None, 'rel': [r['relation_to_narrator']] if r['relation_to_narrator'].strip() else [],
                    'obs': obs, 'src': 'seed'})
seed_forms = {norm(x) for e in entries for x in [e['name'], *e['aliases']]}
words = {w.strip().casefold() for w in open('/usr/share/dict/words')}
pool = json.load(open(S / 'step0/brain01/pool_graph.json'))['entities']
added = 0
labels = []
for e in sorted(pool, key=lambda e: -e['obs']):
    if e['cls'] == 'EMOTION':
        if len(e['docs']) >= 2 and len(labels) < 80:
            labels.append(e['name'])
        continue
    if len(e['docs']) < 2:
        continue
    toks = norm(e['name']).split()
    if len(toks) == 1 and toks[0] in words:
        continue
    if {norm(x) for x in [e['name'], *e['aliases']]} & seed_forms:
        continue
    entries.append({'name': e['name'], 'cls': e['cls'], 'aliases': e['aliases'][:3], 'type': e.get('type'),
                    'rel': e.get('rel') or [], 'obs': e['obs'], 'src': 'graph2'})
    added += 1
plan = yaml.safe_load(open(B / '.artmind/domains/plan/personal_journal.yaml'))
n = plan['narrator']
vocab = {'entries': entries,
         'narrator': {'name': n['name'], 'cls': n['entity_class'], 'aliases': n.get('aliases') or [],
                      'type': 'self', 'rel': ['self'], 'obs': 10**6, 'src': 'narrator'},
         'kin': yaml.safe_load(open('/Users/surjitdas/projects/artmind9/.claude/worktrees/kg-extraction-review/artmind/insights/aliases.yaml')),
         'labels': {'EMOTION': labels}}
(S / 'pilot').mkdir(exist_ok=True)
(S / 'pilot/vocab_b.json').write_text(json.dumps(vocab, ensure_ascii=False), encoding='utf-8')
print('vocab entries', len(entries), '(seed', len(entries) - added, '+ graph', added, ') labels', len(labels))

# notes: questions' dated notes, plus one day either side
qd = json.load(open(S / 'brain01_qdates.json'))
core = sorted({d for q in ('Q02', 'Q03', 'Q04', 'Q10', 'Q14', 'Q24', 'Q27') for d in qd.get(q, [])})
notes = {p.stem: p for p in B.glob('02. Journal/**/*.md')}
pick = set()
for d in core:
    try:
        day = dt.date.fromisoformat(d)
    except ValueError:
        continue
    for k in (-1, 0, 1):
        s = (day + dt.timedelta(days=k)).isoformat()
        if s in notes:
            pick.add(s)
rel = sorted(str(notes[s].relative_to(B)) for s in pick)
(S / 'pilot/notes.txt').write_text('\n'.join(rel) + '\n', encoding='utf-8')
print('questions with dates', sum(1 for q in ('Q02', 'Q03', 'Q04', 'Q10', 'Q14', 'Q24', 'Q27') if qd.get(q)),
      '| core notes', sum(1 for d in core if d in notes), '| with +-1 day', len(rel))
