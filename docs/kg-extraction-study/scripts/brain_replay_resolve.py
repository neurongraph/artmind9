"""Replay arm A's benchmark entity-resolve references in one arm (argv[1]); for the top hit run
entity-context and record counts. PRIVATE: references are read from A's trace DB and never printed.
Writes pilot/replay_<arm>.json (counts per reference index) and prints a summary."""
import json, os, sqlite3, statistics, subprocess, sys

arm = sys.argv[1]
P = '/private/tmp/claude-501/s/449199334035/scratchpad/pilot'
con = sqlite3.connect('/Users/surjitdas/artmind_vaults/kgx_brain_a/.artmind/data/document_registry.db')
refs = []
for (args,) in con.execute("SELECT args FROM trace_spans WHERE command = 'query entity-resolve'"):
    a = json.loads(args or '{}')
    r = a.get('reference')
    if r and r not in refs:
        refs.append(r)
env = os.environ | {'ARTMIND_NO_PROXY': '1'}
cwd = f'/Users/surjitdas/artmind_vaults/kgx_brain_{arm}'


def cli(*args):
    out = subprocess.run(['artmind', *args, '--compact'], capture_output=True, text=True, env=env, cwd=cwd)
    try:
        return json.loads(out.stdout)
    except Exception:
        return {}


rows = []
for i, ref in enumerate(refs):
    d = cli('query', 'entity-resolve', ref, '--domain', 'personal_journal', '--topK', '5')
    hits = d.get('rows') or []
    rec = {'i': i, 'hits': len(hits), 'exact': sum(1 for h in hits if 'exact' in (h.get('matched_by') or [])
                                                    or h.get('matched_by') == 'narrator'),
           'narrator': bool(d.get('narrator'))}
    if hits:
        e = hits[0]['entity']
        c = cli('query', 'entity-context', '--domain', 'personal_journal', '--entityId', e['_id'])
        row = (c.get('rows') or [{}])[0]
        rec.update(conns=row.get('connections_total', 0), chunks=row.get('chunks_total', 0),
                   docs=row.get('source_documents_total', 0), cls=e.get('entity_class'))
    rows.append(rec)
open(f'{P}/replay_{arm}.json', 'w').write(json.dumps(rows))
found = [r for r in rows if r['hits']]
ex = [r for r in rows if r['exact']]
print(arm, json.dumps({'references': len(rows), 'any_hit': len(found), 'exact_or_narrator': len(ex),
                       'median_conns': statistics.median([r.get('conns', 0) for r in found]) if found else 0,
                       'median_chunks': statistics.median([r.get('chunks', 0) for r in found]) if found else 0,
                       'median_docs': statistics.median([r.get('docs', 0) for r in found]) if found else 0}))
