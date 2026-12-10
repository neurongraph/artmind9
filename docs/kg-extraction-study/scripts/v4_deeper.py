"""V4 deeper breakdown (counts only). argv: results.json schema-source (banking|contracts)"""
import collections, json, re, sys, glob
from pathlib import Path
import yaml

d = json.load(open(sys.argv[1]))
if sys.argv[2] == 'banking':
    types = {}
    for f in glob.glob('/Users/surjitdas/artmind_vaults/kgx_bank_a/.artmind/domains/schemas/banking.*_schema.yaml'):
        for c, v in (yaml.safe_load(open(f)).get('entity_types') or {}).items():
            types[c] = set(v.get('type_examples') or [])
else:
    s = yaml.safe_load(open('/Users/surjitdas/artmind_vaults/nbs_audit_2026/.artmind/domains/schemas/contracts_schema.yaml'))
    types = {c: set(v.get('type_examples') or []) for c, v in s['entity_types'].items()}


def cls(a):
    c = (a or {}).get('class') or 'none'
    return 'none' if str(c).lower() == 'none' else str(c)


def norm(s):
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s%£$.]', ' ', str(s or '').casefold())).strip(' .')


def toks(s):
    return set(norm(s).split())


flip_cls, valid_type, type_dis, key_stats, fuzzy = collections.Counter(), [0, 0], collections.Counter(), collections.defaultdict(lambda: [0, 0, 0]), [0, 0]
per_chunk = []
lists = [0, 0, 0]  # classified lists, members, members same class as list
member_cls_when_list_none = [0, 0]
for j in d['jobs']:
    a, b = ({int(k): v for k, v in r['answers'].items()} for r in j['runs'][:2])
    dis = 0
    for i, u in enumerate(j['units'], 1):
        ca, cb = cls(a.get(i)), cls(b.get(i))
        for x, c in ((a.get(i), ca), (b.get(i), cb)):
            if c != 'none':
                valid_type[0] += 1
                valid_type[1] += (x or {}).get('type') in types.get(c, set())
        if ca != cb:
            dis += 1
            flip_cls[(u['shape'], ca if ca != 'none' else cb)] += 1
        elif ca != 'none':
            ta, tb = a[i].get('type'), b[i].get('type')
            if ta != tb:
                type_dis[ca] += 1
            pa, pb = a[i].get('properties') or {}, b[i].get('properties') or {}
            for k in set(pa) | set(pb):
                va, vb = pa.get(k), pb.get(k)
                st = key_stats[k]
                if va in (None, '', []) or vb in (None, '', []):
                    st[1] += 1
                else:
                    st[0] += 1
                    ta_, tb_ = toks(va), toks(vb)
                    same = norm(va) == norm(vb)
                    st[2] += same
                    fuzzy[0] += 1
                    fuzzy[1] += same or (len(ta_ & tb_) / max(1, len(ta_ | tb_)) >= 0.5)
        if u['shape'] == 'named_list' and ca != 'none':
            mem = [m for m, uu in enumerate(j['units'], 1) if uu['member_of'] == i - 1]
            lists[0] += 1; lists[1] += len(mem); lists[2] += sum(cls(a.get(m)) == ca for m in mem)
        if u['shape'] == 'named_list' and ca == 'none':
            mem = [m for m, uu in enumerate(j['units'], 1) if uu['member_of'] == i - 1]
            member_cls_when_list_none[0] += len(mem); member_cls_when_list_none[1] += sum(cls(a.get(m)) != 'none' for m in mem)
    per_chunk.append(dis)
print('class-vs-none flips by (shape, class):', dict(flip_cls.most_common(12)))
print('flips per chunk (sorted desc):', sorted(per_chunk, reverse=True)[:12], 'chunks with 0:', sum(1 for x in per_chunk if x == 0), '/', len(per_chunk))
print(f'type in declared list: {valid_type[1]}/{valid_type[0]} = {valid_type[1] / max(1, valid_type[0]):.3f}')
print('type disagreements by class:', dict(type_dis.most_common()))
print(f'property values: exact-or-token-Jaccard>=0.5 {fuzzy[1] / max(1, fuzzy[0]):.3f} of {fuzzy[0]}')
print('per key (both, one-only, equal) top by volume:')
for k, (bth, one, eq) in sorted(key_stats.items(), key=lambda kv: -(kv[1][0] + kv[1][1]))[:12]:
    print(f'   {k:28} both {bth:4} one-only {one:4} equal {eq / max(1, bth):.2f}')
print(f'classified named lists {lists[0]}, their members {lists[1]}, members with the same class {lists[2]}')
print(f'members of unclassified named lists {member_cls_when_list_none[0]}, of those classified {member_cls_when_list_none[1]}')
