"""Recall of recurring entities, and first-name ambiguity. Counts by default; MISSES=N prints
N missed items for inspection (stdout only).

Recurring set per chunk R = graph entities of named classes that appear in >= 2 documents and
whose name/alias matches an entity name either open run (A1 or A2) extracted from that chunk.
A run "finds" an R entity when one of its mentions (span text, or the linked candidate's name)
matches that entity's name/aliases. Open runs are scored the same way, for reference.

argv: corpus_dir_name (brain01|banking_corpus) closed_file [closed_file...]"""
import json, os, re, sys, collections

S = '/private/tmp/claude-501/s/449199334035/scratchpad/step0/'


def norm(s):
    s = re.sub(r"[’']s\b", '', str(s or ''))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', s)).strip().casefold()


corpus = sys.argv[1]
show = int(os.environ.get('MISSES', '0'))
pool = json.load(open(S + corpus + '/pool_graph.json'))
named = set(pool['classes']) - set(filter(None, os.environ.get('EXCL', '').split(',')))
by_form = collections.defaultdict(list)
for i, e in enumerate(pool['entities']):
    e['forms'] = {f for f in (norm(x) for x in [e['name'], *e['aliases']]) if len(f) >= 3}
    for f in e['forms']:
        by_form[f].append(i)
open_d = json.load(open(S + corpus + '/results.json'))
closed = [json.load(open(p)) for p in sys.argv[2:]]


def recurring_for(cid, doc_ref):
    R = set()
    for arm in ('A1', 'A2'):
        for x in open_d['chunks'][cid][arm]['entities']:
            if x.get('entity_class') not in named:
                continue
            for i in by_form.get(norm(x.get('name')), []):
                e = pool['entities'][i]
                others = [d for d in e['docs'] if doc_ref not in d]
                if len(e['docs']) >= 2 and others:
                    R.add(i)
    return R


def found(R, names):
    ns = {norm(n) for n in names}
    return {i for i in R if pool['entities'][i]['forms'] & ns}


ref = lambda cid: cid.split('#')[0]
tot = collections.Counter()
misses = collections.defaultdict(list)
for cid in closed[0]['chunks']:
    R = recurring_for(cid, ref(cid))
    tot['R'] += len(R) * 2
    for arm in ('A1', 'A2'):
        tot['open'] += len(found(R, [x.get('name') for x in open_d['chunks'][cid][arm]['entities']]))
    for d in closed:
        for run in ('C1', 'C2'):
            r = d['chunks'][cid][run]
            cands = r['cand_names']
            names = []
            for m in r['raw'].get('mentions') or []:
                names.append(m.get('text'))
                mm = re.fullmatch(r'C(\d+)', str(m.get('link') or ''))
                if mm and int(mm.group(1)) <= len(cands):
                    names.append(cands[int(mm.group(1)) - 1][1])
            names += [lab for _c, lab in (r.get('labels') or [])]
            f = found(R, names)
            tot[d['arm']] += len(f)
            for i in R - f:
                misses[d['arm']].append((run, cid, pool['entities'][i]['cls'], pool['entities'][i]['name'],
                                         pool['entities'][i]['name'] in {c[1] for c in cands}))
print(f"{corpus}: recurring entity-mentions (x2 runs) {tot['R']}")
print(f"  open recall {tot['open'] / tot['R']:.2f}")
for d in closed:
    print(f"  closed[{d['arm']}] recall {tot[d['arm']] / tot['R']:.2f}; misses {len(misses[d['arm']])},"
          f" of which the entity was offered as a candidate {sum(1 for m in misses[d['arm']] if m[4])}")
    for m in misses[d['arm']][:show]:
        print('   miss', m)
