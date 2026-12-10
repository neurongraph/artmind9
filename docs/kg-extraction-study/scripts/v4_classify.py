"""V4 throwaway: classify structural units of sampled chunks, RUNS times each.
argv: corpus (banking|contracts) out.json ; env N (chunks, default 30), RUNS (2), WORKERS (6), SEED (7).
Run from the vault folder with env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1."""
import uuid, json, os, random, sys, time, glob
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import yaml
sys.path.insert(0, str(Path(__file__).parent))
from v4_units import split_units
from artmind.extraction import call_llm, parse_json_response
from utils.functions import load_env, resolve_llm_model

corpus, out = sys.argv[1], Path(sys.argv[2])
N, RUNS, WORKERS = int(os.environ.get('N', 30)), int(os.environ.get('RUNS', 2)), int(os.environ.get('WORKERS', 6))
rng = random.Random(int(os.environ.get('SEED', 7)))
model = resolve_llm_model(load_env())
RULE = ['POLICY_PROVISION', 'PROCESS_STEP', 'CONTROL_MEASURE', 'BUSINESS_RULE', 'METRIC_TARGET', 'RISK_METRIC',
        'COMPLIANCE_OBLIGATION', 'DECISION_POINT', 'ESCALATION_LEVEL', 'ELIGIBILITY_RULE']

if corpus == 'banking':
    V = Path('/Users/surjitdas/artmind_vaults/kgx_bank_a/.artmind')
    schemas, classes_by_dom = {}, {}
    for f in V.glob('domains/schemas/banking.*_schema.yaml'):
        s = yaml.safe_load(open(f)); d = s.get('name') or f.name.replace('_schema.yaml', '')
        cl = {c: v for c, v in (s.get('entity_types') or {}).items() if c in RULE}
        if cl: classes_by_dom[d] = cl
    per = {}
    for d in sorted(classes_by_dom):
        for cf in sorted(V.glob(f'data/kg/{d}/*/chunks.json')):
            for ch in json.load(open(cf)):
                per.setdefault(d, []).append((ch, cf.parent.name))
    picked = []
    doms = sorted(per)
    for d in doms:
        rng.shuffle(per[d])
    while len(picked) < N and any(per.values()):
        for d in doms:
            if per[d] and len(picked) < N:
                picked.append((d,) + per[d].pop())
else:
    V = Path('/Users/surjitdas/artmind_vaults/nbs_audit_2026/.artmind')
    s = yaml.safe_load(open(V / 'domains/schemas/contracts_schema.yaml'))
    classes_by_dom = {'contracts': {c: s['entity_types'][c] for c in ('TERM', 'CHARGE', 'DELIVERABLE', 'MILESTONE')}}
    files = sorted(V.glob('data/kg/contracts_vector/*/chunks.json'))
    rng.shuffle(files)
    picked = []
    for cf in files:
        chs = json.load(open(cf))
        if chs:
            picked.append(('contracts', rng.choice(chs), cf.parent.name))
        if len(picked) >= N:
            break


def class_block(cl):
    out = []
    for c, v in cl.items():
        props = '; '.join(f"{k} ({(p or {}).get('hint', '')})" if isinstance(p, dict) else k
                          for k, p in (v.get('properties') or {}).items())
        out.append(f"### {c}\n{(v.get('description') or '').strip()}\n"
                   f"types: {', '.join(v.get('type_examples') or [])}\nproperties: {props}")
    return '\n\n'.join(out)


def prompt_for(dom, ch, units):
    cl = classes_by_dom[dom]
    lines = [f"[{i}] ({u['shape']}{', member of [' + str(u['member_of'] + 1) + ']' if u['member_of'] is not None else ''}) {u['text']}"
             for i, u in enumerate(units, 1)]
    return f"""You classify the structural units of one chunk of a document. Code has already cut the chunk into
numbered units (headings with their section text, list items, named lists with their items, table rows,
bold-titled paragraphs). You do not name anything and you do not create or merge units.

For EVERY unit decide:
- "class": one of the classes below if the unit itself states an instance of that class; otherwise "none"
  (titles, metadata rows, background prose, examples, form fields and the like are "none").
- "type": for a classified unit, one value from that class's types list (exact spelling).
- "properties": for a classified unit, only that class's properties that the unit's own text states,
  copied or briefly paraphrased from it; leave out a property the text does not state.

Classes:
{class_block(cl)}

Document: {ch.get('name') or ''}  Section: {' > '.join(ch.get('header_path') or []) if isinstance(ch.get('header_path'), list) else ch.get('header_path') or ''}

Units:
{chr(10).join(lines)}

Answer with JSON only: {{"units": [{{"u": 1, "class": "none"}}, {{"u": 2, "class": "CLASS", "type": "...", "properties": {{...}}}}, ...]}}
with exactly one entry per unit, in order, u = the unit number."""


jobs = []
for dom, ch, folder in picked:
    units = split_units(ch.get('text'))
    jobs.append({'domain': dom, 'folder': folder, 'chunk_id': ch.get('id'), 'chars': len(ch.get('text') or ''),
                 'units': units, 'prompt': prompt_for(dom, ch, units) if units else None, 'runs': []})


def run(job, r):
    if not job['prompt']:
        return None
    t0 = time.time()
    try:
        txt = call_llm(model, job['prompt'] + f'\n\n(request {uuid.uuid4().hex})', call_type='v4_unit_classify', max_retries=2)
        err = None
    except Exception as e:  # noqa
        txt, err = '', repr(e)[:300]
    dt = time.time() - t0
    try:
        parsed = parse_json_response(txt) if txt else None
    except Exception as e:  # noqa
        parsed, err = None, f'parse: {e!r}'[:300]
    ans = {}
    if isinstance(parsed, dict):
        for a in parsed.get('units') or []:
            if isinstance(a, dict) and isinstance(a.get('u'), int):
                ans[a['u']] = a
    return {'run': r, 'secs': round(dt, 1), 'in_chars': len(job['prompt']), 'out_chars': len(txt),
            'truncated': type(txt).__name__ == 'TruncatedText', 'err': err, 'answers': ans}


tasks = [(j, r) for r in range(RUNS) for j in jobs]
with ThreadPoolExecutor(WORKERS) as ex:
    res = list(ex.map(lambda a: run(*a), tasks))
for (j, r), x in zip(tasks, res):
    if x:
        j['runs'].append(x)
for j in jobs:
    j.pop('prompt')
out.write_text(json.dumps({'model': model, 'corpus': corpus, 'jobs': jobs}, default=str))
print('model', model, 'chunks', len(jobs), 'units', sum(len(j['units']) for j in jobs))
