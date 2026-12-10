"""Closed-task extraction (note 05) on the step-0 chunks. One LLM call per chunk: mentions
linked to supplied candidates or NEW, facts with declared predicates, occasion tags with a type
from the schema's list. Validated in code. Run under the scratch ARTMIND_HOME (as step 0).

argv: corpus (brain01|banking) arm (graph|vocab) out.json ; env RUNS (default 2), STEP0_WORKERS.
"""
import csv, json, os, re, sys, time, glob
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import yaml

from artmind.ingest import _split_markdown, _parse_md_frontmatter
from artmind.extraction import call_llm, parse_json_response
from artmind.schema_validate import class_identity
from artmind.prompt_builder import relationship_pairs
from utils.functions import load_env, resolve_llm_model

S = Path('/private/tmp/claude-501/s/449199334035/scratchpad')
corpus, arm, out = sys.argv[1], sys.argv[2], Path(sys.argv[3])
RUNS = int(os.environ.get('RUNS', '2'))
model = resolve_llm_model(load_env())
FIRST = {'i', 'me', 'my', 'mine', 'myself'}
PRONOUNS = FIRST | {'we', 'us', 'our', 'he', 'him', 'his', 'she', 'her', 'hers', 'they', 'them', 'their', 'it', 'its'}
KIN = yaml.safe_load(open('artmind/insights/aliases.yaml'))
KIN_OF = {w: set(g) for g in KIN for w in g}
CAP = 60


def norm(s):
    s = re.sub(r"[’']s\b", '', str(s or ''))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', s)).strip().casefold()


# ---------- chunks (same selection as step0_run.py) ----------
chunks = []  # (chunk_id, text, anchor, domain, doc_ref)
if corpus == 'brain01':
    vault = Path('/Users/surjitdas/artmind_vaults/brain01')
    qd = json.load(open(S / 'brain01_qdates.json'))
    notes = {p.stem: p for p in vault.glob('02. Journal/**/*.md')}
    picked = []
    for i in range(10):
        for q in ('Q04', 'Q14', 'Q03', 'Q10'):
            dates = qd.get(q, [])
            if i < len(dates) and dates[i] in notes and dates[i] not in picked and len(picked) < 10:
                picked.append(dates[i])
    for d in picked:
        _, body = _parse_md_frontmatter(notes[d].read_text(encoding='utf-8'))
        for n, c in enumerate(_split_markdown(body, 7500), 1):
            chunks.append((f'{d}#{n}', c['text'], d, 'personal_journal', d))
    home = S / 'step0/brain01'
else:
    vault = Path('/Users/surjitdas/artmind_vaults/banking_corpus')
    docs = {'sop_procedures/sop_change_of_address.md': 'banking.sop_guides',
            'policies/policy_complaints_v3.md': 'banking.policy',
            'products/smartsaver_terms_conditions.md': 'banking.products',
            'reference/incident_response_plan.md': 'banking.risk_governance'}
    for rel, dom in docs.items():
        _, body = _parse_md_frontmatter((vault / rel).read_text(encoding='utf-8'))
        for n, c in enumerate(_split_markdown(body, 7500), 1):
            chunks.append((f'{rel}#{n}', c['text'], None, dom, rel))
    chunks = chunks[:8]
    home = S / 'step0/banking_corpus'
schemas = {}
for item in chunks:
    if item[3] not in schemas:
        schemas[item[3]] = yaml.safe_load(open(home / f'home/domains/schemas/{item[3]}_schema.yaml'))

# ---------- candidate pool ----------
narrator = None
if corpus == 'brain01':
    plan = yaml.safe_load(open(vault / '.artmind/domains/plan/personal_journal.yaml'))
    n = plan.get('narrator') or {}
    if n:
        narrator = {'name': n['name'], 'cls': n['entity_class'], 'aliases': n.get('aliases') or [],
                    'type': 'self', 'rel': ['self'], 'docs': [], 'obs': 10**6, 'src': 'narrator'}
