"""Vocabulary proposal pass (experiment only; study note 06).

A fresh vault has no seed and no graph, so its vocabulary has to come from the documents.
One fast LLM call per batch of notes proposes the things that may recur (named classes, with
every surface form), short type labels for happenings and emotion labels; code then groups
variants, counts document frequency by plain text search and keeps what recurs.

Writes pilot/vocab_c.json in the same format as vocab_b.json (closed_task can read it), and
pilot/vocab_c_raw/ (cached answers; private). Env: DRY=1 builds the prompts only (no LLM),
BATCH_CHARS (default 8000), WORKERS (default 4), MIN_DF (default 2).
"""
import collections, json, os, re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from artmind.ingest import _parse_md_frontmatter
from artmind.schema_validate import class_identity

S = Path('/private/tmp/claude-501/s/449199334035/scratchpad')
V = Path('/Users/surjitdas/artmind_vaults/kgx_brain_a')
OUT, RAW = S / 'pilot/vocab_c.json', S / 'pilot/vocab_c_raw'
DRY = os.environ.get('DRY') == '1'
BATCH_CHARS = int(os.environ.get('BATCH_CHARS', '8000'))
WORKERS = int(os.environ.get('WORKERS', '4'))
MIN_DF = int(os.environ.get('MIN_DF', '2'))
KIN = yaml.safe_load(open('/Users/surjitdas/projects/artmind9/.claude/worktrees/kg-extraction-review/artmind/insights/aliases.yaml'))
KIN_WORDS = {w for g in KIN for w in g}
PRONOUNS = {'i', 'me', 'my', 'we', 'us', 'our', 'he', 'him', 'his', 'she', 'her', 'they', 'them', 'their', 'it'}


def norm(s):
    s = re.sub(r"[’']s\b", '', str(s or ''))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', s)).strip().casefold()


schema = yaml.safe_load(open(V / '.artmind/domains/schemas/personal_journal_schema.yaml'))
types = schema['entity_types']
NAMED = [c for c in types if class_identity(schema, c) == 'name']
OCC = [c for c in types if class_identity(schema, c) == 'occasion']
CAT = [c for c in types if class_identity(schema, c) == 'category']

notes = []
for rel in (S / 'pilot/notes.txt').read_text().splitlines():
    if rel:
        _, body = _parse_md_frontmatter((V / rel).read_text(encoding='utf-8'))
        notes.append((Path(rel).stem, body.strip()))

batches, cur, size = [], [], 0
for nid, body in notes:
    if cur and size + len(body) > BATCH_CHARS:
        batches.append(cur)
        cur, size = [], 0
    cur.append((nid, body))
    size += len(body)
batches.append(cur)


def prompt(batch):
    cls = '\n'.join(f'  {c}: {(types[c].get("description") or "")[:120]}' for c in NAMED)
    occ = '\n'.join(f'  {c}: {(types[c].get("description") or "")[:120]}' for c in OCC)
    cat = ', '.join(CAT)
    text = '\n\n'.join(f'<note id="{nid}">\n{body}\n</note>' for nid, body in batch)
    return f"""You are building the vocabulary for a knowledge graph of one person's journal. The author writes in the first person.

Read the notes and list:

1. "things": every specific person, place, organisation, product, project or other named thing, in one of these classes:
{cls}
   For each give:
   - "name": the fullest name the notes use
   - "class": one class above
   - "forms": every way these notes refer to it, copied exactly (nicknames, short names, abbreviations, and kin words like "Dad" only when they always mean this one person)
   - "relation": its relation to the author if the notes state it (e.g. father, wife, son, colleague, client, employer, home city), else ""
   - "notes": the note ids it appears in
   Leave out the author, generic nouns ("the hotel", "office", "the doctor" with no name) and pronouns.

2. "happenings": for each happening in these classes, a short general type label (1-3 words, lower case, e.g. "hospital stay", "family trip"), reusing a label you already gave for the same kind of happening:
{occ}
   Give {{"class", "type", "notes"}}.

3. "labels": the feelings the author expresses ({cat}), one or two lower-case words each, as {{"class": "{CAT[0] if CAT else ''}", "label", "notes"}}.

Reply with JSON only: {{"things": [...], "happenings": [...], "labels": [...]}}

{text}
"""


def ask(i_batch):
    i, batch = i_batch
    f = RAW / f'{i:03d}.json'
    if f.exists():
        return json.loads(f.read_text())
    from artmind.extraction import call_llm, parse_json_response
    from utils.functions import load_env, resolve_llm_model
    txt = call_llm(resolve_llm_model(load_env()), prompt(batch))
    ans = parse_json_response(txt) or {}
    f.write_text(json.dumps(ans, ensure_ascii=False))
    return ans


if DRY:
    sizes = [len(prompt(b)) for b in batches]
    print(f'{len(notes)} notes, {len(batches)} calls, prompt chars min {min(sizes)} max {max(sizes)} total {sum(sizes)}')
    print('named', NAMED, '| occasion', OCC, '| category', CAT)
    raise SystemExit

RAW.mkdir(parents=True, exist_ok=True)
with ThreadPoolExecutor(WORKERS) as ex:
    answers = list(ex.map(ask, enumerate(batches)))

