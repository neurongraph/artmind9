"""Per arm, phase (before = full benchmark runs, after = refined subset runs) and question: grade, the
artmind commands each answer ran (history-capable ones flagged) and the grader's reason.
argv: QIDS (comma-separated). Banking corpus is public; prints commands and grader reasons."""
import json, sqlite3, sys
from pathlib import Path

S = Path('/private/tmp/claude-501/s/449199334035/scratchpad/pilot_bank')
before = json.loads((S / 'bench_runs.json').read_text())
after = json.loads((S / 'bench_runs_bc.json').read_text())
qids = sys.argv[1].split(',')
HIST = ('document-history', 'includeHistory', 'entity-history', 'knownAsOf', 'asOf', 'pattern10', 'timeline')

for arm in 'abc':
    con = sqlite3.connect(f'/Users/surjitdas/artmind_vaults/kgx_bank_{arm}/.artmind/data/document_registry.db')
    for phase, ids in (('before', before[arm]), ('after', after[arm])):
        for qid in qids:
            print(f'\n=== {arm.upper()} {phase} {qid}')
            for rid in ids:
                row = con.execute('SELECT seq, trace_id FROM benchmark_questions WHERE run_id=? AND qid=?', (rid, qid)).fetchone()
                if not row:
                    continue
                seq, tid = row
                g = con.execute('SELECT grade, detail FROM trace_grades WHERE run_id=? AND seq=? ORDER BY created_at DESC',
                                (rid, seq)).fetchone()
                spans = con.execute('SELECT command, args FROM trace_spans WHERE trace_id=? ORDER BY started_at', (tid,)).fetchall()
                cmds = []
                for c, a in spans:
                    a = a or ''
                    tag = '*' if any(h in (c or '') + a for h in HIST) else ''
                    cmds.append(f'{tag}{c}')
                reason = json.loads(g[1]).get('reason', '') if g and g[1] else ''
                print(f'  {g[0] if g else "?":8} {len(spans):2} spans: {", ".join(cmds)}')
                print(f'           reason: {reason[:400]}')