pool = []
CATEGORY = {c for sc in schemas.values() for c in (sc.get('entity_types') or {}) if class_identity(sc, c) == 'category'}
graph_rows = json.load(open(home / 'pool_graph.json'))['entities']
# Category classes (EMOTION) are labels, not spans: one label list per class, from names in >= 2 documents.
labels = {}
for e in sorted(graph_rows, key=lambda e: -e['obs']):
    if e['cls'] in CATEGORY and len(e['docs']) >= 2:
        labels.setdefault(e['cls'], [])
        if len(labels[e['cls']]) < 80:
            labels[e['cls']].append(e)
if arm == 'graph':
    for e in graph_rows:
        if e['cls'] in CATEGORY:
            continue
        pool.append({'name': e['name'], 'cls': e['cls'], 'aliases': e['aliases'][:3], 'type': e.get('type'),
                     'rel': e.get('rel') or [], 'docs': e['docs'], 'obs': e['obs'], 'src': 'graph'})
else:  # vocab: the reviewed identity seed (my_life, same journal corpus); vocab2 widens it below
    seed = '/Users/surjitdas/artmind_vaults/my_life/.artmind/data/structured_text/personal_journal/identity_seed.csv'
    for r in csv.DictReader(open(seed, encoding='utf-8')):
        if r['include'] != 'y':
            continue
        al = [a.strip() for a in (r['aliases'] or '').split('|') if a.strip()]
        try:
            obs = int(float(r['notes_count']))
        except ValueError:
            obs = 0
        pool.append({'name': r['canonical_name'], 'cls': r['class'], 'aliases': al[:3], 'type': r['type'] or None,
                     'rel': [r['relation_to_narrator']] if r['relation_to_narrator'].strip() else [],
                     'docs': [], 'obs': obs, 'src': 'vocab'})
if arm == 'vocab2':
    # Proxy for a proposal pass: names in >= 2 documents (graph), not a single dictionary word
    # (generic nouns), not already in the seed.
    words = {w.strip().casefold() for w in open('/usr/share/dict/words')}
    seed_forms = {norm(x) for p in pool for x in [p['name'], *p['aliases']]}
    added = 0
    for e in graph_rows:
        if e['cls'] in CATEGORY or len(e['docs']) < 2:
            continue
        toks = norm(e['name']).split()
        if len(toks) == 1 and toks[0] in words:
            continue
        if {norm(x) for x in [e['name'], *e['aliases']]} & seed_forms:
            continue
        pool.append({'name': e['name'], 'cls': e['cls'], 'aliases': e['aliases'][:3], 'type': e.get('type'),
                     'rel': e.get('rel') or [], 'docs': e['docs'], 'obs': e['obs'], 'src': 'vocab+'})
        added += 1
    print('vocab2: seed widened by', added, 'graph names', file=sys.stderr)
for p in pool + ([narrator] if narrator else []):
    p['forms'] = {f for f in (norm(x) for x in [p['name'], *p['aliases']]) if len(f) >= 3}


def own_only(p, doc_ref):
    """Leave-one-document-out: an entity seen only in this document is not offered."""
    return p['docs'] and all(doc_ref in d for d in p['docs'])


def candidates(text, doc_ref):
    t = ' ' + norm(text) + ' '
    words = set(t.split())
    hit = []
    for p in pool:
        if own_only(p, doc_ref):
            continue
        if any(f' {f} ' in t for f in p['forms']):
            hit.append((0, -p['obs'], p))
    kin_here = {w for w in words if w in KIN_OF}
    for w in kin_here:
        group = KIN_OF[w]
        for p in pool:
            if own_only(p, doc_ref):
                continue
            if any(norm(x) in group for x in [*p['rel'], *p['aliases'], p.get('type') or '']):
                hit.append((1, -p['obs'], p))
    seen, out = set(), []
    if narrator:
        out.append(narrator); seen.add((narrator['cls'], norm(narrator['name'])))
    for _r, _o, p in sorted(hit, key=lambda x: (x[0], x[1])):
        k = (p['cls'], norm(p['name']))
        if k not in seen:
            seen.add(k); out.append(p)
    return out[:CAP], len(out) > CAP


