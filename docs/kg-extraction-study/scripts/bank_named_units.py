"""Named clauses and named lists in banking chunks (public). Named clause: a numbered heading with a
title ('### 4.2 Escalation Matrix'), or a list item opening with a bold title ('1. **Title:** text').
Named list: a heading or a line ending in ':' directly followed by list items. Prints counts + examples."""
import collections, json, re
from pathlib import Path
KG = Path('/Users/surjitdas/artmind_vaults/kgx_bank_a/.artmind/data/kg')
NUM_HEAD = re.compile(r'^#+\s*(?:(?:Section|Clause|Part|Article|Schedule|Annex|Appendix)\s+)?\d+(?:\.\d+)*[.)]?\s+\S')
BOLD_ITEM = re.compile(r'^(?:\d+[.)]|[-*+]|[a-z][.)])\s+\*\*[^*]{2,80}?\*\*')
ITEM = re.compile(r'^(\d+[.)]|[-*+]|[a-z][.)])\s')
c, ex, sizes = collections.Counter(), collections.defaultdict(list), []
for d in KG.glob('banking*/*'):
    f = d / 'chunks.json'
    if not f.exists(): continue
    for ch in json.loads(f.read_text()):
        lines = [l.strip() for l in (ch.get('text') or '').splitlines() if l.strip()]
        for i, t in enumerate(lines):
            if t.startswith('#'):
                c['heading'] += 1
                if NUM_HEAD.match(t):
                    c['numbered_heading'] += 1
                    if len(ex['numbered_heading']) < 4: ex['numbered_heading'].append(t[:80])
            if BOLD_ITEM.match(t):
                c['bold_titled_item'] += 1
                if len(ex['bold_titled_item']) < 4: ex['bold_titled_item'].append(t[:80])
            if (t.startswith('#') or t.endswith(':')) and i + 1 < len(lines) and ITEM.match(lines[i + 1]):
                n = 0
                for l in lines[i + 1:]:
                    if ITEM.match(l): n += 1
                    else: break
                c['named_list'] += 1; sizes.append(n)
                if len(ex['named_list']) < 4: ex['named_list'].append(f'{t[:60]}  [{n} items]')
sizes.sort()
print(dict(c), 'list items in named lists:', sum(sizes), 'median size:', sizes[len(sizes)//2] if sizes else 0)
for k, v in ex.items(): print(k, *v, sep='\n   ')
