"""Label and relationship-type counts in the current vault's graph (run from inside the vault). Counts only."""
from artmind.graph_query import neo4j_session, READ_ACCESS

with neo4j_session(READ_ACCESS, quiet=True) as s:
    labels = s.run("MATCH (n) UNWIND labels(n) AS l RETURN l, count(*) AS n ORDER BY n DESC").data()
    print('labels', {r['l']: r['n'] for r in labels})
    rels = s.run("MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS n ORDER BY n DESC").data()
    print('rel types', len(rels), {r['t']: r['n'] for r in rels[:25]})
    sup = s.run("MATCH ()-[r:SUPERSEDES]->() RETURN r.scope AS scope, count(*) AS n").data()
    print('SUPERSEDES by scope', sup)
    st = s.run("MATCH (d:Document) RETURN d.status AS st, count(*) AS n").data()
    print('Document status', st)
    hist = s.run("MATCH (d:DocumentHistory) RETURN count(d) AS n").single()['n']
    print('DocumentHistory', hist)
    for q, name in [("MATCH (c:DocChunk) WHERE c.superseded_by IS NOT NULL OR c._valid_to_by IS NOT NULL RETURN count(c) AS n", 'chunks closed by supersession'),
                    ("MATCH (d:Document) WHERE d.superseded_by IS NOT NULL RETURN count(d) AS n", 'documents with superseded_by')]:
        print(name, s.run(q).single()['n'])