# ---------- prompt ----------
def render(item, cands):
    schema = schemas[item[3]]
    types = schema.get('entity_types') or {}
    link_cls = [c for c in types if class_identity(schema, c) == 'name']
    cat_lists = {c: [e['name'] for e in labels.get(c, []) if not own_only(e, item[4])]
                 for c in types if c in CATEGORY}
    cat = '\n'.join(f"  {c}: {', '.join(v)}" for c, v in cat_lists.items())
    occ_cls = [c for c in types if class_identity(schema, c) == 'occasion']
    cl = '\n'.join(f"  {c}: {(types[c].get('description') or '')[:110]}" for c in link_cls)
    oc = '\n'.join(f"  {c}: types = {', '.join(map(str, types[c].get('type_examples') or []))}" for c in occ_cls)
    cand = []
    for i, p in enumerate(cands, 1):
        bits = [f"C{i} {p['cls']} {p['name']}"]
        if p['aliases']:
            bits.append('also: ' + ' | '.join(p['aliases']))
        if p.get('type'):
            bits.append(f"type: {p['type']}")
        if p['rel']:
            bits.append(f"relation to narrator: {p['rel'][0]}")
        if p['src'] == 'narrator':
            bits.append('[NARRATOR: the writer; "I", "me", "my" refer to this person]')
        cand.append('  ' + '  '.join(bits))
    pairs = relationship_pairs(types)
    pr = '\n'.join(f'  {a} -> {b}: {", ".join(r)}' for a, b, r in pairs)
    return f"""You link mentions in a text to a fixed list of known entities. Do not invent names.

ENTITY CLASSES (mentions of these only):
{cl}

KNOWN ENTITIES (link to these by id):
{chr(10).join(cand) or '  (none)'}

PREDICATES (subject class -> object class: allowed predicates; use only these):
{pr}

{('OCCASION CLASSES (happenings; give each a type from its list):' + chr(10) + oc) if occ_cls else ''}

{('LABEL CLASSES (states the text expresses or clearly implies; pick labels only from these lists, no span needed):' + chr(10) + cat) if cat_lists else ''}

TEXT:
<<<
{item[1]}
>>>

Rules:
- A mention is a span copied exactly from TEXT that refers to a person, place, organisation or other entity of the classes above.
- Link a mention to a known entity id when it refers to it (name, alias, nickname, kinship word, or "I/me/my" for the narrator). Otherwise "NEW" with a class; a NEW mention must be a proper name or a specific named thing, not a pronoun or a generic noun.
- One entry per distinct entity per chunk (use the first mention).
- If a short name (e.g. a first name) fits more than one known entity, choose by context; if the text does not settle it, use "NEW".
- A fact links two mentions with one allowed predicate, only when the text states it.
{'- An occasion is a happening in the text: class, type from its list, date as written (or omit), participants and place as mention numbers.' if occ_cls else ''}

Return JSON only:
{{"mentions": [{{"m": 1, "text": "<exact span>", "link": "C3"}}, {{"m": 2, "text": "<exact span>", "link": "NEW", "class": "<CLASS>"}}],
 "facts": [{{"subj": 1, "pred": "<predicate>", "obj": 2}}]{', "occasions": [{"class": "<CLASS>", "type": "<type>", "date": "<as written>", "who": [1], "where": 2}]' if occ_cls else ''}{', "labels": [{"class": "<CLASS>", "label": "<from its list>"}]' if cat_lists else ''}}}"""


