"""Current entities per class in the current vault, plus whether the class is 'named' (in the closed-task
vocabulary file given as argv[1]) or described. Prints JSON {class: count}."""
import json, sys
from artmind.graph_query import neo4j_session, READ_ACCESS

with neo4j_session(READ_ACCESS, quiet=True) as s:
    rows = s.run("MATCH (e:Entity) RETURN e.entity_class AS c, count(*) AS n").data()
print(json.dumps({r['c']: r['n'] for r in rows}))
