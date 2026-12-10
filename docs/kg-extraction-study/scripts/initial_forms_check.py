"""Counts only: for each vocabulary, how many PERSON entries gain a first-name + initial form in the
closed-task loader, and in how many pilot notes such a form occurs. argv: vocab json files."""
import re, sys
from pathlib import Path
from artmind.experiments import closed_task as ct

SP = Path('/private/tmp/claude-501/s/449199334035/scratchpad')
vault = Path('/Users/surjitdas/artmind_vaults/brain01')
texts = [' ' + ct.norm((vault / l).read_text(encoding='utf-8')) + ' '
         for l in (SP / 'pilot/notes.txt').read_text().splitlines() if l]
for f in sys.argv[1:]:
    ct._vocab.cache_clear()
    v = ct._vocab(f)
    added = []
    for p in v['entries']:
        if p['cls'] == 'PERSON':
            base = {ct.norm(x) for x in [p['name'], *p['aliases']]}
            added += [d for d in p['forms'] - base if re.fullmatch(r'\w+ \w', d)]
    notes_hit = sum(1 for t in texts if any(f' {d} ' in t for d in added))
    uses = sum(t.count(f' {d} ') for t in texts for d in added)
    print(f'{Path(f).name}: person entries {sum(1 for p in v["entries"] if p["cls"] == "PERSON")}, '
          f'initial forms added {len(added)}, notes using one {notes_hit}, uses {uses}')
