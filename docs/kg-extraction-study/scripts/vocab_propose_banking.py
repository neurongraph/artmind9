"""Vocabulary proposal pass, general version (experiment only; study notes 06 and 09).

Same method as vocab_propose.py (brain01), with paths and settings as arguments: one fast LLM
call per batch of documents (batched within one domain, prompted with that domain's named
classes) proposes the things that may recur, with every surface form; code groups variants
(union-find over same-class shared forms), counts document frequency by plain text search over
all documents and keeps entries with df >= MIN_DF.

Output keeps the closed-task shape (entries with name, cls, aliases, type, rel, obs, src;
narrator; kin; labels; types). A corpus with no narrator and no kin groups emits them empty.
Each entry also carries `domains` (the domains whose documents proposed it; closed_task ignores
the key) and `df1` is reported. With --split, one extra file per domain holds the entries whose
class that domain's schema declares.

Documents:
  --from-staging          every <vault>/.artmind/data/kg/<domain>/*/document.json (domain + source path)
  --docs GLOB             vault-relative glob (needs exactly one --schema)
  --docs @FILE            lines "domain<TAB>vault-relative path" or "path"
Schemas: --schema PATH (domain = filename before _schema.yaml) or --schema DOMAIN=PATH, repeatable.

Example:
  env -u ANTHROPIC_BASE_URL ARTMIND_VAULT=<vault> PYTHONPATH=<worktree> python vocab_propose_banking.py \
    --vault <vault> --from-staging --schema '<vault>/.artmind/domains/schemas/banking.*_schema.yaml' \
    --out banking_vocab.json --raw banking_vocab_raw --min-df 2 --dry
"""
import argparse, collections, glob, json, re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from artmind.ingest import _parse_md_frontmatter
from artmind.schema_validate import class_identity

ap = argparse.ArgumentParser()
ap.add_argument('--vault', required=True, type=Path)
ap.add_argument('--docs')
ap.add_argument('--from-staging', action='store_true')
ap.add_argument('--schema', action='append', required=True, help='PATH or DOMAIN=PATH; globs allowed in PATH')
ap.add_argument('--out', required=True, type=Path)
ap.add_argument('--raw', required=True, type=Path, help='cache dir for raw answers')
ap.add_argument('--min-df', type=int, default=2)
ap.add_argument('--batch-chars', type=int, default=12000)
ap.add_argument('--workers', type=int, default=4)
ap.add_argument('--corpus', default="a bank's internal documents (policies, procedures, products, governance, cases)")
ap.add_argument('--kin', type=Path, help='kin-group yaml (journals only); omitted = no kin grouping')
ap.add_argument('--split', action='store_true', help='also write <out stem>.<domain>.json per domain')
ap.add_argument('--dry', action='store_true', help='build prompts only, no LLM')
ap.add_argument('--guards', action='store_true',
                help='drop deictic, value and wiki-link forms; hyphen/plural-insensitive grouping (note 09 fix 1)')
ap.add_argument('--institution', action='append',
                help='"Name|Form|...=CLASS": add the corpus institution as one entry (note 09 fix 2)')
A = ap.parse_args()
V = A.vault

KIN = yaml.safe_load(open(A.kin)) if A.kin else []
KIN_WORDS = {w for g in KIN for w in g}
PRONOUNS = {'i', 'me', 'my', 'we', 'us', 'our', 'he', 'him', 'his', 'she', 'her', 'they', 'them', 'their', 'it'}


def norm(s):
    s = re.sub(r"[’']s\b", '', str(s or ''))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', s)).strip().casefold()


# ---- schemas per domain ----
SCHEMAS = {}
for spec in A.schema:
    dom, _, pat = spec.rpartition('=') if '=' in spec else ('', '', spec)
    for f in sorted(glob.glob(pat)):
        d = dom or Path(f).name.removesuffix('_schema.yaml')
        s = yaml.safe_load(open(f))
        t = s.get('entity_types') or {}
        SCHEMAS[d] = {'types': t,
                      'named': [c for c in t if class_identity(s, c) == 'name'],
                      'occ': [c for c in t if class_identity(s, c) == 'occasion'],
                      'cat': [c for c in t if class_identity(s, c) == 'category']}
