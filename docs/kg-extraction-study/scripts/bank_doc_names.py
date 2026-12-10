"""Names, domains and dates of documents whose id starts with each argv prefix (current or history)."""
import sys
from artmind.graph_query import neo4j_session, READ_ACCESS

with neo4j_session(READ_ACCESS, quiet=True) as s:
    for p in sys.argv[1:]:
        for r in s.run("MATCH (d) WHERE (d:Document OR d:DocumentHistory) AND d.id STARTS WITH $p "
                       "RETURN labels(d) AS l, d.name AS n, d._domain AS dom, d._valid_from AS vf", p=p).data():
            print(p, r['l'], r['dom'], r['n'], r['vf'])
