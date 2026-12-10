#!/bin/bash
# insights refresh (no LLM) in each journal pilot arm; then count findings per detector (counts only).
P=/private/tmp/claude-501/s/449199334035/scratchpad/pilot
for a in a b c; do
  cd "/Users/surjitdas/artmind_vaults/kgx_brain_$a" || exit 1
  ARTMIND_NO_PROXY=1 artmind insights refresh --domain personal_journal --noNarrate --compact > "$P/insights_$a.json" 2> "$P/insights_$a.err"
  echo "$a exit $?"
done
