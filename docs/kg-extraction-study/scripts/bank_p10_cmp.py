"""pattern10 output per arm for one document: row keys, chars per part, and whether given phrases appear.
argv: domain document_name [--hist] [phrase ...]."""
import json, os, subprocess, sys

dom, doc = sys.argv[1], sys.argv[2]
hist = '--hist' in sys.argv
phrases = [a for a in sys.argv[3:] if a != '--hist']
for arm in 'abc':
    cmd = ['artmind', 'query', 'graph', 'pattern10', '--domain', dom, '--documentName', doc, '--compact']
    if hist:
        cmd.append('--includeHistory')
    out = subprocess.run(cmd, cwd=f'/Users/surjitdas/artmind_vaults/kgx_bank_{arm}', capture_output=True, text=True,
                         env=os.environ | {'ARTMIND_NO_PROXY': '1'}).stdout
    try:
        d = json.loads(out)
    except Exception:
        print(arm, 'unparsable', out[:200]); continue
    rows = d.get('rows') or []
    parts = {}
    for r in rows:
        for k, v in r.items():
            parts[k] = parts.get(k, 0) + len(json.dumps(v))
    text = json.dumps(d)
    print(f"{arm.upper()}: rows {len(rows)} total {len(text)} chars | parts {parts} | warnings {d.get('warnings')}")
    for p in phrases:
        print(f"    {p!r}: {text.count(p)}")
