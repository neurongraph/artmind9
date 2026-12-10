"""Occasion class counts in a vault's staging for the same N plan-heavy pilot notes prompt_fix_check.py picks (from arm B). Counts only.
argv: vault_dir_for_selection vault_dir_to_count N"""
import collections, json, re, sys
from pathlib import Path

sel, cnt, N = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
SP = Path('/private/tmp/claude-501/s/449199334035/scratchpad')
pilot = {Path(l).stem for l in (SP / 'pilot/notes.txt').read_text().splitlines() if l}
FUTURE = re.compile(r"\b(plan|planning|will|tomorrow|next week|next month|going to|intend|want to|need to|decided)\b", re.I)
OCC = ('EVENT', 'ACTIVITY', 'PLAN', 'STATE_CHANGE')
rows = []
for p in sorted((sel / '.artmind/data/kg/personal_journal').iterdir()):
    if p.is_dir() and p.name.split('~')[0] in pilot and (p / 'chunks.json').exists():
        text = ' '.join(c.get('text') or '' for c in json.loads((p / 'chunks.json').read_text()))
        rows.append((len(FUTURE.findall(text)), p))
stems = [p.name.split('~')[0] for _n, p in sorted(rows, key=lambda x: (-x[0], x[1].name))[:N]]
c = collections.Counter()
for p in (cnt / '.artmind/data/kg/personal_journal').iterdir():
    if p.is_dir() and p.name.split('~')[0] in stems and (p / 'observations.json').exists():
        for o in json.loads((p / 'observations.json').read_text()):
            if o.get('entity_class') in OCC:
                c[o['entity_class']] += 1
print({k: c[k] for k in OCC})
