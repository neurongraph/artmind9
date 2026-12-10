#!/bin/bash
# Run a python probe (argv 1) inside each arm's vault (ARMS, default "a b").
for a in ${ARMS:-a b}; do
  cd "/Users/surjitdas/artmind_vaults/kgx_bank_$a" || exit 1
  echo "== $a"
  ARTMIND_NO_PROXY=1 ~/.local/share/uv/tools/artmind9/bin/python "$1" "${@:2}" 2>&1 | grep -v -E "^20[0-9]{2}-|Received notification|GqlStatus" | tail -5
done
