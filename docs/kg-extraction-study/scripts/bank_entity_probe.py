"""Entity-level probe per arm (a, b): for each probe name, entity-resolve over all banking domains, then
entity-context on the best exact match. Counts only; names are public banking terms.
Writes bank/entity_probe.json and prints a table."""
import json, os, re, subprocess
from pathlib import Path

NAMES = ["Board Risk Committee", "Complaints Manager", "Financial Crime", "COM-POL-006", "Complaint Handling Policy",
         "Incident Commander", "Escalation Matrix", "Compensation Framework", "Financial Ombudsman Service",
         "SmartSaver Account", "SmartSaver Plus", "Direct Debit Guarantee", "Compliance Head", "Internal Audit",
         "Customer Service Manager", "Data Protection Officer", "Board Audit Committee", "Account Takeover",
         "Fiona MacLeod", "Interest Rate Schedule", "Fee Dispute", "Payment Processing", "Fraud Detection",
         "Priority Routing", "Safe Space", "Do Not Destroy", "CASE-2026-041", "IRP-001", "Risk Appetite Statement",
         "FCA", "Open Banking", "Head of Financial Crime", "Head of Customer Service", "KYC", "Anti-Money Laundering Policy",
         "Fixed Rate Bond", "Standing Order", "Change of Address", "Vulnerable Customer", "Chief Risk Officer"]
OUT = Path('/private/tmp/claude-501/s/449199334035/scratchpad/bank/entity_probe.json')


def norm(s):
    return re.sub(r'[\s\-]+', ' ', str(s or '')).strip().casefold()


def run(vault, args):
    r = subprocess.run(['artmind', *args, '--compact'], cwd=vault, capture_output=True, text=True,
                       env=os.environ | {'ARTMIND_NO_PROXY': '1'})
    try:
        return json.loads(r.stdout)
    except Exception:
        return {'error': (r.stderr or r.stdout)[-300:]}


res = {}
for arm in 'ab':
    vault = f'/Users/surjitdas/artmind_vaults/kgx_bank_{arm}'
    doms = ','.join(sorted(p.name for p in Path(vault, '.artmind/data/kg').iterdir() if p.name.startswith('banking')))
    for name in NAMES:
        d = run(vault, ['query', 'entity-resolve', name, '--domain', doms, '--topK', '10'])
        rows = d.get('rows') or []
        exact = [r['entity'] for r in rows if norm(r['entity'].get('name')) == norm(name)
                 or norm(name) in [norm(a) for a in (r['entity'].get('aliases') or [])]]
        near = [r['entity'] for r in rows if norm(name) in norm(r['entity'].get('name'))]
        rec = {'exact': len(exact), 'near': len(near), 'top': rows[0]['entity'].get('name') if rows else None,
               'obs': sum(e.get('observation_count') or 0 for e in exact),
               'conn': sum(e.get('connection_count') or 0 for e in exact),
               'described': sum(1 for e in exact if e.get('description')),
               'classes': sorted({e.get('entity_class') for e in exact})}
        best = max(exact or near, key=lambda e: (e.get('connection_count') or 0, e.get('observation_count') or 0), default=None)
        if best:
            c = run(vault, ['query', 'entity-context', '--domain', best['_domain'], '--entityId', best['_id']])
            row = (c.get('rows') or [{}])[0]
            ed = row.get('entityData') or {}
            rec['ctx_props'] = sorted(k for k, v in ed.items() if not k.startswith('_') and v not in (None, '', [], {})
                                      and k not in ('name', 'id', 'entity_class', 'label', 'key', 'observation_count',
                                                    'connection_count', 'embedding', 'name_embedding'))
            rec['ctx_connections'] = row.get('connections_total', 0)
            rec['ctx_chunks'] = row.get('chunks_total', 0)
            rec['ctx_docs'] = row.get('source_documents_total', 0)
        res.setdefault(name, {})[arm] = rec
OUT.write_text(json.dumps(res, indent=1))
print(f"{'name':32} | {'A exact/obs/conn/conns':24} | {'B exact/obs/conn/conns':24}")
for name, v in res.items():
    cells = []
    for arm in 'ab':
        r = v.get(arm, {})
        cells.append(f"{r.get('exact')}/{r.get('near')} c{r.get('ctx_connections', '-')} d{r.get('ctx_docs', '-')} p{len(r.get('ctx_props') or [])}")
    print(f"{name[:32]:32} | {cells[0]:24} | {cells[1]:24}")
