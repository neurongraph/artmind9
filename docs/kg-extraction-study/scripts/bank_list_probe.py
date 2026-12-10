"""User-facing list checks in the current vault: PRODUCT and SYSTEM_APPLICATION names (entity-listing),
and happenings for a few terms. Counts and names (public banking corpus)."""
import json, os, subprocess
from pathlib import Path

env = os.environ | {'ARTMIND_NO_PROXY': '1'}
doms = ','.join(sorted(p.name for p in Path('.artmind/data/kg').iterdir() if p.name.startswith('banking')))


def run(args):
    out = subprocess.run(['artmind', *args, '--compact'], capture_output=True, text=True, env=env).stdout
    try:
        return json.loads(out)
    except Exception:
        return {}


d = run(['query', 'graph', 'entity-listing', '--domain', doms, '--all'])
want = {'PRODUCT', 'SYSTEM_APPLICATION', 'POLICY'}
names = {}
for row in d.get('rows') or []:
    if row.get('label') in want:
        for tg in row.get('typeGroups') or []:
            names.setdefault(row['label'], set()).update(tg.get('names') or [])
print('LIST', json.dumps({c: sorted(v) for c, v in names.items()}))
for term in ['outage', 'fraud', 'complaint', 'payment', 'audit']:
    h = run(['query', 'happenings', '--domain', doms, '--match', term, '--limit', '1000'])
    print('HAPPENINGS', term, h.get('rows_total', len(h.get('rows') or [])))
