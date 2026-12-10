#!/bin/bash
# Benchmark turn status per banking arm (counts only). Waits up to $1 seconds for 2+ finished turns per arm.
S=/private/tmp/claude-501/s/449199334035/scratchpad
wait=${1:-0}
for arm in "${@:2}"; do
  db=/Users/surjitdas/artmind_vaults/kgx_bank_$arm/.artmind/data/document_registry.db
  ids=$(~/.local/share/uv/tools/artmind9/bin/python -c "import json;print(','.join(repr(x) for x in json.load(open('$S/pilot_bank/bench_runs.json'))['$arm']))")
  t=0
  while [ $t -lt $wait ]; do
    n=$(sqlite3 $db "select count(*) from trace_turns where benchmark_run_id in ($ids) and status in ('done','error');")
    [ "$n" -ge 2 ] && break
    perl -e 'select(undef,undef,undef,10)'; t=$((t+10))
  done
  echo "== $arm"
  sqlite3 $db "select status, count(*), round(avg(duration_s)), substr(max(coalesce(error_message,'')),1,90) from trace_turns where benchmark_run_id in ($ids) group by status;"
done
