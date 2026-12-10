"""Score a proposed vocabulary against a vault's graph staging (experiment only; study note 09).

No reviewed vocabulary exists, so the reference is the current pipeline's staged entities:
<vault>/.artmind/data/kg/<domain>/*/observations.json (read-only). Named classes only (an
occasion key carries `~`). A graph key is (class, normalised canonical name) across domains, its
forms the name plus the observations' aliases, its df the distinct documents it is observed in.

Reports: recall of graph keys with df >= 2 (any class, and same class), precision (kept entries
matching any graph key by a shared form), splits (one recurring graph key matched by 2+ kept
entries of its class), merges (one kept entry matching 2+ graph keys of one class), cross-class
duplicates (one form under two classes in the vocabulary), acronym aliases whose letters do not
fit the entry's name, and entries whose name is not capitalised (generic-noun suspects).
Writes the lists to --report (JSON) for reading; prints counts.

  python vocab_vs_staging.py --vault <vault> --vocab banking_vocab.json --report vocab_eval.json
"""
import argparse, collections, json, re
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument('--vault', required=True, type=Path)
ap.add_argument('--vocab', required=True, type=Path)
ap.add_argument('--report', required=True, type=Path)
A = ap.parse_args()


def norm(s):
    s = re.sub(r"[’']s\b", '', str(s or ''))
    return re.sub(r'\s+', ' ', re.sub(r'[^\w\s&-]', ' ', s)).strip().casefold()


# ---- graph keys ----
G = {}
for f in sorted((A.vault / '.artmind/data/kg').glob('*/*/observations.json')):
    for o in json.loads(f.read_text()):
        name = o.get('canonical_name') or o.get('name')
        if not name or '~' in str(o.get('key', '')).split('|')[0]:
            continue
        k = (o['entity_class'], norm(name))
        g = G.setdefault(k, {'name': name, 'cls': o['entity_class'], 'forms': set(), 'docs': set(), 'domains': set()})
        g['forms'] |= {x for x in (norm(a) for a in [name, *(o.get('aliases') or [])]) if len(x) >= 3}
        g['docs'].add(o['doc_id'])
        g['domains'].add(o['_domain'])
rec = {k: g for k, g in G.items() if len(g['docs']) >= 2}

# Text-grounded reference: a recurring graph key one of whose forms appears in the plain text of
# 2+ documents (the pipeline coins descriptive names, "Complaint Receipt via Email", that recur only
# because a document and its later version are both staged). Version family: the source stem with
# a trailing _v<N> or _<yyyy>[_<mm>] removed.
from artmind.ingest import _parse_md_frontmatter
DOC = {}
for f in sorted((A.vault / '.artmind/data/kg').glob('*/*/document.json')):
    j = json.loads(f.read_text())
    _, body = _parse_md_frontmatter((A.vault / j['source_path']).read_text(encoding='utf-8'))
    fam = re.sub(r'(_v\d+|_\d{4}(_\d{2})?)$', '', Path(j['source_path']).stem)
    DOC[j['id']] = (' ' + norm(body) + ' ', fam)
for g in G.values():
    g['tdf'] = sum(1 for t, _ in DOC.values() if any(f' {f} ' in t for f in g['forms']))
    g['fams'] = {DOC[d][1] for d in g['docs'] if d in DOC}
grounded = {k: g for k, g in rec.items() if g['tdf'] >= 2}
fam_only = {k for k, g in rec.items() if len(g['fams']) == 1}

# ---- vocabulary ----
v = json.loads(A.vocab.read_text())
E = v['entries']
for e in E:
    e['_forms'] = {x for x in (norm(a) for a in [e['name'], *e.get('aliases', [])]) if len(x) >= 3}
by_form = collections.defaultdict(list)
for k, g in G.items():
    for f in g['forms']:
        by_form[f].append(k)


def matches(e, same_class=False):
    ks = {k for f in e['_forms'] for k in by_form.get(f, [])}
    return {k for k in ks if not same_class or k[0] == e['cls']}


ent_hits = [matches(e) for e in E]
ent_hits_same = [matches(e, True) for e in E]

# recall
cov_any, cov_same = set(), set()
for e, hs, hss in zip(E, ent_hits, ent_hits_same):
    cov_any |= hs
    cov_same |= hss
missed = sorted((k for k in rec if k not in cov_any), key=lambda k: -len(rec[k]['docs']))

