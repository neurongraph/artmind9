"""V4 prompt-size stress (banking, public): merge units of several chunks of one domain into one call of
S units; check coverage, truncation, time and agreement with the per-chunk answers. argv: banking.json out.json
Run from the kgx_bank_a vault with env -u ANTHROPIC_BASE_URL."""
import collections, json, sys, time, uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import yaml
from artmind.extraction import call_llm, parse_json_response
from utils.functions import load_env, resolve_llm_model

model = resolve_llm_model(load_env())
d = json.load(open(sys.argv[1]))
V = Path('/Users/surjitdas/artmind_vaults/kgx_bank_a/.artmind')
RULE = {'POLICY_PROVISION', 'PROCESS_STEP', 'CONTROL_MEASURE', 'BUSINESS_RULE', 'METRIC_TARGET', 'RISK_METRIC',
        'COMPLIANCE_OBLIGATION', 'DECISION_POINT', 'ESCALATION_LEVEL', 'ELIGIBILITY_RULE'}
by_dom = collections.defaultdict(list)
for j in d['jobs']:
    by_dom[j['domain']].append(j)
dom = max(by_dom, key=lambda k: sum(len(j['units']) for j in by_dom[k]))
s = yaml.safe_load(open(V / f'domains/schemas/{dom}_schema.yaml'))
cl = {c: v for c, v in s['entity_types'].items() if c in RULE}
flat = []  # (unit, per-chunk answer run0, run1)
for j in by_dom[dom]:
    a = [{int(k): v for k, v in r['answers'].items()} for r in j['runs']]
    for i, u in enumerate(j['units'], 1):
        flat.append((u, [x.get(i) for x in a]))
print('domain', dom, 'units available', len(flat))


def block():
    out = []
    for c, v in cl.items():
        props = '; '.join(f"{k} ({(p or {}).get('hint', '')})" for k, p in (v.get('properties') or {}).items())
        out.append(f"### {c}\n{v.get('description', '').strip()}\ntypes: {', '.join(v.get('type_examples') or [])}\nproperties: {props}")
    return '\n\n'.join(out)


def prompt(units):
    lines = [f"[{i}] ({u['shape']}) {u['text']}" for i, u in enumerate(units, 1)]
    return f"""You classify the structural units of part of a document. Code has already cut it into numbered units
(headings with their section text, list items, named lists with their items, table rows, bold-titled paragraphs).
You do not name anything and you do not create or merge units.

For EVERY unit decide:
- "class": one of the classes below if the unit itself states an instance of that class; otherwise "none"
  (titles, metadata rows, background prose, examples, form fields and the like are "none").
- "type": for a classified unit, one value from that class's types list (exact spelling).
- "properties": for a classified unit, only that class's properties that the unit's own text states,
  copied or briefly paraphrased from it; leave out a property the text does not state.

Classes:
{block()}

Units:
{chr(10).join(lines)}

Answer with JSON only: {{"units": [{{"u": 1, "class": "none"}}, {{"u": 2, "class": "CLASS", "type": "...", "properties": {{...}}}}, ...]}}
with exactly one entry per unit, in order, u = the unit number."""


def run(S, rep):
    sub = flat[:S]
    p = prompt([u for u, _ in sub])
    t0 = time.time()
    try:
        txt = call_llm(model, p + f'\n\n(request {uuid.uuid4().hex})', call_type='v4_stress', max_retries=1, timeout=900); err = None
    except Exception as e:  # noqa
        txt, err = '', repr(e)[:200]
    dt = time.time() - t0
    ans = {}
    try:
        for a in (parse_json_response(txt) or {}).get('units') or []:
            if isinstance(a, dict) and isinstance(a.get('u'), int):
                ans[a['u']] = a
    except Exception as e:  # noqa
        err = f'parse {e!r}'[:200]
    c = lambda a: 'none' if not a or str(a.get('class') or 'none').lower() == 'none' else a['class']
    agree = [c(ans.get(i)) == c(ref[0]) for i, (_, ref) in enumerate(sub, 1) if i in ans and ref[0]]
    return {'S': S, 'rep': rep, 'secs': round(dt), 'in_chars': len(p), 'out_chars': len(txt),
            'truncated': type(txt).__name__ == 'TruncatedText', 'err': err, 'answered': len(ans),
            'last_u': max(ans) if ans else 0, 'agree_with_per_chunk_run1': round(sum(agree) / max(1, len(agree)), 3)}


sizes = [S for S in (100, 200, 400, 800) if S <= len(flat)]
with ThreadPoolExecutor(8) as ex:
    res = list(ex.map(lambda a: run(*a), [(S, r) for S in sizes for r in (0, 1)]))
for r in res:
    print(r)
Path(sys.argv[2]).write_text(json.dumps(res))
