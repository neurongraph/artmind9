"""Print the three journal probe results side by side (counts only)."""
import json
P = '/private/tmp/claude-501/s/449199334035/scratchpad/pilot'
r = {a: json.load(open(f'{P}/probe_{a}.json')) for a in 'abc'}
for k in ['years', 'occasions', 'person_connections', 'relates_to', 'view_meetings_all', 'view_meetings_by_year',
          'view_trips_by_year', 'mart_rows', 'happenings']:
    print(k)
    for a in 'abc':
        print('  ', a.upper(), r[a][k])
cl = sorted(set().union(*[r[a]['classes'] for a in 'abc']), key=lambda c: -r['a']['classes'].get(c, 0))
print('classes A B C')
for c in cl:
    print(f'   {c:16}', *[r[a]['classes'].get(c, 0) for a in 'abc'])
