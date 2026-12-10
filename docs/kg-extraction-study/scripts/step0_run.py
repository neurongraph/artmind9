"""Step 0: extract the same chunks three times -- A1, A2 (current meta) and B (lean
meta) -- with reviews.reextract.extract_chunk, today's splitter, no vocabulary and
no document context. Run with ARTMIND_HOME / ARTMIND_DATA_DIR pointing at a scratch
run folder, so nothing is written to the source vault. Saves raw results to JSON."""
import json, re, sys, time, yaml
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from artmind.ingest import _split_markdown, _parse_md_frontmatter
from artmind.reviews.reextract import extract_chunk
from utils.functions import load_env, resolve_llm_model

vault, which, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
home = out.parent
lean = yaml.safe_load(open(home / 'lean_meta.yaml', encoding='utf-8'))
model = resolve_llm_model(load_env())

chunks = []  # (chunk_id, domain, text, anchor)
if which == 'brain01':
    schema = yaml.safe_load(open(home / 'home/domains/schemas/personal_journal_schema.yaml'))
    qd = json.load(open('/private/tmp/claude-501/s/449199334035/scratchpad/brain01_qdates.json'))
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
            chunks.append((f'{d}#{n}', c['text'], d))
else:
    schemas = home / 'home/domains/schemas'
    docs = {
        'sop_procedures/sop_change_of_address.md': 'banking.sop_guides',
        'policies/policy_complaints_v3.md': 'banking.policy',
        'products/smartsaver_terms_conditions.md': 'banking.products',
        'reference/incident_response_plan.md': 'banking.risk_governance',
    }
    for rel, dom in docs.items():
        _, body = _parse_md_frontmatter((vault / rel).read_text(encoding='utf-8'))
        for n, c in enumerate(_split_markdown(body, 7500), 1):
            chunks.append((f'{rel}#{n}', c['text'], None, dom))
    chunks = chunks[:8]


def schema_for(item):
    if which == 'brain01':
        return schema
    return yaml.safe_load(open(home / f'home/domains/schemas/{item[3]}_schema.yaml'))


def run(item, arm):
    meta = lean if arm == 'B' else None
    t0 = time.monotonic()
    res = extract_chunk(item[1], schema_for(item), model=model, meta=meta, anchor_date=item[2])
    res['seconds'] = round(time.monotonic() - t0, 1)
    res['out_chars'] = len(json.dumps(res['entities'], ensure_ascii=False)) + len(json.dumps(res['relationships'], ensure_ascii=False))
    return res


jobs = [(item, arm) for item in chunks for arm in ('A1', 'A2', 'B')]
import os
with ThreadPoolExecutor(max_workers=int(os.environ.get('STEP0_WORKERS', '6'))) as pool:
    results = list(pool.map(lambda j: run(*j), jobs))
data = {'model': model, 'chunks': {}}
for (item, arm), res in zip(jobs, results):
    entry = data['chunks'].setdefault(item[0], {'text_chars': len(item[1])})
    entry[arm] = res
out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
print('chunks', len(chunks), 'model', model, 'saved', out)
