"""Read-only graph reads for the mart (no writes; `graph_query._run_read_query`)."""
from __future__ import annotations

from artmind import graph_query
from artmind.graph_query import canonical_of, domain_predicate, member_hidden, member_of, members_pattern


def members(domains, entity_class) -> list[dict]:
    cypher = f"""
    MATCH (n:Entity) WHERE {domain_predicate("n")} AND n.entity_class = $cls
    RETURN n.key AS key, properties(n) AS props"""
    rows = graph_query._run_read_query(cypher, {"domains": list(domains), "cls": entity_class})
    for r in rows:
        (r.get("props") or {}).pop("embedding", None)
        (r.get("props") or {}).pop("name_embedding", None)
    return rows


def happenings(domains, classes, dim_props=()) -> list[dict]:
    """Every fact entity of `classes`. `dim_props`: the property names the declaration says name dimension members;
    each fact's values for them come back in `dim_props` (links, spec 2026-11-19)."""
    cypher = f"""
    MATCH (e:Entity) WHERE {domain_predicate("e")} AND e.entity_class IN $classes AND {member_hidden("e")}
    // a SAME_AS link member (P7b) is not a fact of its own: its evidence joins its canonical's
    OPTIONAL MATCH {members_pattern("e", "x")} WHERE {member_of("x", "e")}
    OPTIONAL MATCH (x)-[:AGGREGATES]->(o:Observation)
    WITH e, collect(o.id) AS obs, collect(o.chunk_id) AS chunks, collect(DISTINCT o.doc_id) AS docs,
         min(o._valid_from) AS first, max(o._valid_from) AS last
    RETURN e.key AS key, e.name AS name, e.entity_class AS class, e._valid_from AS date, e._valid_precision AS precision,
           e.type AS type, coalesce(e._derivation, 'stated') AS derivation,
           e.outcome AS outcome, coalesce(e.participants, []) AS participants, obs, chunks, docs, first, last,
           [k IN $dimProps WHERE e[k] IS NOT NULL | [k, e[k]]] AS _dim_pairs"""
    rows = graph_query._run_read_query(cypher, {"domains": list(domains), "classes": list(classes),
                                                "dimProps": list(dim_props)})
    for r in rows:  # only the declared keys cross the wire (no APOC, no embeddings)
        pairs = r.pop("_dim_pairs", None) or []
        r.setdefault("dim_props", {k: v for k, v in pairs if v not in ("", [])})
    return rows


def same_chunk_members(domains, fact_classes, dim_class) -> list[dict]:
    """`{fact_key, member_key}`: dimension entities extracted from the same chunks as each fact (source 3 of links)."""
    cypher = f"""
    MATCH (f:Entity)-[:AGGREGATES]->(:Observation)-[:EXTRACTED_FROM]->(c:DocChunk)
    WHERE {domain_predicate("f")} AND f.entity_class IN $facts
    MATCH (c)<-[:EXTRACTED_FROM]-(:Observation)<-[:AGGREGATES]-(d:Entity)
    WHERE d.entity_class = $dim AND {domain_predicate("d")}
    RETURN DISTINCT f.key AS fact_key, d.key AS member_key"""
    return graph_query._run_read_query(cypher, {"domains": list(domains), "facts": list(fact_classes), "dim": dim_class})


#: A part's own text, as a mention's sentence, is cut here.
PART_SENTENCE_CHARS = 600


def part_sentence(m: dict) -> str | None:
    """A mention's sentence: a part observation's own text read by span from its chunk (`span_start` / `span_end`
    are the observation's, `chunk_start` and `chunk_text` the chunk's), capped; any other mention keeps its first
    context sentence."""
    from artmind.graph_query import _body_base

    text, start, end = m.get("chunk_text"), m.get("span_start"), m.get("span_end")
    base = _body_base({"chunk_start": m.get("chunk_start"), "chunk_end": m.get("chunk_end"),
                       "chunk_len": len(text) if isinstance(text, str) else None})
    if isinstance(text, str) and base is not None and isinstance(start, int) and isinstance(end, int):
        lo = max(start - base, 0)
        piece = text[lo:max(end - base, lo)].strip()
        if piece:
            return piece[:PART_SENTENCE_CHARS]
    return m.get("sentence")


def mentions(domains, classes) -> list[dict]:
    cypher = f"""
    MATCH (e:Entity)-[:AGGREGATES]->(o:Observation)
    WHERE {domain_predicate("e")} AND e.entity_class IN $classes
    // the canonical is found before any DocChunk is bound, so no name can be shadowed
    WITH e, o, {canonical_of("e")} AS canon
    OPTIONAL MATCH (o)-[:EXTRACTED_FROM]->(c:DocChunk)
    WITH e, o, canon, head(collect(c)) AS c
    // a link member's observations are reported under its canonical's key (P7b)
    RETURN o.id AS id, canon.key AS entity_key, e.entity_class AS class, o._valid_from AS date, o.type AS type,
           coalesce(o._derivation, 'stated') AS derivation,
           o.doc_id AS doc_id, o.chunk_id AS chunk_id, head(coalesce(o.context, [])) AS sentence,
           CASE WHEN o._span_start IS NOT NULL THEN o._span_start END AS span_start,
           CASE WHEN o._span_start IS NOT NULL THEN o._span_end END AS span_end,
           CASE WHEN o._span_start IS NOT NULL THEN c.char_start END AS chunk_start,
           CASE WHEN o._span_start IS NOT NULL THEN c.char_end END AS chunk_end,
           CASE WHEN o._span_start IS NOT NULL THEN c.text END AS chunk_text"""
    rows = graph_query._run_read_query(cypher, {"domains": list(domains), "classes": list(classes)})
    for r in rows:
        r["sentence"] = part_sentence(r)
        for k in ("span_start", "span_end", "chunk_start", "chunk_end", "chunk_text"):
            r.pop(k, None)
    return rows


def bridges(domains, fact_classes, dim_classes, part_classes=()) -> list[dict]:
    """Edges from a fact to a dimension member. Part-class entities never link (`part_classes`), which
    also keeps out the structural `HAS_MEMBER` a part list writes; a schema's own `HAS_MEMBER` links like any
    relationship. A row carries the edge's declared `edge_role` (null for a role-less edge) and `derivation`."""
    cypher = f"""
    MATCH (f:Entity)-[r:RELATES_TO]-(d:Entity)
    WHERE {domain_predicate("f")} AND f.entity_class IN $facts AND d.entity_class IN $dims
      AND NOT f.entity_class IN $partClasses AND NOT d.entity_class IN $partClasses
    RETURN DISTINCT f.key AS fact_key, d.key AS member_key, d.entity_class AS member_class, r.rel_type AS role,
           r.rel_type AS rel_type, r.role AS edge_role, coalesce(r._derivation, 'stated') AS derivation"""
    return graph_query._run_read_query(cypher, {"domains": list(domains), "facts": list(fact_classes),
                                                "dims": list(dim_classes), "partClasses": list(part_classes)})
