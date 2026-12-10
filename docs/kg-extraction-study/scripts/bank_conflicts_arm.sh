#!/bin/bash
# Adjudicate conflicts in one banking arm: each banking.* domain alone (intra-domain pairs), then all
# together (cross-domain pairs). Dry run writes proposals; --fromFile materialises them (one LLM pass).
arm=$1
S=/private/tmp/claude-501/s/449199334035/scratchpad/bank
out=$S/conflicts_$arm; mkdir -p "$out"
cd "/Users/surjitdas/artmind_vaults/kgx_bank_$arm" || exit 1
date +%s > "$out/start"
doms=$(ls .artmind/data/kg | grep '^banking')
run() {  # name, domain args...
  name=$1; shift
  env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 artmind ingest detect-conflicts "$@" --dryRun --output "$out/$name.json" --compact > "$out/$name.dry.log" 2>&1
  if [ -s "$out/$name.json" ]; then
    env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 artmind ingest detect-conflicts "$@" --fromFile "$out/$name.json" --compact > "$out/$name.apply.log" 2>&1
  fi
  echo "$name done $(date +%T)"
}
for d in $doms; do run "$d" --domain "$d"; done
args=(); for d in $doms; do args+=(--domain "$d"); done
run cross "${args[@]}"
date +%s > "$out/end"
