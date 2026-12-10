"""Ownership facts from each document's metadata table (Owner row) vs each arm's graph: does an entity
extracted from that document carry the owner as a connection or a property value? Neo4j, read-only."""
import json, re, sys
from pathlib import Path
from artmind.graph_query import neo4j_session, READ_ACCESS

VAULT = Path.cwd()


def norm(s):
    return re.sub(r'[^a-z0-9 ]', '', re.sub(r'[\s\-]+', ' ', str(s or '').casefold())).strip()


facts = []
for md in VAULT.rglob('*.md'):
    if '.artmind' in md.parts or 'benchmarking' in md.parts or md.name.startswith('README'):
        continue
    t = md.read_text(errors='ignore')
    m = re.search(r'^\|\s*Owner\s*\|\s*([^|]+?)\s*\|', t, re.M)
    if m:
        facts.append((md.name, m.group(1)))

Q = """
MATCH (d) WHERE (d:Document OR d:DocumentHistory) AND d.name = $doc
MATCH (c)-[:PART_OF]->(d)
MATCH (o:Observation)-[:EXTRACTED_FROM]->(c)
MATCH (e:Entity)-[:AGGREGATES]->(o)
WITH DISTINCT e
OPTIONAL MATCH (e)-[r:RELATES_TO]-(x:Entity)
RETURN e.name AS name, properties(e) AS props, collect(DISTINCT x.name) AS nbrs
"""
hit_rel = hit_prop = 0
misses = []
with neo4j_session(READ_ACCESS, quiet=True) as s:
    for doc, owner in sorted(facts):
        rows = s.run(Q, doc=doc).data()
        on = norm(owner)
        rel = any(on and (on in norm(n) or norm(n) == on) for r in rows for n in r['nbrs'] if n)
        prop = any(on in norm(json.dumps({k: v for k, v in (r['props'] or {}).items()
                                          if not k.startswith('_') and 'embedding' not in k}))
                   for r in rows)
        hit_rel += rel
        hit_prop += prop
        if not (rel or prop):
            misses.append((doc, owner, len(rows)))
print(json.dumps({'facts': len(facts), 'owner_as_neighbour': hit_rel, 'owner_in_properties': hit_prop,
                  'either': len(facts) - len(misses), 'missed': misses}))
