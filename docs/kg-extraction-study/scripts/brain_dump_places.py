"""Write LOCATION names with observation counts for the current vault to argv[1] (scratch only; private)."""
import json, sys
from artmind.graph_query import neo4j_session, READ_ACCESS
with neo4j_session(READ_ACCESS, quiet=True) as s:
    rows = s.run("MATCH (e:Entity {entity_class:'LOCATION'}) RETURN e.name AS n, coalesce(e.observation_count,0) AS c").data()
open(sys.argv[1], 'w').write(json.dumps({r['n']: r['c'] for r in rows}))
print(len(rows))
