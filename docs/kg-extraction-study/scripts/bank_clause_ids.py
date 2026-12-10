"""How many structural units (list items, table rows, headings) carry an explicit identifier code,
e.g. CTL-017, KRI-03, R4.2, 'Control C1'? Banking is public; prints counts and examples."""
import collections, json, re
from pathlib import Path
KG = Path('/Users/surjitdas/artmind_vaults/kgx_bank_a/.artmind/data/kg')
CODE = re.compile(r'\b(?:[A-Z]{2,6}-){1,2}[A-Z]{0,4}\d{1,4}[a-z]?\b|\b(?:Control|Rule|Step|KRI|KPI|Req(?:uirement)?)\s+[A-Z]?\d+(?:\.\d+)*\b')
DOCREF = re.compile(r'\b[A-Z]{2,5}-(?:POL|SOP|STD|PRC|GDL|FRM|PROC)-\d{2,4}\b')
cnt, ex, docs = collections.Counter(), collections.defaultdict(list), collections.Counter()
for d in KG.glob('banking*/*'):
    f = d / 'chunks.json'
    if not f.exists(): continue
    for c in json.loads(f.read_text()):
        for line in (c.get('text') or '').splitlines():
            t = line.strip()
            if t.startswith('#'): k = 'heading'
            elif t.startswith('|') and not re.match(r'^\|[\s\-:|]+\|$', t): k = 'table_row'
            elif re.match(r'^(\d+[.)]|[-*+]|[a-z][.)])\s', t): k = 'list_item'
            else: continue
            cnt[k] += 1
            codes = [m for m in CODE.findall(t) if not DOCREF.fullmatch(m)]
            if codes:
                cnt[k + '_with_id'] += 1; docs[c.get('doc_id')] += 1
                if len(ex[k]) < 5: ex[k].append(t[:110])
print(dict(cnt)); print('documents with any coded unit:', len(docs))
for k, v in ex.items(): print(k, *v, sep='\n   ')
