"""Named read-only Cypher projections for the insights pipeline (spec 2026-10-17 §5).

Every statement is `$domains`-scoped, runs in a server-enforced read-only session
under a 60 s timeout, and is memoised per run, so detectors sharing a projection
pay for it once. Detectors never hold a driver themselves.
"""

from __future__ import annotations

import json

from neo4j import Query
from neo4j.exceptions import DriverError, Neo4jError

from artmind.graph_query import read_session, stated_predicate
from artmind.insights.model import InsightsError

QUERY_TIMEOUT_S = 60
# Free text or identity by construction: never a vocabulary worth profiling.
SKIP_PROPERTY_KEYS = ("embedding", "embedding_stale", "name_embedding", "name", "aliases", "description", "context", "key", "entity_class")

PROJECTIONS: dict[str, str] = {
    # One row per entity: the distinct document valid dates it was observed on.
    "entity_evidence": """
MATCH (e:Entity)
WHERE e._domain IN $domains AND NOT coalesce(e.entity_class, '') IN $skip_classes
  AND %(member_hidden_e)s
// a SAME_AS link member (P7b) is not a row of its own: its days and documents join its canonical's
MATCH %(members_e)s-[:AGGREGATES]->(o:Observation)
WHERE %(member_of_x)s
WITH e, collect(DISTINCT o._doc_valid_from) AS days, count(DISTINCT o.doc_id) AS docs
RETURN e._id AS _id, e.name AS name, e.entity_class AS cls, e.type AS type, days AS days, docs AS docs,
       e.key AS key
ORDER BY _id
""",
    "documents": """
MATCH (d:Document)
WHERE d._domain IN $domains
RETURN d.id AS id, d._valid_from AS valid_from, d._valid_time_source AS time_source
ORDER BY id
""",
    "property_stats": """
MATCH (e:Entity)
WHERE e._domain IN $domains AND NOT coalesce(e.entity_class, '') IN $skip_classes
UNWIND [k IN keys(e) WHERE NOT k STARTS WITH '_' AND NOT k IN $skip_keys] AS k
WITH e.entity_class AS cls, k, e[k] AS v
WITH cls, k, CASE WHEN valueType(v) STARTS WITH 'LIST' THEN null ELSE toString(v) END AS sv
ORDER BY sv
WITH cls, k, count(*) AS filled, count(DISTINCT sv) AS distinct_values, collect(DISTINCT sv) AS vals
RETURN cls AS cls, k AS property, filled AS filled, distinct_values AS distinct_values, vals[..200] AS sample
ORDER BY cls, property
""",
    "relation_triples": """
MATCH (a:Entity)-[r:RELATES_TO]->(b:Entity)
WHERE a._domain IN $domains AND b._domain IN $domains
  AND NOT coalesce(a.entity_class, '') IN $skip_classes AND NOT coalesce(b.entity_class, '') IN $skip_classes
  AND %(stated_r)s
WITH a, r, b ORDER BY b._id
WITH r.rel_type AS rel, a.entity_class AS src, b.entity_class AS dst, count(*) AS n, collect(DISTINCT b._id) AS targets
RETURN rel AS rel, src AS src, dst AS dst, n AS n, targets[..$max_targets] AS targets
ORDER BY n DESC, rel, src, dst
""",
    # The anchor's relations at observation level, so each target carries the days it was asserted.
    "anchor_relations": """
MATCH (e:Entity)-[:AGGREGATES]->(o:Observation)-[r:ASSERTS_RELATION]->(:Observation)<-[:AGGREGATES]-(t:Entity)
WHERE e._id IN $anchors AND e._domain IN $domains AND t._domain IN $domains
  AND NOT coalesce(t.entity_class, '') IN $skip_classes AND %(stated_r)s
WITH r.rel_type AS rel, t, collect(DISTINCT o._doc_valid_from) AS days
RETURN rel AS rel, t._id AS _id, t.name AS name, t.entity_class AS cls, t.type AS type, days AS days
ORDER BY rel, _id
""",
    # Relations stated toward the anchor (`PERSON -[SPOUSE_OF]-> narrator`), the other direction of
    # anchor_relations; read only for `relationship_to_anchor` (P8b).
    "anchor_inbound": """
MATCH (t:Entity)-[:AGGREGATES]->(:Observation)-[r:ASSERTS_RELATION]->(:Observation)<-[:AGGREGATES]-(e:Entity)
WHERE e._id IN $anchors AND e._domain IN $domains AND t._domain IN $domains
  AND NOT coalesce(t.entity_class, '') IN $skip_classes AND %(stated_r)s
RETURN DISTINCT r.rel_type AS rel, t._id AS _id, t.entity_class AS cls
ORDER BY rel, _id
""",
    # The anchor's occasions of the transition family's classes, joined by a stated `who` edge
    # (either direction); the occasion's own `_valid_from` dates the event. Types are matched in Python.
    "anchor_occasions": """
MATCH (e:Entity)-[r:RELATES_TO]-(o:Entity)
WHERE e._id IN $anchors AND e._domain IN $domains AND o._domain IN $domains
  AND o.entity_class IN $classes AND r.role = 'who' AND %(stated_r)s
  AND coalesce(o._derivation, 'stated') <> 'inferred'
RETURN DISTINCT o._id AS _id, o.name AS name, o.entity_class AS cls, o.type AS type, o._valid_from AS valid_from,
       o._valid_precision AS precision, o._valid_time_source AS time_source
ORDER BY _id
""",
    "entity_property": """
MATCH (e:Entity)
WHERE e._domain IN $domains AND e.entity_class = $cls AND e[$prop] IS NOT NULL
RETURN e._id AS _id, CASE WHEN valueType(e[$prop]) STARTS WITH 'LIST' THEN null ELSE toString(e[$prop]) END AS value
ORDER BY _id
""",
    "entity_edges": """
MATCH (a:Entity)-[r:RELATES_TO]->(b:Entity)
WHERE a._domain IN $domains AND b._domain IN $domains AND a._id <> b._id
  AND NOT coalesce(a.entity_class, '') IN $skip_classes AND NOT coalesce(b.entity_class, '') IN $skip_classes
  AND %(stated_r)s
RETURN DISTINCT a._id AS a, b._id AS b
ORDER BY a, b
""",
    "open_conflicts": """
MATCH (c:Conflict)-[:CONFLICT_OF]->(e:Entity)
WHERE e._domain IN $domains AND c._domain IN $domains AND c.status = 'open'
  AND NOT coalesce(e.entity_class, '') IN $skip_classes
RETURN e.entity_class AS cls, c.property AS property, count(DISTINCT c) AS n
ORDER BY n DESC, cls, property
""",
}

