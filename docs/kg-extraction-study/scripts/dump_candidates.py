"""Phase 1 (read-only, no LLM): dump a vault's name/category-class entities with the documents
their observations come from, for leave-one-document-out candidate lists. Run with the vault
as cwd. Writes JSON to argv[2]."""
import json, sys
from artmind.graph_query import neo4j_session, READ_ACCESS
from artmind.schema_validate import classes_with_identity
import yaml, glob

prefix, out = sys.argv[1], sys.argv[2]
classes = set()
for f in glob.glob('.artmind/domains/schemas/*_schema.yaml'):
    name = f.rsplit('/', 1)[1][:-len('_schema.yaml')]
    if name == prefix or name.startswith(prefix + '.'):
        classes |= classes_with_identity(yaml.safe_load(open(f)), 'name', 'category')

Q = """
MATCH (e:Entity) WHERE e.entity_class IN $classes
  AND (e._domain = $p OR e._domain STARTS WITH ($p + '.'))
OPTIONAL MATCH (e)-[:AGGREGATES]->(o:Observation)
OPTIONAL MATCH (d:Document {id: o.doc_id})
WITH e, collect(DISTINCT coalesce(d.path, d.source_path)) AS docs,
     [x IN collect(DISTINCT o.relationship_to_diarist) WHERE x IS NOT NULL][0..3] AS rel
RETURN e.name AS name, e.entity_class AS cls, e.type AS type, coalesce(e.aliases, []) AS aliases,
       e._domain AS domain, coalesce(e._observation_count, 0) AS obs, docs, rel
"""
with neo4j_session(READ_ACCESS, quiet=True) as s:
    rows = s.run(Q, classes=sorted(classes), p=prefix).data()
json.dump({'classes': sorted(classes), 'entities': rows}, open(out, 'w'), ensure_ascii=False)
print('classes', len(classes), 'entities', len(rows), 'with docs', sum(1 for r in rows if r['docs']))
