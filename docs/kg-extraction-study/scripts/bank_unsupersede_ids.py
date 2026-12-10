"""Undo a document supersession by full document ids (the CLI resolves names within one domain only,
so it cannot undo a cross-domain one). argv: newer_id older_id [--apply]. Run inside the vault."""
import json, sys
from artmind.temporal import unapply_supersession, unsupersede_effect

newer, older = sys.argv[1], sys.argv[2]
eff = unsupersede_effect(newer, older, 'document')
print(json.dumps({'summary': eff.get('summary'), 'changes': [(c['kind'], c['count']) for c in eff.get('changes', [])]}))
if '--apply' in sys.argv:
    r = unapply_supersession(newer, older, 'document')
    print(json.dumps({k: v for k, v in r.items() if k != 'effect'}, default=str)[:600])