if not SCHEMAS:
    raise SystemExit('no schema matched')

# ---- documents ----
docs = []  # (domain, doc id, body)
if A.from_staging:
    for f in sorted((V / '.artmind/data/kg').glob('*/*/document.json')):
        j = json.loads(f.read_text())
        docs.append((j['_domain'], j['source_path']))
elif A.docs and A.docs.startswith('@'):
    for line in Path(A.docs[1:]).read_text().splitlines():
        if line.strip():
            d, _, p = line.rpartition('\t')
            docs.append((d or next(iter(SCHEMAS)), p))
elif A.docs:
    if len(SCHEMAS) != 1:
        raise SystemExit('--docs GLOB needs exactly one --schema')
    docs = [(next(iter(SCHEMAS)), str(p.relative_to(V))) for p in sorted(V.glob(A.docs))]
else:
    raise SystemExit('give --docs or --from-staging')
notes = []
for d, rel in docs:
    if d not in SCHEMAS:
        print(f'skip {rel}: no schema for {d}')
        continue
    _, body = _parse_md_frontmatter((V / rel).read_text(encoding='utf-8'))
    notes.append((d, rel, body.strip()))

batches = []  # (domain, [(id, body)])
for d in sorted({n[0] for n in notes}):
    cur, size = [], 0
    for dd, nid, body in notes:
        if dd != d:
            continue
        if cur and size + len(body) > A.batch_chars:
            batches.append((d, cur))
            cur, size = [], 0
        cur.append((nid, body))
        size += len(body)
    if cur:
        batches.append((d, cur))


def prompt(dom, batch):
    sc = SCHEMAS[dom]
    types = sc['types']
    one = lambda c: ' '.join(str(types[c].get('description') or '').split())[:140]
    cls = '\n'.join(f'  {c}: {one(c)}' for c in sc['named'])
    occ = '\n'.join(f'  {c}: {one(c)}' for c in sc['occ'])
    text = '\n\n'.join(f'<doc id="{nid}">\n{body}\n</doc>' for nid, body in batch)
    occ_part = f"""
2. "happenings": for each happening in these classes, a short general type label (1-3 words, lower case), reusing a label you already gave for the same kind of happening:
{occ}
   Give {{"class", "type", "notes"}}.
""" if occ else ''
    return f"""You are building the vocabulary for a knowledge graph of {A.corpus}.

Read the documents and list:

1. "things": every specific named thing in one of these classes:
{cls}
   For each give:
   - "name": the fullest name the documents use
   - "class": one class above
   - "forms": every way these documents refer to it, copied exactly (short names, abbreviations, codes, acronyms)
   - "notes": the doc ids it appears in
   Leave out generic nouns that name no particular thing ("the customer", "a branch", "the system") and pronouns.
{occ_part}
Reply with JSON only: {{"things": [...]{', "happenings": [...]' if occ else ''}}}

{text}
"""


def ask(i_batch):
    i, (dom, batch) = i_batch
    f = A.raw / f'{i:03d}.json'
    if f.exists():
        return json.loads(f.read_text())
    from artmind.extraction import call_llm, parse_json_response
    from utils.functions import load_env, resolve_llm_model
    txt = call_llm(resolve_llm_model(load_env()), prompt(dom, batch))
    ans = parse_json_response(txt) or {}
    ans['_domain'] = dom
    f.write_text(json.dumps(ans, ensure_ascii=False))
    return ans


if A.dry:
    sizes = [len(prompt(d, b)) for d, b in batches]
    print(f'{len(notes)} documents, {len(batches)} calls, prompt chars min {min(sizes)} max {max(sizes)} total {sum(sizes)}')
    for (d, b), s in zip(batches, sizes):
        print(f'  {d}: {len(b)} docs, {s} chars')
    for d, sc in SCHEMAS.items():
        print(d, 'named', len(sc['named']), 'occasion', len(sc['occ']), 'category', len(sc['cat']))
    raise SystemExit

