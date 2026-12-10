#!/bin/bash
# Re-run the banking proposal grouping from cached answers (no LLM). $1 = extra args.
S=/private/tmp/claude-501/s/449199334035/scratchpad/bank
V=/Users/surjitdas/artmind_vaults/banking_corpus
W=/Users/surjitdas/projects/artmind9/.claude/worktrees/kg-extraction-review
cd "$W"
PYTHONPATH="$W" ~/.local/share/uv/tools/artmind9/bin/python docs/kg-extraction-study/scripts/vocab_propose_banking.py \
  --vault "$V" --from-staging --schema "$V/.artmind/domains/schemas/banking.*_schema.yaml" \
  --raw "$S/banking_vocab_raw" --batch-chars 45000 "$@"