# splits: recurring graph key matched by 2+ kept entries of its class
by_key = collections.defaultdict(list)
for e, hss in zip(E, ent_hits_same):
    for k in hss:
        by_key[k].append(e['name'])
splits = {f'{k[0]}:{G[k]["name"]}': n for k, n in by_key.items() if k in rec and len(n) >= 2}

# merges: one kept entry matching 2+ graph keys of its class
merges = {f'{e["cls"]}:{e["name"]}': sorted(G[k]['name'] for k in hss)
          for e, hss in zip(E, ent_hits_same) if len(hss) >= 2}

# cross-class duplicates in the vocabulary
fcls = collections.defaultdict(set)
for e in E:
    for f in e['_forms']:
        fcls[f].add((e['cls'], e['name']))
cross = {}
for f, s in fcls.items():
    if len({c for c, _ in s}) >= 2:
        key = ' | '.join(sorted(f'{c}:{n}' for c, n in s))
        cross.setdefault(key, []).append(f)

# acronym aliases whose letters do not fit the name
STOP = {'of', 'and', 'the', 'for', 'in', 'on', 'to', 'a', '&'}


def fits(acr, name):
    words = [w for w in re.split(r'[\s\-/]+', name) if w]
    caps = ''.join(w[0] for w in words if w.lower() not in STOP).upper()
    caps_all = ''.join(w[0] for w in words).upper()
    inner = ''.join(ch for ch in name if ch.isupper())
    a = re.sub(r'[^A-Z]', '', acr.upper())
    return any(a and a in x for x in (caps, caps_all, inner)) or acr.lower() in name.lower()


acr_bad = []
for e in E:
    for a in e.get('aliases', []):
        if re.fullmatch(r'[A-Z][A-Z&]{1,7}s?', a) and not fits(a, e['name']):
            acr_bad.append(f'{e["cls"]}:{e["name"]} <- {a}')

generic = [f'{e["cls"]}:{e["name"]}' for e in E if not any(ch.isupper() or ch.isdigit() for ch in e['name'])]
unmatched = [f'{e["cls"]}:{e["name"]} (df {e["obs"]})' for e, hs in zip(E, ent_hits) if not hs]
wrong_class = [f'{e["cls"]}:{e["name"]} -> graph {sorted({k[0] for k in hs})}'
               for e, hs, hss in zip(E, ent_hits, ent_hits_same) if hs and not hss]

rep = {
    'graph_named_keys': len(G), 'graph_keys_df2': len(rec),
    'vocab_entries': len(E),
    'recall_df2_any_class': round(len(cov_any & rec.keys()) / len(rec), 3),
    'recall_df2_same_class': round(len(cov_same & rec.keys()) / len(rec), 3),
    'precision_match_any_graph_key': round(sum(1 for h in ent_hits if h) / len(E), 3),
    'precision_match_same_class': round(sum(1 for h in ent_hits_same if h) / len(E), 3),
    'splits': splits, 'merges': merges, 'cross_class': cross, 'acronym_suspects': acr_bad,
    'generic_suspects': generic, 'unmatched_entries': unmatched, 'matched_other_class_only': wrong_class,
    'graph_keys_df2_one_version_family': len(fam_only),
    'graph_keys_df2_text_grounded': len(grounded),
    'recall_grounded_any_class': round(len(cov_any & grounded.keys()) / len(grounded), 3),
    'recall_grounded_same_class': round(len(cov_same & grounded.keys()) / len(grounded), 3),
    'missed_grounded': [f'{k[0]}:{grounded[k]["name"]} (df {len(grounded[k]["docs"])}, text df {grounded[k]["tdf"]})'
                        for k in sorted(grounded, key=lambda k: -grounded[k]['tdf']) if k not in cov_any],
    'recall_grounded_by_class': {c: f'{sum(1 for k in grounded if k[0] == c and k in cov_any)}/{sum(1 for k in grounded if k[0] == c)}'
                                 for c in sorted({k[0] for k in grounded})},
    'missed_df2': [f'{k[0]}:{rec[k]["name"]} (df {len(rec[k]["docs"])})' for k in missed],
    'recall_by_class': {c: f'{sum(1 for k in rec if k[0] == c and k in cov_any)}/{sum(1 for k in rec if k[0] == c)}'
                        for c in sorted({k[0] for k in rec})},
}
A.report.write_text(json.dumps(rep, ensure_ascii=False, indent=1))
for k, x in rep.items():
    print(k, len(x) if isinstance(x, (list, dict)) and not k.startswith('recall_') else x)
