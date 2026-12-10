"""How each accepted link was supported: exact name, alias/kin, partial (containment), first person.
Partial links are the false-merge risk; prints up to N of them for inspection (stdout only)."""
import json, re, sys, collections


def norm(s):
    s = re.sub(r"[’']s\b", '', str(s or ''))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', s)).strip().casefold()


FIRST = {'i', 'me', 'my', 'mine', 'myself'}
d = json.load(open(sys.argv[1]))
show = int(sys.argv[2]) if len(sys.argv) > 2 else 0
kinds = collections.Counter()
partial = []
for cid, c in d['chunks'].items():
    for run in ('C1', 'C2'):
        r = c[run]
        cands = r['cand_names']
        for m in r['raw'].get('mentions') or []:
            mm = re.fullmatch(r'C(\d+)', str(m.get('link') or ''))
            if not mm or int(mm.group(1)) > len(cands):
                continue
            cls, name, src = cands[int(mm.group(1)) - 1]
            sn, nn = norm(m.get('text')), norm(name)
            if sn == nn:
                k = 'exact'
            elif src == 'narrator' and sn in FIRST:
                k = 'first_person'
            elif src == 'narrator':
                k = 'narrator_other'
            elif sn in nn or nn in sn:
                k = 'partial'
                partial.append((run, cid, m.get('text'), name, cls))
            else:
                k = 'alias_or_kin'
            kinds[k] += 1
print(dict(kinds))
for p in partial[:show]:
    print(p)
