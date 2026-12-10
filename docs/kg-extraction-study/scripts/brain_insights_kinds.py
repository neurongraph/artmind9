"""Findings per detector kind in each arm's latest insights snapshot (counts only)."""
import collections, json
from pathlib import Path
for a in 'abc':
    d = Path(f'/Users/surjitdas/artmind_vaults/kgx_brain_{a}/.artmind/insights/personal_journal')
    snap = json.loads(sorted((d / 'runs').glob('*.json'))[-1].read_text())
    fs = snap.get('findings') or []
    kinds = collections.Counter(f.get('detector') or f.get('kind') or f.get('type') for f in fs)
    skipped = snap.get('skipped') or []
    print(a, dict(sorted(kinds.items())), 'skipped:', [s.get('detector') if isinstance(s, dict) else s for s in skipped][:5] if isinstance(skipped, list) else skipped)