A.raw.mkdir(parents=True, exist_ok=True)
with ThreadPoolExecutor(A.workers) as ex:
    answers = list(ex.map(ask, enumerate(batches)))

# ---- group variants: same class and a shared form (forms of 3+ chars, not kin words alone) ----
ntext = {nid: ' ' + norm(body) + ' ' for _, nid, body in notes}
items = []
bad_class = collections.Counter()
guarded = collections.Counter()

# Grouping guards (note 09, fix 1): forms that are not names of one thing. A deictic form
# ("this policy") or a value ("4.50%", "Tier 1", "£0-£10,000") shared by two proposals merged
# different things; a wiki-link is a document link, not a name.
DEICTIC = {'this', 'that', 'these', 'those'}
GENERIC_HEADS = {'the bank', 'our bank', 'the policy', 'the procedure', 'the customer', 'the system'}


VALUE_WORDS = {'aer', 'gross', 'tier', 'band', 'and', 'the', 'per', 'annum', 'over', 'under', 'from',
               'first', 'free', 'fee', 'min', 'max', 'minimum', 'maximum', 'each', 'month', 'year', 'day', 'days'}


def is_value(x):
    """An amount or rate with at most one other word: "4.50%", "£15 (first card free)", "£0–£10,000".
    A name that carries a value ("Fixed 2-Year Rate (<60% LTV)") is not one."""
    if not re.search(r'[£$€%]', x):
        return False
    words = [w for w in re.findall(r'[A-Za-z]{3,}', x) if w.casefold() not in VALUE_WORDS]
    return len(words) <= 1


def bad_form(x):
    x = str(x or '').strip()
    n = norm(x)
    return bool('[[' in x or is_value(x)
                or (n.split() and n.split()[0] in DEICTIC)
                or n in GENERIC_HEADS
                or re.fullmatch(r'(tier|level|band|grade|step|stage|phase|scenario)\s*\d+[a-z]?', n)
                or re.fullmatch(r'[\d\s.,\-–]+', n))


def gkey(f):
    """Union-find key: hyphens as spaces, last word singular ("Fixed-Rate Bond" = "Fixed Rate Bonds")."""
    w = f.replace('-', ' ').split()
    if w and len(w[-1]) > 4 and w[-1].endswith('s') and not w[-1].endswith('ss'):
        w[-1] = w[-1][:-1]
    return ' '.join(w)
for ans in answers:
    dom = ans.get('_domain')
    named = set(SCHEMAS[dom]['named']) if dom in SCHEMAS else set()
    for t in ans.get('things') or []:
        c = t.get('class')
        if c not in named or not t.get('name'):
            bad_class[c] += 1
            continue
        raw = [x for x in [t['name'], *(t.get('forms') or [])] if not (A.guards and bad_form(x))]
        if A.guards and (not raw or bad_form(t['name'])):
            guarded['name'] += 1
            continue
        guarded['forms'] += len(t.get('forms') or []) + 1 - len(raw)
        forms = {norm(x) for x in raw}
        forms = {f for f in forms if len(f) >= 3 and f not in PRONOUNS}
        if forms:
            items.append({'cls': c, 'name': str(t['name']).strip(), 'forms': forms, 'dom': dom,
                          'raw': raw,
                          'rel': str(t.get('relation') or '').strip().lower()})
parent = list(range(len(items)))

NOT_FIRST = {'my', 'our', 'the', 'a', 'dr', 'mr', 'mrs', 'ms', 'prof', 'sir', 'shri', 'smt'}


def initial_form(raw):
    """'Jane Doe' -> 'jane d' (journal naming habit; harmless elsewhere)."""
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
            k = (it['cls'], gkey(f) if A.guards else f)
        if k in key_owner:
            parent[find(i)] = find(key_owner[k])
        else:
            key_owner[k] = i
