#!/bin/bash
# Run graph_probe.py inside each banking pilot vault.
for a in ${ARMS:-a b c}; do
  echo "== $a"
  cd "/Users/surjitdas/artmind_vaults/${VPREFIX:-kgx_bank_}$a" || exit 1
  ARTMIND_NO_PROXY=1 ~/.local/share/uv/tools/artmind9/bin/python /private/tmp/claude-501/s/449199334035/scratchpad/bank/graph_probe.py 2>&1 | grep -E "^(labels|rel types|SUPERSEDES|Document|chunks|documents)" | cut -c1-900
done