# ---- group variants: same class and a shared form (forms of 3+ chars, not kin words alone) ----
ntext = {nid: ' ' + norm(body) + ' ' for nid, body in notes}
items = []
for ans in answers:
    for t in ans.get('things') or []:
        c = t.get('class')
        if c not in NAMED or not t.get('name'):
            continue
        forms = {norm(x) for x in [t['name'], *(t.get('forms') or [])]}
        forms = {f for f in forms if len(f) >= 3 and f not in PRONOUNS}
        if forms:
            items.append({'cls': c, 'name': str(t['name']).strip(), 'forms': forms, 'raw': [t['name'], *(t.get('forms') or [])],
                          'rel': str(t.get('relation') or '').strip().lower()})
parent = list(range(len(items)))


NOT_FIRST = {'my', 'our', 'the', 'a', 'dr', 'mr', 'mrs', 'ms', 'prof', 'sir', 'shri', 'smt'}


def initial_form(raw):
    """'Jane Doe' -> 'jane d'. Both words written capitalised, the first not a title or
    determiner, the last not a kin word and not already an initial; else None."""
    w = re.sub(r"[^\w\s]", " ", str(raw)).split()
    if len(w) < 2 or not all(x[:1].isupper() for x in w):
        return None
    first, last = w[0].casefold(), w[-1].casefold()
    if first in NOT_FIRST or last in KIN_WORDS or len(last) < 2 or not (first.isalpha() and last.isalpha()):
        return None
    return f'{first} {last[0]}'


def find(x):
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


# The author's naming habit (user, 2026-12-09): a person is also written as first name + the
# surname's initial ("Jane Doe" = "Jane D"). Derive that form for every 2+ word PERSON name,
# and use it only when exactly one full name yields it (two "Jane D..." would be ambiguous).
derived_by = collections.defaultdict(set)
for it in items:
    if it['cls'] == 'PERSON':
        for r in it['raw']:
            d = initial_form(r)
            if d:
                derived_by[d].add(norm(r))
for it in items:
    if it['cls'] == 'PERSON':
        for r in list(it['raw']):
            d = initial_form(r)
            if d and len(derived_by[d]) == 1:
                it['forms'].add(d)
                it['raw'].append(d.split()[0].title() + ' ' + d.split()[1].upper())

# Kin words: "dad" alone must not join two different people's groups, but entries whose kin forms
# fall in one kin group and whose stated relation is empty or in that group are one person
# ("Dad", "Daddy", "dad" with relation "father").
KIN_GROUP = {w: i for i, g in enumerate(KIN) for w in g}
key_owner = {}
for i, it in enumerate(items):
    for f in it['forms']:
        if f in KIN_WORDS:
            gid = KIN_GROUP.get(f)
            rel = it['rel']
            if gid is None or (rel and KIN_GROUP.get(rel) != gid):
                continue
            k = (it['cls'], f'kin:{gid}')
        else:
            k = (it['cls'], f)
        if k in key_owner:
            parent[find(i)] = find(key_owner[k])
        else:
            key_owner[k] = i
groups = collections.defaultdict(list)
for i in range(len(items)):
    groups[find(i)].append(items[i])

entries, singletons = [], 0
for g in groups.values():
    forms = set().union(*(it['forms'] for it in g))
    df = sum(1 for t in ntext.values() if any(f' {f} ' in t for f in forms))
    if df < MIN_DF:
        singletons += 1
        continue
    names = collections.Counter(it['name'] for it in g)
    name = max(names, key=lambda n: (names[n], len(n)))
    raw_forms = {str(x).strip() for it in g for x in it['raw'] if str(x).strip()}
    rels = collections.Counter(it['rel'] for it in g if it['rel'])
    entries.append({'name': name, 'cls': collections.Counter(it['cls'] for it in g).most_common(1)[0][0],
                    'aliases': sorted(x for x in raw_forms if x != name and norm(x) not in PRONOUNS and len(norm(x)) >= 2),
                    'type': None, 'rel': [rels.most_common(1)[0][0]] if rels else [], 'obs': df, 'src': 'proposed'})


def counted(rows, key):
    c = collections.defaultdict(set)
    for r in rows:
        if r.get(key):
            c[(r.get('class'), norm(r[key]))] |= set(map(str, r.get('notes') or []))
    return c


occ = counted([h for a in answers for h in a.get('happenings') or []], 'type')
lab = counted([x for a in answers for x in a.get('labels') or []], 'label')
types_out = {c: sorted(t for (cc, t), ns in occ.items() if cc == c and len(ns) >= MIN_DF) for c in OCC}
labels_out = {c: sorted(t for (cc, t), ns in lab.items() if cc == c and len(ns) >= MIN_DF) for c in CAT}

b = json.loads((S / 'pilot/vocab_b.json').read_text())
OUT.write_text(json.dumps({'entries': entries, 'narrator': b['narrator'], 'kin': b['kin'], 'labels': labels_out,
                           'types': types_out}, ensure_ascii=False, indent=1))
print(f'{len(batches)} calls | proposed things {len(items)} -> groups {len(groups)} -> kept (df>={MIN_DF}) {len(entries)}, '
      f'dropped as one-offs {singletons}')
print('kept per class', dict(collections.Counter(e['cls'] for e in entries)))
print('happening types kept', {c: len(v) for c, v in types_out.items()}, '| labels kept', {c: len(v) for c, v in labels_out.items()})