groups = collections.defaultdict(list)
for i in range(len(items)):
    groups[find(i)].append(items[i])

entries, all_groups = [], []
for g in groups.values():
    forms = set().union(*(it['forms'] for it in g))
    df = sum(1 for t in ntext.values() if any(f' {f} ' in t for f in forms))
    names = collections.Counter(it['name'] for it in g)
    name = max(names, key=lambda n: (names[n], len(n)))
    raw_forms = {str(x).strip() for it in g for x in it['raw'] if str(x).strip()}
    rels = collections.Counter(it['rel'] for it in g if it['rel'])
    e = {'name': name, 'cls': collections.Counter(it['cls'] for it in g).most_common(1)[0][0],
         'aliases': sorted(x for x in raw_forms if x != name and norm(x) not in PRONOUNS and len(norm(x)) >= 2),
         'type': None, 'rel': [rels.most_common(1)[0][0]] if rels else [], 'obs': df, 'src': 'proposed',
         'domains': sorted({it['dom'] for it in g})}
    all_groups.append(e)
    if df >= A.min_df:
        entries.append(e)

# The institution the corpus is written by (note 09, fix 2): in nearly every document, never
# proposed as its own thing. Like the journal's narrator, it is added, not proposed.
for spec in A.institution or []:
    nm, _, cls = spec.partition('=')
    forms = [x.strip() for x in nm.split('|') if x.strip()]
    if not any(cls in sc['named'] for sc in SCHEMAS.values()):
        raise SystemExit(f'--institution: no schema declares {cls}')
    hit = [e for e in entries if e['cls'] == cls and {norm(f) for f in forms} & {norm(e['name']), *map(norm, e['aliases'])}]
    if hit:
        continue
    df = sum(1 for t in ntext.values() if any(f' {norm(f)} ' in t for f in forms))
    entries.append({'name': forms[0], 'cls': cls, 'aliases': forms[1:], 'type': None, 'rel': [], 'obs': df,
                    'src': 'institution', 'domains': sorted(d for d, sc in SCHEMAS.items() if cls in sc['named'])})


def counted(rows, key):
    c = collections.defaultdict(set)
    for r in rows:
        if r.get(key):
            c[(r.get('class'), norm(r[key]))] |= set(map(str, r.get('notes') or []))
    return c


OCC = sorted({c for s in SCHEMAS.values() for c in s['occ']})
occ = counted([h for a in answers for h in a.get('happenings') or []], 'type')
types_out = {c: sorted(t for (cc, t), ns in occ.items() if cc == c and len(ns) >= A.min_df) for c in OCC}
out = {'entries': entries, 'narrator': None, 'kin': KIN, 'labels': {}, 'types': types_out}
A.out.write_text(json.dumps(out, ensure_ascii=False, indent=1))
(A.out.with_suffix('.all.json')).write_text(json.dumps(all_groups, ensure_ascii=False, indent=1))
if A.split:
    for d, sc in SCHEMAS.items():
        if not any(n[0] == d for n in notes):
            continue
        named = set(sc['named'])
        sub = dict(out, entries=[e for e in entries if e['cls'] in named],
                   types={c: v for c, v in types_out.items() if c in sc['occ']})
        A.out.with_name(f'{A.out.stem}.{d}.json').write_text(json.dumps(sub, ensure_ascii=False, indent=1))

df1 = sum(1 for e in all_groups if e['obs'] >= 1)
print(f'{len(batches)} calls | proposed things {len(items)} -> groups {len(groups)} -> df>=1 {df1}, '
      f'kept (df>={A.min_df}) {len(entries)} | dropped: wrong class for domain {sum(bad_class.values())}'
      f' | guards: things {guarded["name"]}, forms {guarded["forms"]}')
print('kept per class', dict(collections.Counter(e['cls'] for e in entries).most_common()))
print('happening types kept', {c: len(v) for c, v in types_out.items() if v})
