"""PRIVATE (nbs_audit_2026): counts only. Find likely version pairs (same file name once version/date
tokens are removed), then for each pair compare numbered clauses (number + title of numbered headings):
same number & same title, same number & changed title, title moved to another number, only in one."""
import collections, json, re, sqlite3, sys
from pathlib import Path
V = Path('/Users/surjitdas/artmind_vaults/nbs_audit_2026/.artmind/data')
KG = V / 'kg/contracts_vector'
HEAD = re.compile(r'^#+\s*(?:(?:Section|Clause|Part|Article|Schedule|Annex|Appendix|Paragraph)\s+)?(\d+(?:\.\d+)*)[.)]?\s+(.+)$')
VER = re.compile(r'(?i)(\bv(?:er(?:sion)?)?[\s_.-]*\d+(?:[._]\d+)*\b|\b(?:draft|final|signed|executed|clean|redline|copy)\b|\b20\d\d[-_.]?\d\d(?:[-_.]?\d\d)?\b|\(\d+\)|\b\d{6,8}\b)')


def norm_title(t):
    return re.sub(r'[^a-z ]', '', re.sub(r'\*+', '', t).casefold()).strip()


def family(path):
    stem = Path(path).stem
    s = VER.sub(' ', stem)
    return re.sub(r'[^a-z0-9]+', ' ', s.casefold()).strip()


db = sqlite3.connect(V / 'document_registry.db')
docs = db.execute("select artmind_id, path from documents where domain='contracts_vector'").fetchall()
fam = collections.defaultdict(list)
for i, p in docs:
    fam[family(p)].append((i, p))
pairs = [v for v in fam.values() if len(v) > 1]
print('documents', len(docs), 'families with >1 document', len(pairs), 'documents in them', sum(len(v) for v in pairs))

folder_of = {}
for d in KG.glob('*'):
    f = d / 'chunks.json'
    if f.exists():
        ch = json.loads(f.read_text())
        if ch:
            folder_of[ch[0].get('doc_id')] = f


def clauses(doc_id):
    f = folder_of.get(doc_id)
    if not f:
        return None
    out = {}
    for ch in json.loads(f.read_text()):
        for l in (ch.get('text') or '').splitlines():
            m = HEAD.match(l.strip())
            if m:
                out.setdefault(m.group(1), norm_title(m.group(2)))
    return out


tot = collections.Counter()
compared = 0
for v in pairs:
    cs = [(i, clauses(i)) for i, _ in v]
    cs = [(i, c) for i, c in cs if c]
    for (a, ca), (b, cb) in zip(cs, cs[1:]):
        if len(ca) < 5 or len(cb) < 5:
            continue
        compared += 1
        ta = {t: n for n, t in ca.items()}
        for n, t in cb.items():
            if n in ca and ca[n] == t:
                tot['same_number_same_title'] += 1
            elif n in ca:
                tot['moved' if t in ta else 'same_number_new_title'] += 1
            elif t in ta:
                tot['title_moved_number'] += 1
            else:
                tot['new_clause'] += 1
        tot['dropped'] += sum(1 for n in ca if n not in cb and ca[n] not in {t for t in cb.values()})
print('pairs compared (>=5 numbered clauses each)', compared, dict(tot))
