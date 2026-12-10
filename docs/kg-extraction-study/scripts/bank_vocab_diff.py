"""Compare two vocab files: class counts, entries only in one, and where named forms land."""
import json, sys, re, collections
a = json.load(open(sys.argv[1]))['entries']; b = json.load(open(sys.argv[2]))['entries']
def n(s): return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', str(s))).strip().casefold()
ka = {(e['cls'], n(e['name'])): e for e in a}; kb = {(e['cls'], n(e['name'])): e for e in b}
ca = collections.Counter(e['cls'] for e in a); cb = collections.Counter(e['cls'] for e in b)
print('class changes:', {c: (ca[c], cb[c]) for c in set(ca) | set(cb) if ca[c] != cb[c]})
print('only before:', sorted(k[1] for k in ka.keys() - kb.keys())[:50])
print('only after :', sorted(k[1] for k in kb.keys() - ka.keys())[:50])
for name in sys.argv[3:]:
    for e in b:
        if n(name) in {n(e['name']), *map(n, e['aliases'])}:
            print(f"  {name!r} -> {e['cls']} {e['name']!r} ({len(e['aliases'])} aliases): {e['aliases'][:8]}")
