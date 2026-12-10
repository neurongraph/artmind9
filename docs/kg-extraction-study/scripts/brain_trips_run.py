"""Run trips_by_year (person = narrator 'me') for the 5 most-mentioned places present in all three arms,
for each year. Run inside one vault; argv[1] = arm letter. Prints counts per place index, never names."""
import json, os, subprocess, sys
P = '/private/tmp/claude-501/s/449199334035/scratchpad/pilot'
places = [json.load(open(f'{P}/places_{a}.json')) for a in 'abc']
common = set(places[0]) & set(places[1]) & set(places[2])
top = sorted(common, key=lambda n: -places[0][n])[:5]
env = os.environ | {'ARTMIND_NO_PROXY': '1'}
out = {}
for i, place in enumerate(top):
    tot, errs = 0, 0
    for y in ['2023', '2024', '2025', '2026']:
        r = subprocess.run(['artmind', 'query', 'views', 'run', 'trips_by_year', '--domain', 'personal_journal',
                            '--param', 'person=me', '--param', f'place={place}', '--param', f'year={y}', '--compact'],
                           capture_output=True, text=True, env=env)
        try:
            d = json.loads(r.stdout)
            tot += d.get('rows_total', len(d.get('rows') or []))
        except Exception:
            errs += 1
    out[f'place{i + 1}'] = tot if not errs else f'{tot} ({errs} err)'
print(sys.argv[1], json.dumps(out))