# ---------- validation ----------
def validate(item, cands, raw):
    schema = schemas[item[3]]
    types = schema.get('entity_types') or {}
    text_n = ' ' + norm(item[1]) + ' '
    allowed = {}
    for a, b, rels in relationship_pairs(types):
        allowed.setdefault((a, b), set()).update(rels); allowed.setdefault((b, a), set()).update(rels)
    stats = {k: 0 for k in ('span_bad', 'id_bad', 'class_bad', 'weak_link', 'pronoun_new', 'pred_bad', 'fact_ref_bad',
                            'occ_type_bad', 'occ_class_bad')}
    ments, keys = {}, {}
    for m in (raw.get('mentions') or []):
        span = str(m.get('text') or '')
        sn = norm(span)
        if not sn or f' {sn} ' not in text_n:
            stats['span_bad'] += 1; continue
        link = str(m.get('link') or '').strip()
        if link.upper() != 'NEW':
            mm = re.fullmatch(r'C(\d+)', link)
            if not mm or not (1 <= int(mm.group(1)) <= len(cands)):
                stats['id_bad'] += 1; continue
            p = cands[int(mm.group(1)) - 1]
            support = (sn in p['forms'] or any(sn in f or f in sn for f in p['forms'])
                       or (p['src'] == 'narrator' and sn in FIRST)
                       or (sn in KIN_OF and any(norm(x) in KIN_OF[sn] for x in [*p['rel'], *p['aliases'], p.get('type') or ''])))
            if support:
                ments[m.get('m')] = (p['cls'], ('L', p['cls'], norm(p['name'])), p['src'])
                continue
            stats['weak_link'] += 1
            cls = p['cls']
        else:
            cls = str(m.get('class') or '').upper()
        if cls not in types or class_identity(schema, cls) == 'occasion':
            stats['class_bad'] += 1; continue
        if sn in PRONOUNS:
            stats['pronoun_new'] += 1; continue
        ments[m.get('m')] = (cls, ('N', cls, sn), 'new')
    facts = set()
    for f in (raw.get('facts') or []):
        a, b = ments.get(f.get('subj')), ments.get(f.get('obj'))
        if not a or not b:
            stats['fact_ref_bad'] += 1; continue
        pred = str(f.get('pred') or '')
        if pred not in allowed.get((a[0], b[0]), set()):
            stats['pred_bad'] += 1; continue
        facts.add((a[1], pred, b[1]))
    occs = set()
    for o in (raw.get('occasions') or []):
        c = str(o.get('class') or '').upper()
        if c not in types or class_identity(schema, c) != 'occasion':
            stats['occ_class_bad'] += 1; continue
        t = norm(o.get('type'))
        if t not in {norm(x) for x in (types[c].get('type_examples') or [])}:
            stats['occ_type_bad'] += 1; continue
        occs.add((c, t, norm(o.get('date'))))
    tags = set()
    offered = {c: {norm(e['name']) for e in labels.get(c, []) if not own_only(e, item[4])} for c in CATEGORY}
    for t in (raw.get('labels') or []):
        c, lab = str(t.get('class') or '').upper(), norm(t.get('label'))
        if lab in offered.get(c, set()):
            tags.add((c, lab))
        else:
            stats['label_bad'] = stats.get('label_bad', 0) + 1
    ents = {v[1] for v in ments.values()}
    src = {}
    for v in ments.values():
        src[v[2]] = src.get(v[2], 0) + 1
    return {'entities': sorted(map(list, ents)), 'facts': sorted([list(x) for x in facts], key=str),
            'occasions': sorted(map(list, occs)), 'labels': sorted(map(list, tags)), 'stats': stats, 'link_src': src,
            'mentions_raw': len(raw.get('mentions') or [])}


def run(item, r):
    cands, cut = candidates(item[1], item[4])
    prompt = render(item, cands)
    t0 = time.monotonic()
    err, raw, txt = None, {}, ''
    for attempt in range(2):
        try:
            txt = call_llm(model, prompt)
            raw = parse_json_response(txt) or {}
            if isinstance(raw, dict):
                break
            raw = {}
        except Exception as e:
            err = f'{type(e).__name__}: {str(e)[:120]}'
    res = validate(item, cands, raw)
    res.update(seconds=round(time.monotonic() - t0, 1), prompt_chars=len(prompt), out_chars=len(txt or ''),
               candidates=len(cands), cand_cut=cut, error=err if not raw else None, raw=raw,
               cand_names=[[c['cls'], c['name'], c['src']] for c in cands])
    return res


if __name__ == '__main__':
    only = os.environ.get('ONLY')
    todo = [c for c in chunks if not only or c[0] == only]
    jobs = [(item, r) for item in todo for r in range(1, RUNS + 1)]
    with ThreadPoolExecutor(max_workers=int(os.environ.get('STEP0_WORKERS', '6'))) as pool_x:
        results = list(pool_x.map(lambda j: run(*j), jobs))
    data = {'model': model, 'corpus': corpus, 'arm': arm, 'chunks': {}}
    for (item, r), res in zip(jobs, results):
        data['chunks'].setdefault(item[0], {'text_chars': len(item[1])})[f'C{r}'] = res
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    print('chunks', len(todo), 'runs', RUNS, 'model', model, 'saved', out)
