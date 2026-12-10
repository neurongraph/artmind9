"""Coverage of A's 'narrator went to place' pairs (WENT_TO or VISITS in A) by each arm's paths, alone
and combined. Pairs are (note, normalised place name). Also note-level coverage (any place). Counts only."""
import json
P = '/private/tmp/claude-501/s/449199334035/scratchpad/pilot'
pr = {a: {k: set(v) for k, v in json.load(open(f'{P}/trip_pairs_{a}.json')).items()} for a in 'abc'}
ref = pr['a']['went_to'] | pr['a']['visits']
ref_notes = {p.split('|')[0] for p in ref}
print('reference: A went_to|visits pairs', len(ref), 'notes', len(ref_notes))
combos = [('went_to',), ('went_to', 'visits'), ('went_to', 'visits', 'occasion'), ('went_to', 'visits', 'occasion', 'occ_any'),
          ('mention',)]
for a in 'abc':
    print(a.upper())
    for c in combos:
        s = set().union(*(pr[a][k] for k in c))
        notes = {p.split('|')[0] for p in s}
        print(f"   {'+'.join(c):34} pairs {len(s):4} | covers ref pairs {len(s & ref):3}/{len(ref)} | ref notes {len(notes & ref_notes):3}/{len(ref_notes)}")
