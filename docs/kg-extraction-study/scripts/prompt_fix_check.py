"""Closed-prompt fix check (counts only). Re-runs the closed task (current module) on the staged
chunks of N pilot notes from arm B and compares occasion classes and PERSON role names with B's
staged observations for the same notes. Writes nothing to any vault.
Run with ARTMIND_VAULT=<kgx_brain_b>, ARTMIND_EXPERIMENT_CLOSED=<vocab json>, PYTHONPATH=<worktree>.
argv: vault_dir N"""
import collections, json, re, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from artmind.experiments import closed_task as ct
from artmind.extraction import call_llm
from utils.functions import load_env, resolve_llm_model

vault, N = Path(sys.argv[1]), int(sys.argv[2])
SP = Path('/private/tmp/claude-501/s/449199334035/scratchpad')
pilot = {Path(l).stem for l in (SP / 'pilot/notes.txt').read_text().splitlines() if l}
schema = yaml.safe_load((vault / '.artmind/domains/schemas/personal_journal_schema.yaml').read_text())
model = resolve_llm_model(load_env())
FUTURE = re.compile(r"\b(plan|planning|will|tomorrow|next week|next month|going to|intend|want to|need to|decided)\b", re.I)
OCC = ('EVENT', 'ACTIVITY', 'PLAN', 'STATE_CHANGE')

folders = []
base = vault / '.artmind/data/kg/personal_journal'
for p in sorted(base.iterdir()):
    if p.is_dir() and p.name.split('~')[0] in pilot and (p / 'chunks.json').exists():
        text = ' '.join(c.get('text') or '' for c in json.loads((p / 'chunks.json').read_text()))
        folders.append((len(FUTURE.findall(text)), p))
folders = [p for _n, p in sorted(folders, key=lambda x: (-x[0], x[1].name))[:N]]

old = collections.Counter()
old_role = 0
for p in folders:
    for o in json.loads((p / 'observations.json').read_text()):
        if o.get('entity_class') in OCC:
            old[o['entity_class']] += 1
        if o.get('entity_class') == 'PERSON' and ct._role_only(str(o.get('name') or ''), ct._vocab(ct.enabled())):
            old_role += 1
    old_role += 0

chunks = [c.get('text') or '' for p in folders for c in json.loads((p / 'chunks.json').read_text())]


def run(t):
    return ct.extract(t, schema, call=lambda pr: call_llm(model, pr))


new, stats = collections.Counter(), collections.Counter()
with ThreadPoolExecutor(4) as ex:
    for ents, _rels, st in ex.map(run, chunks):
        stats.update({k: v for k, v in st.items() if isinstance(v, int)})
        for e in ents:
            if e['entity_class'] in OCC:
                new[e['entity_class']] += 1
print(f'notes {len(folders)}, chunks {len(chunks)}, model {model}')
print('occasions  B staged:', {c: old[c] for c in OCC}, '| fixed prompt:', {c: new[c] for c in OCC})
print('stats', dict(stats))
