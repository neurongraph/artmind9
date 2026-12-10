#!/bin/zsh
# Full C2 runs: journal then banking, v1 and v2 two runs each, a0 one run.
D=/private/tmp/claude-501/s/958116721063/scratchpad/c2
PY=/Users/surjitdas/projects/artmind9/.venv/bin/python
cd ~/artmind_vaults/kgx_brain_a && env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 \
  C2_VOCAB=/private/tmp/claude-501/s/449199334035/scratchpad/pilot/vocab_c.json \
  $PY $D/run.py brain $D/brain_jobs.json $D/brain_out.json v1,v2,a0 2>&1 | grep -v WARNING
cd ~/artmind_vaults/kgx_bank_a && env -u ANTHROPIC_BASE_URL ARTMIND_NO_PROXY=1 \
  C2_VOCAB=/private/tmp/claude-501/s/449199334035/scratchpad/bank/banking_vocab.json \
  $PY $D/run.py bank $D/bank_jobs.json $D/bank_out.json v1,v2,a0 2>&1 | grep -v WARNING
echo ALL_DONE
