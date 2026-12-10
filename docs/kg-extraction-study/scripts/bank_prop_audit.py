"""property-audit over every banking.* domain in the current vault: declared keys, keys ever filled,
observation-weighted fill, and filled values in total. Counts only."""
import json, os, subprocess
from pathlib import Path

doms = sorted(p.name for p in Path('.artmind/data/kg').iterdir() if p.name.startswith('banking'))
declared = filled = 0
obs_total = 0
values = 0.0
per_dom = {}
for d in doms:
    out = subprocess.run(['artmind', 'domains', 'property-audit', '--domain', d, '--compact'], capture_output=True,
                         text=True, env=os.environ | {'ARTMIND_NO_PROXY': '1'}).stdout
    j = json.loads(out)
    rows = [r for r in j['rows'] if r.get('declared')]
    obs = j.get('observations') or {}
    declared += len(rows)
    f = [r for r in rows if r['fill'] > 0]
    filled += len(f)
    # fill x observations of the class = values written
    vals = sum(r['fill'] * (obs.get(r['class'], 0) if isinstance(obs, dict) else 0) for r in rows)
    values += vals
    per_dom[d] = (len(rows), len(f), round(vals))
print(json.dumps({'declared_keys_with_observations': declared, 'keys_ever_filled': filled,
                  'values_filled': round(values), 'per_domain(declared,filled,values)': per_dom}))
