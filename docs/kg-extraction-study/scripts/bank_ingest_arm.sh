#!/bin/bash
# Ingest one banking pilot arm. $1 = a|b|c. B runs the worktree code with the closed task on.
S=/private/tmp/claude-501/s/449199334035/scratchpad/bank
W=/Users/surjitdas/projects/artmind9/.claude/worktrees/kg-extraction-review
arm=$1
cd /Users/surjitdas/artmind_vaults/kgx_bank_$arm || exit 1
date +%s > $S/${arm}_start
if [ "$arm" = b ]; then
  env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 PYTHONPATH=$W ARTMIND_EXPERIMENT_CLOSED=$S/banking_vocab.json \
    artmind ingest sync . > $S/${arm}_ingest.log 2>&1
else
  env -u ANTHROPIC_BASE_URL -u PYTHONPATH -u ARTMIND_EXPERIMENT_CLOSED ARTMIND_NO_PROXY=1 \
    artmind ingest sync . > $S/${arm}_ingest.log 2>&1
fi
rc=$?
date +%s > $S/${arm}_end
echo "$arm exit $rc"
