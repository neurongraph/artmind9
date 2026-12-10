"""PRIVATE (nbs_audit_2026): counts only. How often contract text cites a clause by number
('Clause 12.3', 'paragraph 4.2 of Schedule 2', 'Section 7'), and how many documents do it; also how
many documents look like amendments / change notes / variations (by file name)."""
import collections, json, re, sqlite3
from pathlib import Path
V = Path('/Users/surjitdas/artmind_vaults/nbs_audit_2026/.artmind/data')
REF = re.compile(r'\b(?:clause|section|paragraph|article)s?\s+\d+(?:\.\d+)*', re.I)
SCHED = re.compile(r'\b(?:schedule|annex|appendix|exhibit)\s+[A-Z0-9]+\b', re.I)
KIND = re.compile(r'(?i)(amend|variation|change[\s_-]*(?:note|request|control)|ccn|addendum|side[\s_-]*letter|novation)')
db = sqlite3.connect(V / 'document_registry.db')
paths = [p for (p,) in db.execute("select path from documents where domain='contracts_vector'")]
print('documents', len(paths), 'amendment-like by name', sum(1 for p in paths if KIND.search(Path(p).stem)))
c = collections.Counter(); docs_ref = set(); docs_sched = set()
for d in (V / 'kg/contracts_vector').glob('*'):
    f = d / 'chunks.json'
    if not f.exists():
        continue
    for ch in json.loads(f.read_text()):
        t = ch.get('text') or ''
        n, m = len(REF.findall(t)), len(SCHED.findall(t))
        c['clause_refs'] += n; c['schedule_refs'] += m
        if n: docs_ref.add(d.name)
        if m: docs_sched.add(d.name)
print(dict(c), 'documents citing clauses', len(docs_ref), 'citing schedules', len(docs_sched))
