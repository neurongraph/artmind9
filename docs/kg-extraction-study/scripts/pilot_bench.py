"""Pilot benchmark driver (experiment only).

  start   start an admin-ui in each pilot vault (installed master code, no PYTHONPATH)
  runs    fire RUNS benchmark runs per vault over benchmarking/pilot_questions.md
  status  show run progress
  grade   `traces compare --baseline <the vault's runs> --grade` per vault (LLM; ARTMIND_COMPARE_JUDGE=1)
  report  per question: correct/partial/wrong counts per arm, from trace_grades (counts only)
  stop    stop the admin-uis this script started

Runs and grades stay in each vault's own registry; nothing is written to the repo.
"""
import json, os, signal, sqlite3, subprocess, sys, time, urllib.request
from pathlib import Path

# PILOT=bank switches to the banking pilot's vaults, ports and scratch folder.
PILOT = os.environ.get('PILOT', 'brain')
S = Path('/private/tmp/claude-501/s/449199334035/scratchpad') / ('pilot' if PILOT == 'brain' else f'pilot_{PILOT}')
S.mkdir(exist_ok=True)
_PORT0 = {'brain': 8391, 'bank': 8394}[PILOT]
VAULTS = {arm: (Path(f'/Users/surjitdas/artmind_vaults/kgx_{PILOT}_{arm}'), _PORT0 + i)
          for i, arm in enumerate('abc')}
# ARMS=c limits start/runs/status/grade/stop to those arms; report shows every arm with runs.
SEL = {a: VAULTS[a] for a in (os.environ.get('ARMS') or ','.join(VAULTS)).split(',')}
ARTMIND = os.path.expanduser('~/.local/bin/artmind')
RUNS = int(os.environ.get('RUNS', '3'))
QFILE = os.environ.get('QFILE', 'benchmarking/pilot_questions.md')
# RUNSFILE keeps a second set of run ids (e.g. a question subset) apart from bench_runs.json.
RUNSFILE = os.environ.get('RUNSFILE', 'bench_runs.json')


def _env():
    env = {k: v for k, v in os.environ.items() if k not in ('PYTHONPATH', 'ARTMIND_EXPERIMENT_CLOSED', 'ARTMIND_HOME',
                                                           'ARTMIND_VAULT', 'ARTMIND_DATA_DIR')}
    env['ARTMIND_NO_PROXY'] = '1'   # never answer through another vault's serve
    return env


def _http(port, path, body=None):
    req = urllib.request.Request(f'http://127.0.0.1:{port}{path}', method='POST' if body is not None else 'GET',
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def start():
    for arm, (vault, port) in SEL.items():
        log = open(S / f'{arm}_ui.log', 'w')
        p = subprocess.Popen([ARTMIND, 'admin-ui', '--port', str(port)], cwd=vault, env=_env(),
                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        (S / f'{arm}_ui.pid').write_text(str(p.pid))
    for arm, (vault, port) in SEL.items():
        for _ in range(60):
            try:
                _http(port, '/api/benchmark/runs')
                print(arm, 'admin-ui up on', port)
                break
            except Exception:
                time.sleep(2)
        else:
            sys.exit(f'{arm}: admin-ui did not come up; see {S}/{arm}_ui.log')


def runs():
    f = S / RUNSFILE
    ids = json.loads(f.read_text()) if f.exists() else {}
    for arm, (vault, port) in SEL.items():
        q = str(vault / QFILE)
        n = _http(port, '/api/benchmark/preview', {'path': q})['questionCount']
        ids[arm] = []
        for i in range(RUNS):
            r = _http(port, '/api/benchmark/runs', {'path': q, 'domainHint': 'personal_journal' if PILOT == 'brain' else '',
                                                    'name': f'pilot-{arm}-{i + 1}', 'contract': 'classic'})
            ids[arm].append(r['runId'])
        print(arm, n, 'questions;', RUNS, 'runs:', ids[arm])
    (S / RUNSFILE).write_text(json.dumps(ids, indent=1))


def status():
    ids = json.loads((S / RUNSFILE).read_text())
    for arm, (vault, port) in SEL.items():
        for rid in ids[arm]:
            r = _http(port, f'/api/benchmark/runs/{rid}')
            qs = r.get('questions') or []
            done = sum(1 for q in qs if q.get('status') in ('done', 'completed', 'failed', 'error'))
            print(arm, rid, r.get('status'), f'{done}/{len(qs)}')


def grade():
    ids = json.loads((S / RUNSFILE).read_text())
    for arm, (vault, _port) in SEL.items():
        env = _env() | {'ARTMIND_COMPARE_JUDGE': '1'}
        env.pop('ANTHROPIC_BASE_URL', None)
        out = subprocess.run([ARTMIND, 'traces', 'compare', '--baseline', ','.join(ids[arm]), '--grade',
                              '--questions', str(vault / QFILE), '--compact'],
                             cwd=vault, env=env, capture_output=True, text=True)
        (S / f'{arm}_{RUNSFILE[:-5]}_grade.json').write_text(out.stdout)
        (S / f'{arm}_{RUNSFILE[:-5]}_grade.err').write_text(out.stderr)
        print(arm, 'exit', out.returncode)


def report():
    ids = json.loads((S / RUNSFILE).read_text())
    table = {}
    arms = [a for a in VAULTS if a in ids]
    for arm in arms:
        vault = VAULTS[arm][0]
        db = vault / '.artmind/data/document_registry.db'
        con = sqlite3.connect(db)
        for rid in ids[arm]:
            seqs = dict(con.execute('SELECT seq, qid FROM benchmark_questions WHERE run_id = ?', (rid,)).fetchall())
            for seq, g in con.execute('SELECT seq, grade FROM trace_grades WHERE run_id = ? ORDER BY created_at',
                                      (rid,)).fetchall():
                table.setdefault(seqs.get(seq, seq), {}).setdefault(arm, {}).update({rid: g})
    score = {'correct': 1.0, 'partial': 0.5, 'wrong': 0.0}
    tot = {a: [] for a in arms}
    print(f"{'qid':6} " + ' '.join(f"{a.upper() + ' (c/p/w)':12}" for a in arms))
    for qid in sorted(table, key=str):
        row = []
        for arm in arms:
            gs = list(table[qid].get(arm, {}).values())
            tot[arm] += [score[g] for g in gs]
            row.append(f"{gs.count('correct')}/{gs.count('partial')}/{gs.count('wrong')}")
        print(f'{qid!s:6} ' + ' '.join(f'{r:12}' for r in row))
    for arm in arms:
        print(arm, 'mean score', round(sum(tot[arm]) / max(1, len(tot[arm])), 3), 'over', len(tot[arm]), 'answers')


def stop():
    for arm in SEL:
        f = S / f'{arm}_ui.pid'
        if f.exists():
            try:
                os.killpg(int(f.read_text()), signal.SIGTERM)
            except ProcessLookupError:
                pass
            f.unlink()
            print(arm, 'stopped')


if __name__ == '__main__':
    {'start': start, 'runs': runs, 'status': status, 'grade': grade, 'report': report, 'stop': stop}[sys.argv[1]]()
