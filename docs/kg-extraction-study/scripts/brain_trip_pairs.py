"""Corpus-wide (note, place) pairs where the graph places the narrator at a LOCATION, per path (run in
one vault; argv[1] = arm). PRIVATE: pairs go to scratch; prints counts only.
Paths: went_to, visits (VISITS|VISITED), occasion (narrator PARTICIPATES_IN an occasion AT the place,
same note), occ_any (an occasion in the note AT the place, participants not stated), mention (the place
is extracted from a note at all). Notes are matched across arms by document name."""
import json, os, re, subprocess, sys
from artmind.graph_query import neo4j_session, READ_ACCESS

arm = sys.argv[1]
P = '/private/tmp/claude-501/s/449199334035/scratchpad/pilot'
env = os.environ | {'ARTMIND_NO_PROXY': '1'}
nar = json.loads(subprocess.run(['artmind', 'query', 'entity-resolve', 'me', '--domain', 'personal_journal', '--topK', '1',
                                 '--compact'], capture_output=True, text=True, env=env).stdout)['rows'][0]['entity']
AT = ['OCCURS_AT', 'TAKES_PLACE_AT', 'HELD_AT', 'LOCATED_AT', 'HAPPENED_AT']
OCC = ['EVENT', 'ACTIVITY', 'PLAN', 'STATE_CHANGE']
PLACE = "MATCH (pe:Entity {entity_class:'LOCATION'})-[:AGGREGATES]->(b) "
DOC = "MATCH (d:Document {id: a.doc_id}) "
Q = {
    'went_to': "MATCH (a:Observation {key:$nk})-[r:ASSERTS_RELATION]->(b:Observation) WHERE r.rel_type='WENT_TO' " + PLACE + DOC,
    'visits': "MATCH (a:Observation {key:$nk})-[r:ASSERTS_RELATION]->(b:Observation) WHERE r.rel_type IN ['VISITS','VISITED'] " + PLACE + DOC,
    'occasion': "MATCH (a:Observation {key:$nk})-[r1:ASSERTS_RELATION]->(o:Observation)-[r2:ASSERTS_RELATION]->(b:Observation) "
                "WHERE r1.rel_type STARTS WITH 'PARTICIPATES_IN' AND r2.rel_type IN $at AND o.entity_class IN $occ AND a.doc_id = o.doc_id "
                + PLACE + DOC,
    'occ_any': "MATCH (a:Observation)-[r2:ASSERTS_RELATION]->(b:Observation) WHERE r2.rel_type IN $at AND a.entity_class IN $occ " + PLACE + DOC,
    'mention': "MATCH (pe:Entity {entity_class:'LOCATION'})-[:AGGREGATES]->(a:Observation) WITH pe, a, a AS b " + DOC,
}
RET = "RETURN DISTINCT d.name AS note, pe.name AS place"


def norm(s):
    return re.sub(r'[^a-z0-9 ]', '', str(s or '').casefold()).strip()


pairs = {}
with neo4j_session(READ_ACCESS, quiet=True) as s:
    nk = s.run("MATCH (e:Entity {_id:$id}) RETURN e.key AS k", id=nar['_id']).single()['k']
    for path, q in Q.items():
        rows = s.run(q + RET, nk=nk, at=AT, occ=OCC).data()
        pairs[path] = sorted({f"{r['note']}|{norm(r['place'])}" for r in rows})
json.dump(pairs, open(f'{P}/trip_pairs_{arm}.json', 'w'))
print(arm, json.dumps({k: len(v) for k, v in pairs.items()}))