def _insights_scope(var: str) -> str:
    return f"{var}._domain IN $domains"


def _fill(text: str) -> str:
    from artmind.graph_query import member_hidden, member_of, members_pattern

    return text % {"stated_r": stated_predicate("r"),
                   "member_hidden_e": member_hidden("e", _insights_scope),
                   "members_e": members_pattern("e", "x"),
                   "member_of_x": member_of("x", "e", _insights_scope)}


PROJECTIONS = {name: _fill(text) if "%(" in text else text for name, text in PROJECTIONS.items()}


class Projector:
    def __init__(self, domains: list[str], session_factory=None, skip_classes=()):
        if not domains:
            raise InsightsError("no domains to project")
        self.domains = list(domains)
        self.skip_classes = sorted(skip_classes)  # part classes: never an entity of the insights
        self._session_factory = session_factory or read_session
        self._memo: dict[tuple[str, str], list[dict]] = {}

    def rows(self, name: str, **params) -> list[dict]:
        if name not in PROJECTIONS:
            raise InsightsError(f"unknown projection {name!r}")
        memo_key = (name, json.dumps(params, sort_keys=True, default=str))
        if memo_key in self._memo:
            return self._memo[memo_key]
        bindings = {**params, "domains": self.domains}
        if "$skip_classes" in PROJECTIONS[name]:
            bindings["skip_classes"] = self.skip_classes
        try:
            with self._session_factory() as session:
                rows = [dict(rec) for rec in session.run(Query(PROJECTIONS[name], timeout=QUERY_TIMEOUT_S), bindings)]
        except (Neo4jError, DriverError) as exc:
            detail = getattr(exc, "message", None) or str(exc) or exc.__class__.__name__
            raise InsightsError(f"projection {name} failed: {detail}") from exc
        self._memo[memo_key] = rows
        return rows
