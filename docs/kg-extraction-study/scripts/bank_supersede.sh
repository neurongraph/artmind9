#!/bin/bash
# Dry-run detect-supersession on every banking.* domain in each arm. Prints counts per domain.
for a in ${ARMS:-a b c}; do
  cd "/Users/surjitdas/artmind_vaults/kgx_bank_$a" || exit 1
  for d in $(ls .artmind/data/kg | grep '^banking'); do
    out=$(ARTMIND_NO_PROXY=1 artmind ingest detect-supersession --domain "$d" ${DRY---dryRun} --compact 2>/dev/null)
    echo "$a $d $(echo "$out" | ~/.local/share/uv/tools/artmind9/bin/python -c 'import json,sys; d=json.load(sys.stdin); print({k:(len(v) if isinstance(v,list) else v) for k,v in d.items() if k not in ("command","warnings","next","effect")})' 2>&1 | cut -c1-300)"
  done
done
