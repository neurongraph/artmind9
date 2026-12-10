"""Relation types asserted in the current vault: count of WENT_TO and the top 12 (schema predicate names)."""
import json
from artmind.graph_query import neo4j_session, READ_ACCESS
with neo4j_session(READ_ACCESS, quiet=True) as s:
    rows = s.run("MATCH ()-[r:ASSERTS_RELATION]->() RETURN r.rel_type AS t, count(*) AS n ORDER BY n DESC").data()
d = {r['t']: r['n'] for r in rows}
print(json.dumps({'types': len(d), 'WENT_TO': d.get('WENT_TO', 0), 'VISITED': d.get('VISITED', 0),
                  'top': list(d.items())[:12]}))
