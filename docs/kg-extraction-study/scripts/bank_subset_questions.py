"""Write benchmarking/pilot_questions_bc.md in each banking vault: the file's preamble plus sections B
(time, authority, supersession) and C (conflicts) verbatim."""
from pathlib import Path

for arm in 'abc':
    src = Path(f'/Users/surjitdas/artmind_vaults/kgx_bank_{arm}/benchmarking/pilot_questions.md')
    text = src.read_text()
    pre = text[:text.index('## A. Baseline')]
    body = text[text.index('## B. Time, authority'):text.index('## D. Cross-cutting')]
    out = src.with_name('pilot_questions_bc.md')
    out.write_text(pre + body)
    print(arm, body.count('### Q'), 'questions ->', out)
