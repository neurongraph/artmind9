"""PRIVATE corpus (nbs_audit_2026): counts only, no text. Named-clause and named-list shapes in
contract chunks. argv[1] = kg domain dir."""
import collections, json, re, sys
from pathlib import Path
D = Path(sys.argv[1])
SHAPES = {
    'heading_numbered': re.compile(r'^#+\s*(?:(?:Section|Clause|Part|Article|Schedule|Annex|Appendix|Paragraph)\s+)?\d+(?:\.\d+)*[.)]?\s+\S'),
    'heading_named_part': re.compile(r'^#+\s*(?:Schedule|Annex|Appendix|Part|Exhibit|Attachment)\s+[A-Z0-9]+', re.I),
    'heading_other': re.compile(r'^#+\s'),
    'plain_numbered_clause': re.compile(r'^\d+(?:\.\d+){1,3}\.?\s+\S'),
    'plain_numbered_title': re.compile(r'^\d+(?:\.\d+)*\.?\s+[A-Z][A-Za-z ,&/-]{2,60}\.?$'),
    'bold_titled_item': re.compile(r'^(?:\d+(?:\.\d+)*[.)]?|[-*+]|\([a-z0-9]+\)|[a-z][.)])\s+\*\*[^*]{2,80}?\*\*'),
    'bold_title_para': re.compile(r'^\*\*[^*]{2,80}?\*\*'),
    'table_row': re.compile(r'^\|(?![\s\-:|]+\|$)'),
}
ITEM = re.compile(r'^(\d+(?:\.\d+)*[.)]?|[-*+]|\([a-z0-9]+\)|[a-z][.)])\s')
c = collections.Counter(); sizes = []; docs = set(); depth = collections.Counter()
for d in D.glob('*'):
    f = d / 'chunks.json'
    if not f.exists():
        continue
    docs.add(d.name)
    for ch in json.loads(f.read_text()):
        lines = [l.strip() for l in (ch.get('text') or '').splitlines() if l.strip()]
        for i, t in enumerate(lines):
            for k, rx in SHAPES.items():
                if rx.match(t):
                    c[k] += 1
                    if k == 'plain_numbered_clause':
                        depth[t.split()[0].rstrip('.').count('.') + 1] += 1
                    if k.startswith('heading'):
                        break
            if (t.startswith('#') or t.endswith(':')) and i + 1 < len(lines) and ITEM.match(lines[i + 1]):
                n = 0
                for l in lines[i + 1:]:
                    if ITEM.match(l):
                        n += 1
                    else:
                        break
                c['named_list'] += 1
                sizes.append(n)
sizes.sort()
print('documents', len(docs), dict(c))
print('numbered clause depth (1=12, 2=12.3, ...):', dict(sorted(depth.items())))
print('named-list items', sum(sizes), 'median', sizes[len(sizes) // 2] if sizes else 0)
