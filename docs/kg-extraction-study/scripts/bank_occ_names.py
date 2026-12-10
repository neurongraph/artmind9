"""Names, dates and counts of occasion-class entities in the current vault (public banking corpus)."""
from artmind.graph_query import neo4j_session, READ_ACCESS

CLS = ['AUDIT_FINDING', 'GOVERNANCE_DECISION', 'IMPACT_ASSESSMENT', 'INCIDENT_EVENT', 'RETENTION_DECISION', 'SAR', 'TRANSACTION']
with neo4j_session(READ_ACCESS, quiet=True) as s:
    for c in CLS:
        rows = s.run("MATCH (e:Entity {entity_class:$c}) RETURN e.name AS n, e.type AS t, e._valid_from AS d LIMIT 6", c=c).data()
        n = s.run("MATCH (e:Entity {entity_class:$c}) RETURN count(e) AS n, count(e._valid_from) AS dated", c=c).single()
        print(c, n['n'], 'dated', n['dated'], [(r['n'], r['t'], r['d']) for r in rows][:4])
