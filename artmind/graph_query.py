import functools
import re
import shlex
from contextlib import contextmanager
from datetime import date
from typing import Any, Sequence

import click
from loguru import logger
from neo4j import READ_ACCESS, GraphDatabase, NotificationMinimumSeverity
from neo4j.exceptions import ClientError, TransientError
from neo4j.graph import Node, Path, Relationship

from utils.functions import load_env


LABEL_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")

# Lucene query syntax special characters. User input is matched as plain
# terms, so these are stripped rather than escaped — escaping keeps them
# significant to the analyzer, stripping cannot produce a parse error.
_LUCENE_SPECIALS_RE = re.compile(r'[+\-&|!(){}\[\]^"~*?:\\/]')


_LUCENE_OPERATORS = frozenset({"AND", "OR", "NOT"})


_STOPWORDS = frozenset({
    "the", "a", "an", "of", "or", "and", "to", "in", "on", "for", "which", "what",
    "who", "how", "is", "are", "was", "were", "be", "by", "with", "from", "that",
    "this", "these", "those", "do", "does", "did", "it", "its", "as", "at", "any",
    "all", "between",
})


def sanitize_lucene_query(text: str, *, drop_stopwords: bool = False, all_terms: bool = False) -> str:
    """Reduce free text to plain Lucene terms safe for db.index.fulltext.queryNodes.

    Returns an empty string when nothing searchable remains; callers should
    skip the fulltext query in that case.

    With `drop_stopwords=True` common English function words (``the``, ``a``,
    ``an``, ``or``, etc.) are removed **after** sanitisation.  If all terms
    are stopwords the original sanitised string is returned unchanged so the
    query is never reduced to nothing.  Pass ``True`` only for survey legs;
    keep the default ``False`` for vector-text so its eval baseline is
    unchanged.

    With `all_terms=True` every kept term (or phrase) is required (`+lake +trip`);
    the default ORs them.
    """
    terms = []
    for token in text.split():
        parts = _LUCENE_SPECIALS_RE.sub(" ", token).split()
        # A token joined by specials (`2025-12-31`, `back-to-back`, `g/h`)
        # stays one phrase: split into separate OR'd terms, a date matches
        # every other date sharing a day or month number.
        term = f'"{" ".join(parts)}"' if len(parts) > 1 else "".join(parts)
        # With all_terms a bare AND / OR / NOT would be a Lucene operator after `+`
        # (`--match "AND"` is a parse error); lowercased it is a plain term, and the analyzer
        # lowercases terms anyway. Default callers keep their output as it was.
        terms.append(term.lower() if all_terms and term in _LUCENE_OPERATORS else term)
    terms = [t for t in terms if t]
    if drop_stopwords:
        terms = [t for t in terms if t.lower() not in _STOPWORDS] or terms
    return " ".join(f"+{t}" if all_terms else t for t in terms)


def normalize_domains(value: "str | Sequence[str]") -> list[str]:
    """Flatten a str or sequence of domain strings into a deduped, stripped list.

    Each element may itself be comma-separated. Order is preserved.
    Raises ValueError if the result is empty.
    """
    raw: list[str] = [value] if isinstance(value, str) else list(value)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        for part in str(item).split(","):
            d = part.strip()
            if d and d not in seen:
                seen.add(d)
                out.append(d)
    if not out:
        raise ValueError("At least one --domain is required")
    return out


#: The edge a link-mode same-as group writes (`projection._sync_same_as_links_batch`). Readers that fold
#: a member into its canonical follow only this edge, so the older cross-domain `SAME_AS` of a merge
#: group keeps every entity its own row (P7b, review 2026-12-12).
LINK_EDGE = "SAME_AS {mode: 'link'}"


def _in_domains(var: str) -> str:
    return domain_predicate(var)


def _link_target(var: str, scope=_in_domains) -> str:
    """`MATCH` + `WHERE` finding the canonical `_sa_t` that `var` is linked to by a link-mode `SAME_AS`
    (member -> canonical): same class, inside the query's scope, and itself not a member (a chain's far
    end is not followed). The inner names start `_sa_` so they cannot collide with a variable of the
    enclosing query. `scope(v)` is the Cypher scoping `v` (default: `$domains` with sub-domain rollup)."""
    return (f"MATCH ({var})-[:{LINK_EDGE}]->(_sa_t:Entity) "
            f"WHERE _sa_t.entity_class = {var}.entity_class AND {scope('_sa_t')} "
            f"AND NOT EXISTS {{ MATCH (_sa_t)-[:{LINK_EDGE}]->(_sa_u:Entity) "
            f"WHERE _sa_u.entity_class = _sa_t.entity_class AND {scope('_sa_u')} }}")


def canonical_of(var: str, scope=_in_domains) -> str:
    """Cypher expression: the canonical `var` is linked to, else `var` itself. Readers that count
    occasions take `DISTINCT canonical_of(e)` so a link member adds no row and the date is the
    canonical's (P7b, decisions 3 and 7). A member with two canonicals folds into the lowest `_id`
    one. Needs `$domains` bound."""
    return f"coalesce(head(COLLECT {{ {_link_target(var, scope)} RETURN _sa_t ORDER BY _sa_t._id }}), {var})"


def member_hidden(var: str, scope=_in_domains) -> str:
    """Cypher predicate: true unless `var` is a link member that folds into an in-scope canonical.
    Needs `$domains` bound."""
    return f"NOT EXISTS {{ {_link_target(var, scope)} }}"


def member_of(member: str, canonical: str, scope=_in_domains) -> str:
    """Cypher predicate: `member` is `canonical` itself or a link member folded into it (the lowest-`_id`
    canonical only, so a double-linked member's evidence is never counted under both)."""
    return (f"({member} = {canonical} OR ({member}.entity_class = {canonical}.entity_class AND {scope(member)} "
            f"AND {canonical_of(member, scope)} = {canonical}))")


def members_pattern(canonical: str, member: str) -> str:
    """Cypher path from `canonical` to itself or one link member (`member_of` filters it)."""
    # The length goes before the property map: `[:SAME_AS {mode: 'link'}*0..1]` is a syntax error.
    return f"({canonical})<-[:SAME_AS*0..1 {{mode: 'link'}}]-({member}:Entity)"


def link_members(canonical: str, member: str, scope=_in_domains) -> str:
    """`MATCH ... WHERE ...` binding `member` to each link member folded into `canonical` (not itself)."""
    return (f"MATCH ({member}:Entity)-[:{LINK_EDGE}]->({canonical}) WHERE {member} <> {canonical} "
            f"AND {member}.entity_class = {canonical}.entity_class AND {scope(member)} "
            f"AND {canonical_of(member, scope)} = {canonical}")


def domain_predicate(var: str, param: str = "domains") -> str:
    """Cypher WHERE fragment scoping `var` to any of the domains in $param.

    A one-element list is semantically identical to the old single-domain
    predicate (exact match OR sub-domain rollup via STARTS WITH).

    Every label carries the same property name, `_domain` — `_`-prefixed
    (Phase 4) as artmind-computed, alongside `_id`; the extraction-contract
    fields the query layer reads directly (name/description/entity_class/
    type/context/aliases) stay unprefixed. This used to differ by label
    (`:Entity._domain` vs. everything else's plain `domain`), which is
    exactly the split docs/CAPABILITIES.md's "Hierarchical domain rollup"
    warned about: "a query that uses the wrong one for the label it matched
    silently scopes nothing" — and which bit twice in practice (see
    `expand_domain_family`'s docstring, and the archived Cypher pattern
    library in docs/DOC_INVENTORY.md). Unified so there is no second name
    left to get wrong.
    """
    return (
        f"({var}._domain IN ${param} "
        f"OR any(dom IN ${param} WHERE {var}._domain STARTS WITH (dom + '.')))"
    )


def expand_domain_family(domain: str) -> list[str]:
    """A domain plus every descendant domain that actually holds data.

    Retrieval paths get hierarchy free via `domain_predicate`'s STARTS WITH
    rollup, but two write/analysis paths need a *concrete list* rather than a
    predicate: normalize_time loads a schema per domain, and candidate_pairs
    restricts ANN neighbours to specific other domains. Both matched `domain`
    exactly before this, so a parent-scoped run silently did nothing.

    Children are derived from the graph rather than the schema directory: no
    filesystem dependency, no cli import, and the result is exactly the domains
    holding data.

    Restricted to :Document and :Entity — both carry a `_domain` index, so the
    STARTS WITH stays index-backed. An unlabelled MATCH (n) would scan every
    node in the database, including the history zone.
    """
    with read_session() as session:
        rows = session.run(
            """
            CALL () {
              MATCH (d:Document) WHERE d._domain STARTS WITH ($d + '.')
              RETURN DISTINCT d._domain AS dom
            UNION
              MATCH (e:Entity) WHERE e._domain STARTS WITH ($d + '.')
              RETURN DISTINCT e._domain AS dom
            }
            RETURN dom
            """,
            d=domain,
        ).data()
    return [domain] + sorted({r["dom"] for r in rows if r.get("dom")})


def valid_predicate(var: str, param: str = "asOf", *, include_undated: bool = True) -> str:
    """Valid-time filter over `_valid_from` / `_valid_to` only (spec 2026-11-15 §6.2).

    `_valid_to` is exclusive. A node with no `_valid_from`, or with `_valid_precision = 'none'`
    (a default date, not a real one), is undated: shown when `include_undated`, else hidden.
    `$asOf` is already widened by `resolve_as_of` (a year means its last day).
    """
    # coalesce: a null precision must not make the negated (include_undated=False) form null.
    undated = f"({var}._valid_from IS NULL OR coalesce({var}._valid_precision, '') = 'none')"
    dated = (f"({var}._valid_from <= ${param} "
             f"AND ({var}._valid_to IS NULL OR {var}._valid_to > ${param}))")
    body = f"({undated} OR {dated})" if include_undated else f"(NOT {undated} AND {dated})"
    return f"(${param} IS NULL OR {body})"


def part_place(entity: dict | None) -> dict | None:
    """Where a part entity sits in its document: `{number, path, kind}` from `_part_*`, or None
    for an entity that is not a part. The text stays with `query part`."""
    ent = entity or {}
    if ent.get("_part_number") is None and ent.get("_part_path") is None:
        return None
    return {"number": ent.get("_part_number"), "path": ent.get("_part_path"), "kind": ent.get("_part_kind")}


def stated_predicate(var: str) -> str:
    """Stated, not inferred (spec 2026-12-10 §9): an untagged fact (open mode, older staging)
    and an `interpreted` one count as stated. Readers default to it."""
    return f"coalesce({var}._derivation, 'stated') <> 'inferred'"


def known_predicate(var: str, param: str = "knownAsOf") -> str:
    """Record-time filter: what the graph held at `$knownAsOf` (spec 2026-11-15 §6.2).

    A node was known at T when it had been recorded by then and had not yet been
    moved to History (`_retired_at`, set only on History nodes, is after T). Both
    sides are UTC ISO strings (`resolve_known_as_of`), compared lexically. Every
    node carries `_recorded_at`; the migration pack backfills older ones, flagged
    `_record_time_approx`.
    """
    return (f"(${param} IS NULL OR ({var}._recorded_at <= ${param} "
            f"AND ({var}._retired_at IS NULL OR {var}._retired_at > ${param})))")


def known_status(var: str, param: str = "knownAsOf") -> str:
    """`current`/`history` as of `$knownAsOf`: retired after T counts as current then."""
    return (f"CASE WHEN {var}._retired_at IS NULL OR {var}._retired_at > ${param} "
            f"THEN 'current' ELSE 'history' END")


def approximate_record_time_warning(count: int) -> str | None:
    """The warning for rows whose record time the migration pack backfilled."""
    if not count:
        return None
    return (f"{count} row(s) carry approximate record time (_record_time_approx: backfilled by "
            "the migration, not recorded at ingest), so --knownAsOf is approximate for them")


def supersedes_list(var: str) -> str:
    """Cypher list expression naming the documents `var` replaced, with each one's date
    (`valid_from`: the stored `_valid_from`)."""
    return (f"[({var})-[:SUPERSEDES]->(older) | older {{ .id, .name, .path, "
            f"valid_from: older._valid_from }}]")


def supersedes_field(var: str) -> str:
    """Map-projection entry naming the documents `var` replaced (its outgoing
    SUPERSEDES edges, to live or retired documents). Derived at query time, like
    `superseded_by` is derived by supersession_records (spec 2026-10-22 §5.4 item 1)."""
    return f"supersedes: {supersedes_list(var)}"


# ISO date at year, month, or day precision (optionally with a time suffix).
# valid_from/valid_to are ISO strings compared lexically, so prefixes work.
_ASOF_RE = re.compile(r"^\d{4}(-\d{2}){0,2}(T[0-9:.+-]+)?$")


def resolve_as_of(value: str | None) -> str | None:
    """Resolve an --asOf value to an ISO date string.

    Accepts 'today'/'now' (resolved to the current local date: query time is
    local) and ISO dates at year/month/day precision; a year or month is widened
    to its last day, so a date inside that period compares <= it. Anything else
    raises ValueError: valid_predicate compares strings lexically, so an
    unresolved value like the literal 'today' would silently hide every node
    that carries a valid_to. (A node whose valid_to falls inside a widened
    period, e.g. 2026-06-30 for `--asOf 2026`, is hidden: valid_to is exclusive.)
    """
    if value is None:
        return None
    v = value.strip()
    if not v:
        return None
    if v.lower() in ("today", "now"):
        return date.today().isoformat()
    if not _ASOF_RE.match(v):
        raise ValueError(
            f"--asOf must be an ISO date (YYYY[-MM[-DD]]) or 'today'/'now'; got {value!r}"
        )
    from artmind.temporal import widen_as_of

    return widen_as_of(v)


def resolve_known_as_of(value: str | None) -> str | None:
    """Resolve a --knownAsOf value to a UTC ISO timestamp (record time is UTC).

    'now' is this instant; 'today' or a date (YYYY[-MM[-DD]]; a year or month
    means its last day) is the end of that **local** day (question 18); a
    datetime without a zone is local; one with a zone is taken as given. Each is
    converted to UTC, in the format record time is written in
    (`datetime.isoformat()`, `+00:00`).
    """
    from datetime import datetime, time, timezone

    if value is None:
        return None
    v = value.strip()
    if not v:
        return None
    low = v.lower()
    if low == "now":
        return datetime.now(timezone.utc).isoformat()
    bad = ValueError(
        "--knownAsOf must be YYYY[-MM[-DD]], an ISO datetime (YYYY-MM-DDThh:mm[:ss][zone]) "
        f"or 'today'/'now'; got {value!r}"
    )
    is_date = re.fullmatch(r"\d{4}(-\d{2}){0,2}", v)
    # Only an extended-format day before the time: fromisoformat also reads
    # compact (20260308) and week (2026-W10) dates, which are not accepted here.
    is_datetime = re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\S+", v)
    if low != "today" and not is_date and not is_datetime:
        raise bad
    if low != "today" and not 1 < int(v[:4]) < 9999:
        raise ValueError(f"--knownAsOf is out of range (years 2-9998); got {value!r}")
    try:
        if low == "today" or is_date:
            from artmind.temporal import widen_as_of

            day = date.today() if low == "today" else date.fromisoformat(widen_as_of(v))
            # astimezone() on a naive datetime reads it as local time.
            moment = datetime.combine(day, time(23, 59, 59, 999999)).astimezone()
        else:
            moment = datetime.fromisoformat(v)
            if moment.tzinfo is None:
                moment = moment.astimezone()
        return moment.astimezone(timezone.utc).isoformat()
    except ValueError:
        raise bad from None
    except OverflowError:
        raise ValueError(f"--knownAsOf is out of range; got {value!r}") from None


PATTERN_REQUIRED_OPTIONS = {
    "pattern1": ("entityClass",),
    "pattern2": ("entityNameList",),
    "pattern3": ("entityNameList",),
    "pattern4": ("entityClass", "entityName"),
    "pattern5": ("entityClass1", "entityClass2", "entityName1", "entityName2"),
    "pattern6": ("entityName1", "entityName2"),
    "pattern7": ("searchTerm",),
    "pattern8": ("entityClass", "entityName"),
    "pattern9": ("entityClass",),
    "pattern10": ("documentName",),
}

# Name-based options that can be satisfied by an exact-id option instead.
# When both are supplied the id wins — it pins the node precisely after
# entity resolution, where CONTAINS matching could fan out to lookalikes.
PATTERN_OPTION_ALTERNATIVES = {
    "entityName": "entityId",
    "entityName1": "entityId1",
    "entityName2": "entityId2",
    "entityNameList": "entityIdList",
}

# Patterns 2/3/4 return per-entity `doc_sources`/`source_documents` lists that
# grow with how many documents mention the entity -- unbounded for a hub.
# Capped like every other list here: a stable sort, the first N, with a
# `_total` count alongside.
PATTERN_MAX_DOC_SOURCES = 20
PATTERN_MAX_SOURCE_DOCUMENTS = 10
# Patterns 3/4 also return `connections` (every RELATES_TO edge) -- same
# problem entity_context's ENTITY_CONTEXT_MAX_CONNECTIONS already solves for
# the hub-entity case, applied here too.
PATTERN_MAX_CONNECTIONS = 25
# Pattern4 additionally embeds each neighbour's *own* full properties under
# `connected_to.data` -- including that neighbour's own unbounded list
# properties (e.g. `recent_activity`), multiplied across every connection.
# Reuses _cap_entity_lists, the same helper entity_context uses for the
# anchor entity itself.
PATTERN4_MAX_LIST_ITEMS = 10
# Pattern8 returns one row per RELATES_TO edge touching the matched entities
# -- unbounded for a hub. Pattern10 returns one row per chunk in a document
# -- unbounded for a long document. Both get a LIMIT with an exact
# `rows_total` (see the `_rowsTotal` sentinel execute_pattern lifts out).
#: `pattern8 --via mentions` lists co-mentions from at most this many of the anchor's chunks.
PATTERN8_MENTIONS_CHUNK_CAP = 5000
PATTERN8_DEFAULT_LIMIT = 50
#: `pattern8 --all` stops paging at this many rows (`complete` is then false).
ALL_CAP = 2000
PATTERN10_DEFAULT_LIMIT = 300
# pattern7 counts fulltext hits up to this many (spec 2026-10-22 §5.3); beyond
# it `rows_total_capped` says the true total is larger.
PATTERN7_COUNT_CAP = 1000
# pattern7 looks up source documents per returned entity, so its cost scales
# with limit x observations per entity; --limit is bounded accordingly.
PATTERN7_MAX_LIMIT = 500


def normalize_entity_class(value: str) -> str:
    """Normalize a user-supplied entity class to the label shape ingestion writes."""
    normalized = re.sub(r"[^A-Za-z0-9_]", "_", value.strip()).upper()
    if not normalized:
        raise ValueError("Entity class cannot be empty")
    validate_label(normalized)
    return normalized


def validate_label(label: str) -> None:
    if not LABEL_RE.match(label):
        raise ValueError(f"Invalid Neo4j label: {label!r}")


def _connection_settings() -> dict[str, str]:
    env = load_env()
    return {
        "uri": env.get("ARTMIND_KG_NEO4J_URI", "neo4j://127.0.0.1:7687"),
        "user": env.get("ARTMIND_KG_NEO4J_USERNAME", "neo4j"),
        "password": env.get("ARTMIND_KG_NEO4J_PASSWORD", ""),
        "database": env.get("ARTMIND_KG_NEO4J_DATABASE", "neo4j"),
    }


@contextmanager
def neo4j_session(access_mode: str | None = None, *, timeout: float | None = None, quiet: bool = False):
    """A session on this vault's graph. `timeout` (seconds), when given, caps
    how long connecting may take -- for advisory reads (the `vault sync`
    staleness check) that must never hold up the command they ride along
    with when the graph is unreachable."""
    settings = _connection_settings()
    driver_kwargs: dict = {}
    if timeout is not None:
        driver_kwargs = {"connection_timeout": timeout, "connection_acquisition_timeout": timeout}
    driver = GraphDatabase.driver(
        settings["uri"], auth=(settings["user"], settings["password"]), **driver_kwargs
    )
    try:
        session_kwargs: dict = {"database": settings["database"]}
        if access_mode is not None:
            session_kwargs["default_access_mode"] = access_mode
        if access_mode == READ_ACCESS or quiet:
            # Query-layer reads project properties a domain may never have
            # written (superseded_by, ...): the server's "property key does not
            # exist" warnings are expected there, and they land on stderr --
            # i.e. in the calling agent's context -- as multi-line noise.
            session_kwargs["notifications_min_severity"] = NotificationMinimumSeverity.OFF
        with driver.session(**session_kwargs) as session:
            yield session
    finally:
        driver.close()


def read_session():
    """A session the server enforces as read-only.

    All query-layer retrieval goes through this — it is the hard guarantee
    behind text2cypher's regex write-check, which is only a friendly pre-check.
    """
    return neo4j_session(access_mode=READ_ACCESS)


# Node/relationship properties that are internal machinery, never surfaced to a
# query result: the embedding vector and the A1e property-provenance ledger
# (``_prop_sources``). All read paths funnel through strip_internal_props, so
# stripping here means no per-query projection ever leaks them.
_INTERNAL_PROP_KEYS = frozenset({"embedding", "name_embedding", "_prop_sources"})


def strip_internal_props(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: strip_internal_props(val)
            for key, val in value.items()
            if key.lower() not in _INTERNAL_PROP_KEYS
        }
    if isinstance(value, list):
        return [strip_internal_props(item) for item in value]
    return value


def serialize_value(value: Any) -> Any:
    if isinstance(value, Node):
        return strip_internal_props(
            {
                "id": value.element_id,
                "labels": list(value.labels),
                "properties": dict(value),
            }
        )
    if isinstance(value, Relationship):
        return strip_internal_props(
            {
                "id": value.element_id,
                "type": value.type,
                "start_node_id": value.start_node.element_id,
                "end_node_id": value.end_node.element_id,
                "properties": dict(value),
            }
        )
    if isinstance(value, Path):
        return {
            "nodes": [serialize_value(node) for node in value.nodes],
            "relationships": [serialize_value(rel) for rel in value.relationships],
        }
    if isinstance(value, dict):
        return strip_internal_props({str(k): serialize_value(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return [serialize_value(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def serialize_record(record: Any) -> dict:
    if hasattr(record, "data"):
        return strip_internal_props(serialize_value(record.data()))
    if isinstance(record, dict):
        return strip_internal_props(serialize_value(record))
    return strip_internal_props(serialize_value(dict(record)))


def _run_read_query(cypher: str, parameters: dict) -> list[dict]:
    with read_session() as session:
        return [serialize_record(record) for record in session.run(cypher, **parameters)]


def _domain_output(domains: list[str]) -> dict:
    """Back-compat output keys: always 'domains'; add 'domain' when exactly one."""
    out: dict = {"domains": domains}
    if len(domains) == 1:
        out["domain"] = domains[0]
    return out


def graph_metadata(domains: "str | Sequence[str]") -> dict:
    """The full schema: every node label's properties, every relationship
    type's properties and label-pair connections, scoped to `domains`.

    No `--asOf` (Phase 4) — the projection is current by construction, and
    schema shape doesn't have a valid-time axis to filter on in the first
    place; the option was really about node *currency*, which `--asOf` never
    controlled here anyway (it filtered which nodes counted, not which schema
    entries appeared).
    """
    domains = normalize_domains(domains)
    cypher = f"""
    CALL () {{
      MATCH (n)
      WHERE {domain_predicate("n")}
      UNWIND labels(n) AS label
      WITH label, keys(n) AS nodeKeys, n.type AS typeVal
      UNWIND [k IN nodeKeys WHERE k <> '_prop_sources'] AS propName
      RETURN "nodes" AS category,
             label AS name,
             collect(DISTINCT propName) AS propertyNames,
             collect(DISTINCT typeVal) AS distinctTypes,
             null AS connections
    UNION
      MATCH (s)-[r]->(e)
      WHERE {domain_predicate("s")}
        AND {domain_predicate("e")}
      WITH type(r) AS relType, labels(s) AS fromLabels, labels(e) AS toLabels, keys(r) AS relKeys
      UNWIND relKeys AS propName
      RETURN "relationships" AS category,
             relType AS name,
             collect(DISTINCT propName) AS propertyNames,
             null AS distinctTypes,
             collect(DISTINCT {{from: fromLabels, to: toLabels}}) AS connections
    }}
    RETURN category, name, propertyNames, distinctTypes, connections
    ORDER BY category, name
    """
    return {
        **_domain_output(domains),
        "query_type": "graph",
        "command": "metadata",
        "rows": _run_read_query(cypher, {"domains": domains}),
    }


# A domain with a document-per-day journal easily holds 1000+ Document names;
# unbounded, that single `names` list dwarfed everything else this command
# returns. Capped like every other hub list: sorted for a stable cut, the
# first `max_names`, with `names_total` carrying the true count. The sort/cap
# happens in Python, not Cypher — `apoc.coll.sort` would reintroduce an APOC
# dependency the rest of the codebase has deliberately moved away from (see
# the "gone" / native-Cypher-replacement comments in projection.py,
# refine_graph.py, sameas.py), and the full `names` list is already in hand
# the moment the query returns.
STRUCTURAL_METADATA_MAX_NAMES = 50


def structural_metadata(
    domains: "str | Sequence[str]", max_names: int = STRUCTURAL_METADATA_MAX_NAMES
) -> dict:
    """Return focused metadata about Document, DocChunk, UserChat, and Entity nodes.

    Unlike graph_metadata() which returns the full schema, this returns only the
    structural node types and relationships with counts and Document names — compact
    enough for agents and text2cypher prompts to parse quickly.

    `names` is capped to `max_names` (sorted first) with `names_total` carrying
    the full count — a domain with one Document per day can hold thousands.
    """
    domains = normalize_domains(domains)
    max_names = int(max_names)
    if max_names < 0:
        raise ValueError("--maxNames must be >= 0")
    cypher = f"""
    CALL () {{
      MATCH (d:Document)
      WHERE {domain_predicate("d")}
      WITH count(d) AS cnt, collect(DISTINCT d.name) AS names
      RETURN 'Document' AS label, cnt AS count, names AS names, null AS relationship, null AS from_label, null AS to_label
    UNION
      MATCH (c:DocChunk)
      WHERE {domain_predicate("c")}
      WITH count(c) AS cnt
      RETURN 'DocChunk' AS label, cnt AS count, null AS names, null AS relationship, null AS from_label, null AS to_label
    UNION
      MATCH (u:UserChat)
      WHERE {domain_predicate("u")}
      WITH count(u) AS cnt
      RETURN 'UserChat' AS label, cnt AS count, null AS names, null AS relationship, null AS from_label, null AS to_label
    UNION
      MATCH (o:Observation)
      WHERE {domain_predicate("o")}
      WITH count(o) AS cnt
      RETURN 'Observation' AS label, cnt AS count, null AS names, null AS relationship, null AS from_label, null AS to_label
    UNION
      MATCH (e:Entity)
      WHERE {domain_predicate("e")}
      WITH count(e) AS cnt
      RETURN 'Entity' AS label, cnt AS count, null AS names, null AS relationship, null AS from_label, null AS to_label
    UNION
      MATCH (c:DocChunk)-[r:PART_OF]->(d:Document)
      WHERE {domain_predicate("c")}
      WITH count(r) AS cnt
      RETURN null AS label, cnt AS count, null AS names, 'PART_OF' AS relationship, 'DocChunk' AS from_label, 'Document' AS to_label
    UNION
      MATCH (o:Observation)-[r:EXTRACTED_FROM]->(c:DocChunk)
      WHERE {domain_predicate("o")}
      WITH count(r) AS cnt
      RETURN null AS label, cnt AS count, null AS names, 'EXTRACTED_FROM' AS relationship, 'Observation' AS from_label, 'DocChunk' AS to_label
    UNION
      MATCH (e:Entity)-[r:AGGREGATES]->(o:Observation)
      WHERE {domain_predicate("e")}
      WITH count(r) AS cnt
      RETURN null AS label, cnt AS count, null AS names, 'AGGREGATES' AS relationship, 'Entity' AS from_label, 'Observation' AS to_label
    UNION
      MATCH (s:Entity)-[r:RELATES_TO]->(t:Entity)
      WHERE {domain_predicate("s")}
      WITH count(r) AS cnt
      RETURN null AS label, cnt AS count, null AS names, 'RELATES_TO' AS relationship, 'Entity' AS from_label, 'Entity' AS to_label
    }}
    RETURN label, count, names, relationship, from_label, to_label
    """
    rows = _run_read_query(cypher, {"domains": domains})
    for row in rows:
        names = row.get("names")
        if names is not None:
            names = sorted(names)
            row["names_total"] = len(names)
            row["names"] = names[:max_names]
    return {
        **_domain_output(domains),
        "query_type": "graph",
        "command": "structural_metadata",
        "rows": rows,
    }


def filing_listing(
    domains: "str | Sequence[str]" = None,
    project: str | None = None,
    area: str | None = None,
    tags: "str | Sequence[str] | None" = None,
    as_of: str | None = None,
) -> dict:
    """List Documents filtered by filing taxonomy (ADR 0010).

    Any of `domains`, `project`, `area`, `tags` may be omitted; provided filters
    are AND-ed together. `tags` matches if any listed tag is present on the doc.
    Returns rows with document id, name, title, project, area, tags, domain, and
    version — enough for the canvas graph-view Card to render a filtered listing.
    """
    filters = []
    params: dict = {}

    if domains:
        params["domains"] = normalize_domains(domains)
        filters.append(domain_predicate("d"))

    if project:
        params["project"] = project
        filters.append("d.project = $project")

    if area:
        params["area"] = area
        filters.append("d.area = $area")

    if tags:
        tag_list = [tags] if isinstance(tags, str) else list(tags)
        params["tags"] = tag_list
        filters.append("any(t IN $tags WHERE t IN coalesce(d.tags, []))")

    as_of_resolved = resolve_as_of(as_of)
    if as_of_resolved:
        params["asOf"] = as_of_resolved
        filters.append(valid_predicate("d"))

    where_clause = " AND ".join(filters) if filters else "true"

    cypher = f"""
    MATCH (d:Document)
    WHERE {where_clause}
    RETURN d.id AS id,
           d.name AS name,
           d.title AS title,
           d.project AS project,
           d.area AS area,
           d.tags AS tags,
           d._domain AS domain,
           d.version AS version,
           d.created_on AS created_on,
           d.modified_on AS modified_on
    ORDER BY coalesce(d.modified_on, d.created_on, d.name) DESC
    """
    return {
        "query_type": "graph",
        "command": "filing_listing",
        "filters": {
            "domains": params.get("domains"),
            "project": project,
            "area": area,
            "tags": tag_list if tags else None,
        },
        "rows": _run_read_query(cypher, params),
    }


def resolve_type_filter(domains: "Sequence[str]", value: "str | Sequence[str] | None",
                        entity_class: str | None = None) -> list[str] | None:
    """The folded `type` values a `--type` filter selects, or None when no filter was given.

    Each requested value is an exact type (as `orient` lists it) or a family a class's `types:`
    map declares; a family expands to its types. Values compare case-, space- and hyphen-folded
    (`schema_validate.type_key`), as the graph stores the model's or the vocabulary's spelling.
    Several values are an OR."""
    from artmind.schema_validate import class_types, family_schema, type_family, type_key

    wanted = [type_key(v) for v in _flatten_repeatable(value) if str(v).strip()]
    if not wanted:
        return None
    families: dict[str, set[str]] = {}
    for domain in domains:
        try:
            schema = family_schema(domain)
        except Exception:  # an unreadable schema only costs the family expansion
            continue
        for cls, decl in (schema.get("entity_types") or {}).items():
            if entity_class and str(cls).upper() != entity_class.upper():
                continue
            for t in class_types(decl):
                fam = type_family(decl, t)
                if fam:
                    families.setdefault(type_key(fam), set()).add(type_key(t))
    out: list[str] = []
    for w in wanted:
        for t in sorted(families.get(w, ())) + [w]:
            if t not in out:
                out.append(t)
    return out


_TYPE_FOLD = "toLower(replace(replace(trim(toString({var}.type)), ' ', '_'), '-', '_'))"


def type_predicate(var: str, param: str = "types") -> str:
    """Cypher clause: the entity's `type` (folded as `type_key` does) is one of `$types`."""
    return f"{_TYPE_FOLD.format(var=var)} IN ${param}"



# A single type group (e.g. EVENT) can hold hundreds of names in a dense
# domain. Capped per group like structural_metadata's Document names: sorted
# for a stable cut, the first `max_names`, with `names_total` carrying the
# true count for that group.
ENTITY_LISTING_MAX_NAMES = 50


def entity_listing(
    domains: "str | Sequence[str]",
    name_filter: str | None = None,
    count_all: bool = False,
    max_names: int | None = ENTITY_LISTING_MAX_NAMES,
    types: "str | Sequence[str] | None" = None,
    entity_class: str | None = None,
) -> dict:
    """`max_names=None` (`--all`) keeps every name. No `--asOf` (Phase 4) — the projection is current by construction, and
    there is nothing left in force "by a date" to filter to: an Entity is
    either asserted right now (it exists) or it isn't (the rebuild deleted
    it).

    Each type group's `names` is capped to `max_names` (sorted first), with
    `names_total` carrying the full count — a dense domain can hold hundreds
    of names under one label/type.
    """
    domains = normalize_domains(domains)
    if max_names is not None:
        max_names = int(max_names)
        if max_names < 0:
            raise ValueError("--maxNames must be >= 0")
    if entity_class:
        entity_class = normalize_entity_class(entity_class)
    type_values = resolve_type_filter(domains, types, entity_class)
    cypher = f"""
    MATCH (n:Entity)
    WHERE {domain_predicate("n")} AND n.name IS NOT NULL AND {member_hidden("n")}
      AND ($nameFilter IS NULL OR toLower(n.name) CONTAINS toLower($nameFilter))
      AND ($class IS NULL OR n.entity_class = $class)
      AND ($types IS NULL OR {type_predicate("n")})
    UNWIND [l IN labels(n) WHERE l <> 'Entity'] AS label
    WITH label, n.type AS type, collect(DISTINCT n.name) AS names
    RETURN label, collect({{type: type, names: names}}) AS typeGroups
    ORDER BY label
    """
    rows = _run_read_query(cypher, {"domains": domains, "nameFilter": name_filter, "class": entity_class,
                                      "types": type_values})
    complete = True
    for row in rows:
        for group in row.get("typeGroups", []):
            names = sorted(group.get("names") or [])
            group["names_total"] = len(names)
            group["names"] = names if max_names is None else names[:max_names]
            group["complete"] = len(group["names"]) == len(names)
            complete = complete and group["complete"]
    result: dict = {
        **_domain_output(domains),
        "query_type": "graph",
        "command": "entity_listing",
        "rows": rows,
        "complete": complete,
    }
    if name_filter is not None:
        result["name_filter"] = name_filter
    if type_values is not None:
        result["type_filter"] = type_values
        if entity_class:
            result["entity_class"] = entity_class
        if not any(g.get("names") for r in rows for g in r.get("typeGroups", [])):
            result.setdefault("warnings", []).append(
                "no entity has that type: spell it as `artmind query orient --domain D` lists it, "
                "or name a family its class declares")
    if count_all:
        count_cypher = f"""
        MATCH (n:Entity)
        WHERE {domain_predicate("n")} AND n.name IS NOT NULL AND {member_hidden("n")}
        RETURN count(DISTINCT n) AS total
        """
        count_rows = _run_read_query(count_cypher, {"domains": domains})
        result["total_entities"] = count_rows[0]["total"] if count_rows else 0
    return result


def validate_pattern_parameters(pattern: str, parameters: dict) -> None:
    if pattern not in PATTERN_REQUIRED_OPTIONS:
        raise ValueError(f"Unsupported graph query pattern: {pattern}")
    missing = [
        option
        for option in PATTERN_REQUIRED_OPTIONS[pattern]
        if not parameters.get(option)
        and not parameters.get(PATTERN_OPTION_ALTERNATIVES.get(option, ""))
    ]
    if missing:

        def _describe(name: str) -> str:
            alt = PATTERN_OPTION_ALTERNATIVES.get(name)
            return f"--{name} (or --{alt})" if alt else f"--{name}"

        raise ValueError(
            f"Missing required option(s) for {pattern}: "
            + ", ".join(_describe(name) for name in missing)
        )
    if parameters.get("mode") not in {None, "shortest", "all"}:
        raise ValueError("--mode must be 'shortest' or 'all'")
    if parameters.get("via") not in {None, "links", "mentions"}:
        raise ValueError("--via must be 'links' or 'mentions'")
    if parameters.get("degreeMode") not in {None, "relations", "mentions", "all"}:
        raise ValueError("--degreeMode must be 'relations', 'mentions', or 'all'")


def normalize_pattern_parameters(pattern: str, parameters: dict) -> dict:
    params = {key: value for key, value in parameters.items() if value not in (None, ())}
    for key in ("entityClass", "entityClass1", "entityClass2"):
        if key in params:
            params[key] = normalize_entity_class(params[key])
    if "entityNameList" in params:
        params["entityNameList"] = list(params["entityNameList"])
    if "entityIdList" in params:
        params["entityIdList"] = list(params["entityIdList"])
    if "topN" in params:
        params["topN"] = int(params["topN"])
    if "limit" in params:
        params["limit"] = int(params["limit"])
    if "offset" in params:
        params["offset"] = int(params["offset"])
    for key in ("maxConnections", "maxDocSources", "maxSourceDocuments", "maxListItems"):
        if key in params:
            params[key] = int(params[key])
    params.setdefault("mode", "shortest")
    return params


def _entity_selector(
    parameters: dict,
    cypher_params: dict,
    var: str,
    name_key: str = "entityName",
    id_key: str = "entityId",
) -> str:
    """WHERE fragment selecting an entity by exact id (preferred) or fuzzy name."""
    if parameters.get(id_key):
        cypher_params[id_key] = parameters[id_key]
        return f"{var}._id = ${id_key}"
    cypher_params[name_key] = parameters[name_key]
    return f"toLower({var}.name) CONTAINS toLower(${name_key})"


def _entity_list_selector(parameters: dict, cypher_params: dict, var: str) -> str:
    """WHERE fragment selecting entities by exact ids (preferred) or fuzzy names."""
    if parameters.get("entityIdList"):
        cypher_params["entityIdList"] = parameters["entityIdList"]
        return f"{var}._id IN $entityIdList"
    cypher_params["entityNameList"] = parameters["entityNameList"]
    return f"ANY(n IN $entityNameList WHERE toLower({var}.name) CONTAINS toLower(n))"


def _cap_list_with_total(items: "list[dict] | None", cap: int, sort_key) -> tuple[list[dict], int]:
    """Sort `items` by `sort_key`, cap to the first `cap`, return (capped, total)."""
    ordered = sorted(items or [], key=sort_key)
    return ordered[:cap], len(ordered)


def _bound_pattern_doc_lists(row: dict, max_doc_sources: int, max_source_documents: int) -> None:
    """Cap patterns 2/3/4's `doc_sources`/`source_documents` in place, adding
    `*_total` counts -- the same growth problem structural_metadata's
    Document `names` has, one level down: an entity mentioned in hundreds of
    documents collects a `source_documents` entry per document."""
    if "doc_sources" in row:
        capped, total = _cap_list_with_total(
            row["doc_sources"], max_doc_sources, lambda d: str(d.get("name") or d.get("id") or "")
        )
        row["doc_sources"], row["doc_sources_total"] = capped, total
    if "source_documents" in row:
        capped, total = _cap_list_with_total(
            row["source_documents"], max_source_documents, lambda d: str(d.get("name") or d.get("id") or "")
        )
        row["source_documents"], row["source_documents_total"] = capped, total


def _bound_pattern_connections(
    row: dict, max_connections: int, max_list_items: "int | None" = None
) -> None:
    """Cap patterns 3/4's `connections` in place, adding `connections_total`.

    Pattern4 additionally embeds each neighbour's own full properties under
    `connected_to.data` -- the same hub-entity list-growth problem
    entity_context's `_cap_entity_lists` already solves for the anchor
    entity, now applied to every neighbour still in the capped `connections`
    (a neighbour's own e.g. `recent_activity` list, multiplied across every
    edge, is what made pattern4 the worst offender of the patterns checked).
    """
    capped, total = _cap_list_with_total(
        row.get("connections"),
        max_connections,
        lambda c: (str((c.get("target") or c.get("connected_to") or {}).get("name") or ""), str(c.get("rel_type") or "")),
    )
    if max_list_items is not None:
        for conn in capped:
            connected_to = conn.get("connected_to")
            data = connected_to.get("data") if connected_to else None
            if isinstance(data, dict):
                capped_data, truncated = _cap_entity_lists(data, max_list_items)
                connected_to["data"] = capped_data
                if truncated:
                    connected_to["truncated_properties"] = truncated
    row["connections"], row["connections_total"] = capped, total


# The document summary (spec 2026-11-01 §1.5), one per matched document:
# --documentName is a substring match and can match several.
_PATTERN10_SUMMARIES = """
UNWIND $docIds AS did
OPTIONAL MATCH (s:DocSummary {id: did + ':summary'})
RETURN did AS doc_id, s.text AS summary
"""


def _schema_file_stamp(path) -> tuple | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


@functools.lru_cache(maxsize=256)
def _declared_order_cached(name: str, schemas_dir: str, stamps: tuple) -> dict[str, tuple[str, ...]]:
    """The parsed declared order of one schema; `stamps` (the schema file's and its parent's
    mtime and size) is in the key only so that an edit to either reloads it."""
    from pathlib import Path

    from artmind.observations import declared_property_order
    from artmind.temporal import load_schema

    order = declared_property_order(load_schema(name, schemas_dir=Path(schemas_dir)), include_temporal=False,
                                    include_own=False)
    return {c: tuple(keys) for c, keys in order.items()}


def _declared_orders(names, schemas_dir=None) -> tuple[dict[str, dict[str, list[str]]], list[str]]:
    """({domain: {class: declared non-temporal keys, required first}}, warnings) for brief rows,
    read from this machine's schemas (spec 2026-11-15 §5). `names` are the `_domain`s the rows
    carry, so only those schemas are read. A child domain's classes come from its own (leaf)
    schema only: a row's `_domain` is the leaf it was extracted under, and the root's classes are
    not merged in. A schema that cannot be read or parsed gives no orders for its domain (its rows
    carry no `properties`) and one warning; the query itself never fails on it."""
    from pathlib import Path

    import paths

    directory = Path(schemas_dir) if schemas_dir is not None else Path(paths.DOMAIN_SCHEMAS_DIR)
    out: dict = {}
    warnings: list[str] = []
    for name in sorted({str(n) for n in names if n}):
        files = [directory / f"{name}_schema.yaml"]
        if "." in name:
            files.append(directory / f"{name.rsplit('.', 1)[0]}_schema.yaml")
        try:
            order = _declared_order_cached(name, str(directory), tuple(_schema_file_stamp(f) for f in files))
        except Exception as exc:  # a YAML error, an unreadable file, a malformed schema
            logger.warning(f"brief rows: {name}: schema unreadable: {exc}")
            warnings.append(f"{name}: schema unreadable; brief rows carry no declared properties")
            continue
        out[name] = {c: list(keys) for c, keys in order.items()}
    return out, warnings


def _declared_for(orders: dict, entity: dict | None) -> list[str] | None:
    """The declared key order for a brief row's entity (`_domain`, `entity_class`), or None
    (no `_domain`, an unknown domain or class)."""
    entity = entity or {}
    return (orders.get(entity.get("_domain") or "") or {}).get(entity.get("entity_class") or "")


def _row_domains(rows) -> set[str]:
    return {(r.get("entityData") or {}).get("_domain") for r in rows if isinstance(r, dict)} - {None, ""}


def _bound_pattern_rows(pattern: str, rows: list[dict], params: dict) -> list[dict]:
    """Apply the per-pattern output caps described atop PATTERN_MAX_DOC_SOURCES."""
    if pattern in ("pattern2", "pattern3", "pattern4"):
        max_doc_sources = params.get("maxDocSources", PATTERN_MAX_DOC_SOURCES)
        max_source_documents = params.get("maxSourceDocuments", PATTERN_MAX_SOURCE_DOCUMENTS)
        max_connections = params.get("maxConnections", PATTERN_MAX_CONNECTIONS)
        max_list_items = params.get("maxListItems", PATTERN4_MAX_LIST_ITEMS) if pattern == "pattern4" else None
        for row in rows:
            _bound_pattern_doc_lists(row, max_doc_sources, max_source_documents)
            if pattern in ("pattern3", "pattern4"):
                _bound_pattern_connections(row, max_connections, max_list_items)
    return rows


def _pattern_query(pattern: str, parameters: dict) -> tuple[str, dict]:
    """Patterns 1-9 no longer accept `--asOf` (Phase 4) — the projection is
    current by construction, so there is nothing "in force by a date" left to
    filter an Entity match to. Only pattern10 keeps it; see that branch for
    what it now means with the History-label split in place.
    """
    if pattern == "pattern1":
        label = parameters["entityClass"]
        return (
            f"""
            MATCH (e:{label})
            WHERE {domain_predicate("e")}
              AND ($types IS NULL OR {type_predicate("e")})
            WITH e ORDER BY e.name
            WITH collect(e) AS hits
            WITH size(hits) AS _rowsTotal, hits[0..$limit] AS page
            UNWIND page AS e
            RETURN e {{.*, label: labels(e)}} AS entityData, _rowsTotal
            """,
            {"domains": parameters["domains"], "limit": parameters.get("limit", 200),
             "types": parameters.get("types")},
        )
    # Patterns 2/3/4 return `source_documents` for an answer's Sources list,
    # joined on the observation's `doc_id` rather than through its chunk: a
    # table2graph observation has no EXTRACTED_FROM chunk, only the doc_id of
    # its table's :Document (whose path is the spreadsheet).
    if pattern == "pattern2":
        cypher_params = {"domains": parameters["domains"]}
        selector = _entity_list_selector(parameters, cypher_params, "e")
        return (
            f"""
            MATCH (e:Entity)
            WHERE {domain_predicate("e")}
              AND {selector}
            OPTIONAL MATCH (e)-[:AGGREGATES]->(o:Observation)
            OPTIONAL MATCH (o)-[:EXTRACTED_FROM]->(chunk:DocChunk)
            OPTIONAL MATCH (sd:Document {{id: o.doc_id}})
            WITH e, collect(DISTINCT chunk {{ .id, .name, .doc_id, ._domain, source_type: 'document' }}) AS doc_sources,
                 collect(DISTINCT sd {{ .id, .name, .path, .source_path, ._domain }}) AS source_documents
            RETURN e {{.*, label: labels(e)}} AS entityData,
                   doc_sources, source_documents
            ORDER BY entityData.name
            """,
            cypher_params,
        )
    if pattern == "pattern3":
        cypher_params = {"domains": parameters["domains"]}
        selector = _entity_list_selector(parameters, cypher_params, "e")
        return (
            f"""
            MATCH (e:Entity)
            WHERE {domain_predicate("e")}
              AND {selector}
            OPTIONAL MATCH (e)-[r:RELATES_TO]-(t:Entity)
            WHERE {domain_predicate("t")}
            WITH e, collect(CASE WHEN r IS NULL THEN NULL ELSE {{
              rel_type: r.rel_type,
              role: r.role, derivation: coalesce(r._derivation, 'stated'),
              properties: {{observation_count: r.observation_count, doc_count: size(coalesce(r.doc_ids, [])),
                            stated_count: r.stated_count, inferred_count: r.inferred_count}},
              target: {{name: t.name, label: labels(t)}}
            }} END) AS connections
            OPTIONAL MATCH (e)-[:AGGREGATES]->(o:Observation)
            OPTIONAL MATCH (o)-[:EXTRACTED_FROM]->(chunk:DocChunk)
            OPTIONAL MATCH (sd:Document {{id: o.doc_id}})
            WITH e, connections, collect(DISTINCT chunk {{ .id, .name, .doc_id, ._domain, source_type: 'document' }}) AS doc_sources,
                 collect(DISTINCT sd {{ .id, .name, .path, .source_path, ._domain }}) AS source_documents
            RETURN properties(e) AS entityData, connections, doc_sources, source_documents
            ORDER BY entityData.name
            """,
            cypher_params,
        )
    if pattern == "pattern4":
        label = parameters["entityClass"]
        cypher_params = {"domains": parameters["domains"]}
        selector = _entity_selector(parameters, cypher_params, "e")
        return (
            f"""
            MATCH (e:{label})
            WHERE {domain_predicate("e")}
              AND {selector}
            OPTIONAL MATCH (e)-[r:RELATES_TO]-(t:Entity)
            WHERE {domain_predicate("t")}
            WITH e, collect(CASE WHEN r IS NULL THEN NULL ELSE {{
              rel_type: r.rel_type,
              role: r.role, derivation: coalesce(r._derivation, 'stated'),
              rel_properties: {{observation_count: r.observation_count, doc_count: size(coalesce(r.doc_ids, [])),
                                stated_count: r.stated_count, inferred_count: r.inferred_count}},
              connected_to: {{label: labels(t), data: properties(t)}}
            }} END) AS connections
            OPTIONAL MATCH (e)-[:AGGREGATES]->(o:Observation)
            OPTIONAL MATCH (o)-[:EXTRACTED_FROM]->(chunk:DocChunk)
            OPTIONAL MATCH (sd:Document {{id: o.doc_id}})
            WITH e, connections, collect(DISTINCT chunk {{ .id, .name, .doc_id, ._domain, source_type: 'document' }}) AS doc_sources,
                 collect(DISTINCT sd {{ .id, .name, .path, .source_path, ._domain }}) AS source_documents
            RETURN properties(e) AS entityData, connections, doc_sources, source_documents
            ORDER BY entityData.name
            """,
            cypher_params,
        )
    if pattern == "pattern5":
        label1 = parameters["entityClass1"]
        label2 = parameters["entityClass2"]
        cypher_params = {"domains": parameters["domains"]}
        selector1 = _entity_selector(parameters, cypher_params, "e", "entityName1", "entityId1")
        selector2 = _entity_selector(parameters, cypher_params, "t", "entityName2", "entityId2")
        # Flatten to a genuinely interleaved [node, rel, node, rel, ..., node]
        # list via reduce — a plain list comprehension here would nest each
        # [node, rel] pair as its own sub-list instead of flattening it.
        interleave = """
                  reduce(acc = [{label: labels(nodes(p)[0]), data: properties(nodes(p)[0])}],
                    i IN range(0, length(p)-1) |
                    acc + [
                      {rel: type(relationships(p)[i]), data: properties(relationships(p)[i])},
                      {label: labels(nodes(p)[i+1]), data: properties(nodes(p)[i+1])}
                    ]
                  ) AS interleavedPath"""
        if parameters["mode"] == "all":
            return (
                f"""
                MATCH (e:{label1}), (t:{label2})
                WHERE {domain_predicate("e")}
                  AND {domain_predicate("t")}
                  AND {selector1}
                  AND {selector2}
                // Pin one deterministic endpoint pair before enumerating paths:
                // name selectors can fan out to many (e, t) pairs, and all-paths
                // enumeration to depth 5 is exponential per pair. With exact ids
                // (the resolution protocol's normal case) this is a no-op.
                WITH e, t
                ORDER BY e._id, t._id
                LIMIT 1
                MATCH p = (e)-[*1..5]-(t)
                WHERE all(x IN nodes(p) WHERE x:Entity)
                WITH p
                ORDER BY length(p) ASC
                LIMIT 3
                RETURN {interleave}
                """,
                cypher_params,
            )
        return (
            f"""
            MATCH p = shortestPath((e:{label1})-[*..5]-(t:{label2}))
            WHERE {domain_predicate("e")}
              AND {domain_predicate("t")}
              AND {selector1}
              AND {selector2}
              AND all(x IN nodes(p) WHERE x:Entity)
            RETURN {interleave}
            """,
            cypher_params,
        )
    if pattern == "pattern6":
        cypher_params = {"domains": parameters["domains"]}
        selector1 = _entity_selector(parameters, cypher_params, "e1", "entityName1", "entityId1")
        selector2 = _entity_selector(parameters, cypher_params, "e2", "entityName2", "entityId2")
        return (
            f"""
            MATCH (e1:Entity)-[r:RELATES_TO]-(e2:Entity)
            WHERE {domain_predicate("e1")}
              AND {domain_predicate("e2")}
              AND {selector1}
              AND {selector2}
            RETURN r.rel_type AS relType,
                   r.role AS role, coalesce(r._derivation, 'stated') AS derivation,
                   properties(r) AS relProps,
                   startNode(r).name AS fromEntity,
                   endNode(r).name AS toEntity,
                   labels(startNode(r)) AS fromLabels,
                   labels(endNode(r)) AS toLabels
            ORDER BY relType, fromEntity, toEntity
            """,
            cypher_params,
        )
    if pattern == "pattern7":
        search_term = sanitize_lucene_query(parameters["searchTerm"])
        if not search_term:
            raise ValueError("--searchTerm contains no searchable text")
        limit = parameters.get("limit", 10)
        if not 1 <= limit <= PATTERN7_MAX_LIMIT:
            raise ValueError(f"--limit must be between 1 and {PATTERN7_MAX_LIMIT}")
        # Count before slicing (the default --limit 10 silently turned an
        # enumeration into a top-10, study P21), and name the documents each
        # entity was observed in so a caller can cite them (P24).
        return (
            f"""
            CALL db.index.fulltext.queryNodes('entity_name_ft', $searchTerm, {{limit: $countCap}})
            YIELD node AS e, score AS ftScore
            WITH collect({{e: e, s: ftScore}}) AS raw
            WITH size(raw) AS _rawHits, [h IN raw WHERE {domain_predicate("h.e")}] AS kept
            // An empty UNWIND drops the row, so an empty result carries one null-entity row to keep _rowsTotal/_rawHits.
            UNWIND CASE WHEN size(kept) = 0 THEN [null] ELSE kept END AS hit
            // A link member (SAME_AS -> canonical, P7b) stands as its canonical: one row, best score.
            WITH _rawHits, hit.e AS h, hit.s AS ftScore
            WITH _rawHits, {canonical_of("h")} AS e, ftScore
            WITH _rawHits, e, max(ftScore) AS ftScore
            ORDER BY ftScore DESC, e.name
            WITH _rawHits, collect(e) AS hits
            WITH _rawHits, size(hits) AS _rowsTotal, hits[0..$limit] AS page
            UNWIND CASE WHEN size(page) = 0 THEN [-1] ELSE range(0, size(page) - 1) END AS i
            WITH _rawHits, _rowsTotal, i, CASE WHEN i < 0 THEN null ELSE page[i] END AS e
            CALL (e) {{
              // table2graph entities have no EXTRACTED_FROM chunk, so their documents is [].
              OPTIONAL MATCH {members_pattern("e", "x")}-[:AGGREGATES]->(:Observation)-[:EXTRACTED_FROM]->(:DocChunk)-[:PART_OF]->(d:Document)
              WHERE {domain_predicate("d")} AND {member_of("x", "e")}
              WITH DISTINCT d
              ORDER BY d.name
              RETURN collect(d {{ .id, .name, .path }})[0..3] AS documents, count(d) AS document_count
            }}
            RETURN e {{.*, label: labels(e)}} AS entityData, documents, document_count, _rowsTotal, _rawHits
            ORDER BY i
            """,
            {
                "domains": parameters["domains"],
                "searchTerm": search_term,
                "limit": limit,
                "countCap": PATTERN7_COUNT_CAP,
            },
        )
    if pattern == "pattern8":
        label = parameters["entityClass"]
        cypher_params = {"domains": parameters["domains"]}
        selector = _entity_selector(parameters, cypher_params, "t")
        cypher_params["limit"] = parameters.get("limit", PATTERN8_DEFAULT_LIMIT)
        cypher_params["offset"] = parameters.get("offset", 0)
        if parameters.get("via") == "mentions":
            # With the user's question (its embedding), the rows that answer it come first:
            # a hub anchor co-mentions hundreds of entities, and a page of an alphabetical
            # cut shows none of the ones the question is about. Without it the order is as
            # before (linked, shared chunks, name).
            ranked = parameters.get("queryVector") is not None
            if ranked:
                cypher_params["queryVector"] = parameters["queryVector"]
            score_with = (
                ", coalesce(CASE WHEN e.embedding IS NULL THEN null "
                "ELSE vector.similarity.cosine(e.embedding, $queryVector) END, -1.0) AS question_score"
                if ranked else ""
            )
            order = ("ORDER BY question_score DESC, linked DESC, shared_chunks DESC, e.name, e._id" if ranked
                     else "ORDER BY linked DESC, shared_chunks DESC, e.name, e._id")
            score_carry = ", question_score" if ranked else ""
            # Co-mention: entities whose observations came from the same chunks as
            # any matched anchor's, whether or not a RELATES_TO edge joins them.
            return (
                f"""
            MATCH (t:Entity)
            WHERE {domain_predicate("t")}
              AND {selector}
            WITH collect(t) AS anchors
            CALL (anchors) {{
              UNWIND anchors AS t
              MATCH (t)-[:AGGREGATES]->(:Observation)-[:EXTRACTED_FROM]->(c:DocChunk)
              WITH DISTINCT c
              RETURN collect(c) AS allChunks
            }}
            WITH anchors, allChunks[0..{PATTERN8_MENTIONS_CHUNK_CAP}] AS chunkSet, size(allChunks) AS chunksTotal
            CALL (anchors, chunkSet) {{
              UNWIND chunkSet AS c
              MATCH (c)<-[:EXTRACTED_FROM]-(:Observation)<-[:AGGREGATES]-(e:{label})
              WHERE NOT e IN anchors
                AND {domain_predicate("e")}
              WITH e, count(DISTINCT c) AS shared
              RETURN collect({{e: e, shared: shared}}) AS found
            }}
            WITH anchors, chunkSet, chunksTotal, found, size(found) AS total
            UNWIND found AS f
            WITH anchors, chunkSet, chunksTotal, total, f.e AS e, f.shared AS shared_chunks
            WITH anchors, chunkSet, chunksTotal, total, e, shared_chunks,
                 EXISTS {{ MATCH (e)-[:RELATES_TO]-(a) WHERE a IN anchors }} AS linked{score_with}
            {order}
            SKIP $offset
            LIMIT $limit
            CALL (e, chunkSet) {{
              MATCH (e)-[:AGGREGATES]->(:Observation)-[:EXTRACTED_FROM]->(c:DocChunk)
              WHERE c IN chunkSet
              OPTIONAL MATCH (c)-[:PART_OF]->(d:Document)
              WITH collect(DISTINCT c.id) AS cids, collect(DISTINCT d.name) AS dnames
              CALL (cids) {{
                UNWIND cids AS x
                WITH x ORDER BY x
                RETURN collect(x)[0..5] AS chunk_ids
              }}
              CALL (dnames) {{
                UNWIND dnames AS x
                WITH x ORDER BY x
                RETURN collect(x)[0..5] AS documents
              }}
              RETURN chunk_ids, documents, size(dnames) AS documents_total
            }}
            RETURN e {{.*, label: labels(e)}} AS entityData,
                   linked, shared_chunks, chunk_ids, documents, documents_total,
                   size(anchors) AS _anchors, chunksTotal AS _chunksTotal, total AS _rowsTotal{score_carry}
            {order}
            """,
                cypher_params,
            )
        match_clause = f"""
            MATCH (e:{label})-[r:RELATES_TO]-(t:Entity)
            WHERE {domain_predicate("e")}
              AND {domain_predicate("t")}
              AND {selector}"""
        return (
            f"""
            CALL () {{
            {match_clause}
              RETURN count(r) AS total
            }}
            {match_clause}
            RETURN e {{.*, label: labels(e)}} AS entityData,
                   r.rel_type AS relType,
                   r.role AS role, coalesce(r._derivation, 'stated') AS derivation,
                   r {{.rel_type, .observation_count, .role, .stated_count, .inferred_count,
                      derivation: coalesce(r._derivation, 'stated'),
                      doc_count: size(coalesce(r.doc_ids, []))}} AS relProps,
                   total AS _rowsTotal
            ORDER BY e.name, relType, e._id, elementId(r)
            SKIP $offset
            LIMIT $limit
            """,
            cypher_params,
        )
    if pattern == "pattern9":
        label = parameters["entityClass"]
        degree_mode = parameters.get("degreeMode", "relations")
        if degree_mode == "mentions":
            # mentions: how often sources mention the entity — via the
            # projection's own AGGREGATES edge to the observations that fed
            # it, one hop further to their source chunks.
            degree_body = """
            OPTIONAL MATCH (e)-[r1:AGGREGATES]->(:Observation)-[:EXTRACTED_FROM]->(:DocChunk)
            WITH e, count(DISTINCT r1) AS degree
            """
        else:
            # relations: entity-entity connectivity (neighbor domain-scoped like
            # every other entity match); all: every edge including structural ones.
            degree_match = {
                "relations": f'OPTIONAL MATCH (e)-[r:RELATES_TO]-(t:Entity) WHERE {domain_predicate("t")}',
                "all": "OPTIONAL MATCH (e)-[r]-()",
            }[degree_mode]
            degree_body = f"""
            {degree_match}
            WITH e, count(r) AS degree
            """
        return (
            f"""
            MATCH (e:{label})
            WHERE {domain_predicate("e")}
            {degree_body}
            RETURN e {{.*, label: labels(e), degree: degree}} AS entityData
            ORDER BY degree DESC, e.name
            LIMIT $topN
            """,
            {"domains": parameters["domains"], "topN": parameters.get("topN", 5)},
        )
    if pattern == "pattern10":
        # `--includeHistory` (with `--asOf` as its alias, Phase 4) is a presence
        # flag, not a point in time. Chunks carry no valid-time of their own
        # (never stamped at ingest -- a chunk's currency is entirely a function
        # of its document's), so there is no date to compare against; what the
        # label swap DOES give this pattern is a real history pool to reach
        # into. Without the flag: only the document's CURRENT self (:Document)
        # and CURRENT chunks (:DocChunk), as always. With it (or --asOf, any
        # value): also reach :DocumentHistory / :DocChunkHistory, so a retired
        # document and its retired/superseded chunks become visible too.
        # Coarser than "in force by T" elsewhere, and said so in the CLI help
        # rather than implied.
        # `--knownAsOf` is the one point in time this pattern honours: record
        # time, so it reaches both labels and keeps the chunks the graph held then.
        known_as_of = parameters.get("knownAsOf")
        include_history = bool(parameters.get("includeHistory") or parameters.get("asOf") or known_as_of)
        chunk_known = f" AND {known_predicate('c')}" if known_as_of else ""
        approx_return = ", c._record_time_approx AS _approx" if known_as_of else ""
        doc_return = (
            "d { .id, .name, .path, .source_path, ._domain, valid_from: d._valid_from, valid_to: d._valid_to, .superseded_by, "
            + supersedes_field("d") + " } AS document"
        )
        chunk_return = "c { .id, .name, .doc_id, ._domain, valid_to: c._valid_to, .text } AS chunk"
        # A long document can hold hundreds of chunks, each carrying its own
        # `.text` -- unlike structural_metadata/entity_listing's short names,
        # not something to pull across the wire in full just to slice it in
        # Python. Collected into {d, c} pairs and sliced here instead, with
        # `_rowsTotal` riding along on every surviving row (execute_pattern
        # lifts it out to a top-level `rows_total`) -- one pass, no second
        # full-document fetch to get the exact count.
        if include_history:
            cypher = f"""
            CALL () {{
              MATCH (d:Document)
              WHERE {domain_predicate("d")} AND toLower(d.name) CONTAINS toLower($documentName)
              RETURN d
            UNION
              MATCH (d:DocumentHistory)
              WHERE {domain_predicate("d")} AND toLower(d.name) CONTAINS toLower($documentName)
              RETURN d
            }}
            WITH d
            MATCH (c)-[:PART_OF]->(d)
            WHERE (c:DocChunk OR c:DocChunkHistory){chunk_known}
            WITH d, c
            ORDER BY c.id
            WITH collect({{d: d, c: c}}) AS pairs
            WITH pairs, size(pairs) AS _rowsTotal
            UNWIND pairs[$offset..$offset + $limit] AS pair
            WITH pair.d AS d, pair.c AS c, _rowsTotal
            RETURN {doc_return}, {chunk_return}, _rowsTotal{approx_return}
            """
        else:
            cypher = f"""
            MATCH (d:Document)
            WHERE {domain_predicate("d")} AND toLower(d.name) CONTAINS toLower($documentName)
            MATCH (c:DocChunk)-[:PART_OF]->(d)
            WITH d, c
            ORDER BY c.id
            WITH collect({{d: d, c: c}}) AS pairs
            WITH pairs, size(pairs) AS _rowsTotal
            UNWIND pairs[$offset..$offset + $limit] AS pair
            WITH pair.d AS d, pair.c AS c, _rowsTotal
            RETURN {doc_return}, {chunk_return}, _rowsTotal
            """
        return (
            cypher,
            {
                "domains": parameters["domains"],
                "documentName": parameters["documentName"],
                "limit": parameters.get("limit", PATTERN10_DEFAULT_LIMIT),
                "offset": parameters.get("offset", 0),
                **({"knownAsOf": known_as_of} if known_as_of else {}),
            },
        )
    raise ValueError(f"Unsupported graph query pattern: {pattern}")


#: Patterns that take `--shape brief` (entity rows; the others return relationship rows).
BRIEF_PATTERNS = frozenset({"pattern1", "pattern2", "pattern7", "pattern8"})


def _question_vector_for_mentions(question: str | None, parameters: dict) -> None:
    """For `pattern8 --via mentions` with a question, add its embedding as `queryVector` so
    the co-mentioned rows are ranked by it. An embedder failure leaves the order as it was and
    says so in the result's warnings (`parameters["_rank_warning"]`)."""
    if not question or parameters.get("via") != "mentions":
        return
    try:
        from artmind.vector_query import embed_question

        parameters["queryVector"] = embed_question(question)
    except Exception:  # noqa: BLE001 - ranking is a refinement; the rows still come
        parameters["_rank_warning"] = (
            "the question could not be embedded, so the co-mentions are not ranked by it")


def execute_pattern(
    domains: "str | Sequence[str]",
    pattern: str,
    question: str | None = None,
    as_of: str | None = None,
    shape: str = "full",
    **parameters,
) -> dict:
    if shape not in ("brief", "full"):
        raise ValueError("--shape must be one of brief, full")
    rank_warning = None
    if pattern == "pattern8":
        _question_vector_for_mentions(question, parameters)
        rank_warning = parameters.pop("_rank_warning", None)
    if shape == "brief" and pattern not in BRIEF_PATTERNS:
        raise ValueError(f"--shape brief is not available for {pattern}")
    domains = normalize_domains(domains)
    as_of = resolve_as_of(as_of)
    requested_type = parameters.pop("type", None)
    if requested_type:
        if pattern != "pattern1":
            raise ValueError(f"--type is not available for {pattern}")
        parameters["types"] = resolve_type_filter(domains, requested_type, parameters.get("entityClass"))
    if parameters.get("knownAsOf") is not None:
        if pattern != "pattern10":
            raise ValueError(f"--knownAsOf is not available for {pattern}")
        parameters["knownAsOf"] = resolve_known_as_of(parameters["knownAsOf"])
    params = normalize_pattern_parameters(pattern, {"domains": domains, "asOf": as_of, **parameters})
    validate_pattern_parameters(pattern, params)
    cypher, cypher_params = _pattern_query(pattern, params)
    output_parameters = {
        key: value
        for key, value in params.items()
        if key not in ("domains", "queryVector") and value is not None
    }
    if params.get("queryVector") is not None:
        output_parameters["ranked_by_question"] = True
    try:
        raw_rows = _run_read_query(cypher, cypher_params)
    except TransientError as exc:
        if "Memory" in str(exc) or "memory" in str(exc):
            raise click.ClickException(
                "the anchor has too many mentions to list in one query; narrow with --entityClass "
                "or use entity-context"
            ) from exc
        raise
    rows = strip_internal_props(raw_rows)
    # pattern8/pattern10 ride an exact total count along on every row (as
    # `_rowsTotal`, computed in the same Cypher pass as the capped rows, so
    # getting it costs no second full fetch) -- lifted here to a top-level
    # `rows_total` rather than left duplicated on each row.
    rows_total = None
    raw_hits = None
    anchors_matched = None
    chunks_total = None
    approx_count = 0
    for row in rows:
        if isinstance(row, dict) and "_approx" in row:
            approx_count += bool(row.pop("_approx"))
        if isinstance(row, dict) and "_rowsTotal" in row:
            rows_total = row.pop("_rowsTotal")
        if isinstance(row, dict) and "_rawHits" in row:
            raw_hits = row.pop("_rawHits")
        if isinstance(row, dict) and "_chunksTotal" in row:
            chunks_total = row.pop("_chunksTotal")
        if isinstance(row, dict) and "_anchors" in row:
            anchors_matched = row.pop("_anchors")
    if pattern == "pattern1" and rows_total is None:
        rows_total = 0  # an empty UNWIND returns no row, so no total rides along
    if pattern == "pattern7":
        if rows_total is None:
            rows_total = 0
        # An empty page still returns one row (entityData null) so the counts
        # survive; it is not a result.
        rows = [r for r in rows if not (isinstance(r, dict) and r.get("entityData") is None)]
    if pattern == "pattern10":
        docs: dict[str, dict] = {}
        for row in rows:
            doc = row.get("document") if isinstance(row, dict) else None
            if isinstance(doc, dict) and doc.get("id") and doc["id"] not in docs:
                docs[doc["id"]] = {"doc_id": doc["id"], "name": doc.get("name"), "summary": None}
        if docs:
            for rec in _run_read_query(_PATTERN10_SUMMARIES, {"docIds": list(docs)}):
                if rec.get("doc_id") in docs:
                    docs[rec["doc_id"]]["summary"] = rec.get("summary")
        summaries = list(docs.values())
    else:
        summaries = None
    for r in rows:  # a count that is absent is left out, like entity-context's
        if not isinstance(r, dict):
            continue
        for conn in r.get("connections") or []:
            if isinstance(conn, dict):
                for key in ("properties", "rel_properties"):
                    bag = conn.get(key)
                    if isinstance(bag, dict):
                        for k in ("stated_count", "inferred_count"):
                            if bag.get(k) is None:
                                bag.pop(k, None)
        bag = r.get("relProps")
        if isinstance(bag, dict):
            for k in ("stated_count", "inferred_count"):
                if k in bag and bag[k] is None:
                    bag.pop(k)
    for r in rows:  # a part entity says where it sits; the text stays with `query part`
        place = part_place(r.get("entityData")) if isinstance(r, dict) else None
        if place:
            r["part"] = place
    rows = _bound_pattern_rows(pattern, rows, params)
    if shape == "brief":
        from artmind import brief

        orders, schema_warnings = _declared_orders(_row_domains(rows))
        rows = [brief.pattern_row(pattern, r, _declared_for(orders, r.get("entityData"))) for r in rows]
        output_parameters["shape"] = "brief"
    else:
        schema_warnings = []
    result = {
        **_domain_output(domains),
        "query_type": "graph",
        "command": "pattern",
        "pattern": pattern,
        "question": question,
        "parameters": output_parameters,
        "rows": rows,
    }
    if schema_warnings:
        result["warnings"] = [*(result.get("warnings") or []), *schema_warnings]
    approx_warning = approximate_record_time_warning(approx_count)
    if approx_warning:
        result["warnings"] = [*(result.get("warnings") or []), approx_warning]
    if summaries is not None:
        result["summaries"] = summaries
    if rows_total is not None:
        result["rows_total"] = rows_total
        result["truncated"] = rows_total > len(rows)
    if pattern in ("pattern7", "pattern8"):
        result["complete"] = rows_total is not None and rows_total <= len(rows)
    if pattern == "pattern7":
        # When rows_total_capped is true, rows_total is a lower bound, so
        # truncated/next can be silent even though more matches exist.
        result["rows_total_capped"] = raw_hits is not None and raw_hits >= PATTERN7_COUNT_CAP
        if result["rows_total_capped"]:
            result["complete"] = False
            result["warnings"] = [
                *(result.get("warnings") or []),
                f"pattern7 matched more than {PATTERN7_COUNT_CAP} entities; narrow --searchTerm or --domain",
            ]
    if chunks_total is not None and chunks_total > PATTERN8_MENTIONS_CHUNK_CAP:
        result["complete"] = False
        result["warnings"] = [
            *(result.get("warnings") or []),
            f"anchor appears in {chunks_total} chunks; listed co-mentions from the first "
            f"{PATTERN8_MENTIONS_CHUNK_CAP}",
        ]
    if rank_warning:
        result["warnings"] = [*(result.get("warnings") or []), rank_warning]
    if pattern == "pattern8" and anchors_matched and anchors_matched > 1 and not params.get("entityId"):
        result["warnings"] = [
            *(result.get("warnings") or []),
            f"--entityName matched {anchors_matched} entities; using all of them \u2014 pass --entityId for one",
        ]
    if shape == "brief":
        from artmind import brief

        hint = brief.entity_hint(domains, rows)
        result["next"] = f"{result['next']}; {hint}" if result.get("next") else hint
    return result


def execute_pattern8_all(domains, question=None, **parameters) -> dict:
    """pattern8 paged by `limit` until `rows_total`, at most ALL_CAP rows."""
    limit = int(parameters.pop("limit", PATTERN8_DEFAULT_LIMIT))
    if limit <= 0:
        raise ValueError("--limit must be positive with --all")
    parameters.pop("offset", None)
    rows: list = []
    result: dict = {}
    warnings: list[str] = []
    offset = 0
    while True:
        page = execute_pattern(domains, "pattern8", question=question, limit=limit, offset=offset, **parameters)
        if not result:
            result = page
        elif page.get("rows_total") != result.get("rows_total") and "the graph changed while paging" not in warnings:
            warnings.append("the graph changed while paging")
        rows.extend(page["rows"])
        total = result.get("rows_total") or 0
        offset += limit
        if not page["rows"] or len(rows) >= min(total, ALL_CAP):
            break
    total = result.get("rows_total") or 0
    rows = rows[:ALL_CAP]
    if total > ALL_CAP:
        warnings.append(
            f"showing {ALL_CAP} of {total}; narrow with --entityName/--entityId or another --entityClass"
        )
    result["rows"] = rows
    result["parameters"]["limit"] = limit
    result["truncated"] = total > len(rows)
    result["complete"] = len(rows) == total and not any("changed" in w for w in warnings)
    if warnings:
        result["warnings"] = [*(result.get("warnings") or []), *warnings]
    return result


def pattern10_history_matches(domains: "str | Sequence[str]", document_name: str, limit: int = 5) -> list[str]:
    """Names of RETIRED documents matching a pattern10 --documentName (spec
    2026-10-22 §5.4.3). Asked only after the current-only query found nothing,
    so a caller holding a retired name learns to add --includeHistory
    (query-routing study Q10). Fetches limit + 1 names so the caller can tell
    "exactly limit" from "more than limit"; it shows at most `limit`."""
    domains = normalize_domains(domains)
    rows = _run_read_query(
        f"""
        MATCH (d:DocumentHistory)
        WHERE {domain_predicate("d")} AND toLower(d.name) CONTAINS toLower($documentName)
        RETURN DISTINCT d.name AS name
        ORDER BY name
        LIMIT $limit
        """,
        {"domains": domains, "documentName": document_name, "limit": limit + 1},
    )
    return [r["name"] for r in rows if r.get("name")]


def _chunks_query(expand: int, as_of: str | None, scoped: bool = True) -> str:
    """Cypher for chunks_by_id. expand > 0 adds a same-document neighbor window.

    scoped=False (no --domain) drops the domain predicate: the lookup is by chunk id.
    """
    asof_c = f"\n      AND {valid_predicate('c')}" if as_of else ""
    domain_c = f"\n      AND {domain_predicate('c')}" if scoped else ""
    neighbor_call = ""
    neighbor_return = ""
    if expand > 0:
        # Chunk sequence is encoded in the id ({doc_id}_{seq:03d}, zero-padded
        # so lexical order == reading order; names like "Chunk 16/38" do NOT
        # sort correctly). The ±N window is computed over the document's
        # chunks sorted by id.
        neighbor_call = f"""
    CALL (c) {{
      MATCH (s:DocChunk {{doc_id: c.doc_id}})
      WITH c, s
      ORDER BY s.id
      WITH c, collect(s) AS sibs
      WITH sibs, coalesce([i IN range(0, size(sibs)-1) WHERE sibs[i].id = c.id][0], -1) AS idx
      RETURN [j IN range(idx - $expand, idx + $expand)
              WHERE idx >= 0 AND j >= 0 AND j < size(sibs) AND j <> idx
              | {{id: sibs[j].id, name: sibs[j].name, valid_to: sibs[j]._valid_to, text: sibs[j].text}}] AS neighbors
    }}"""
        neighbor_return = ",\n           neighbors"
    return f"""
    MATCH (c:DocChunk)
    WHERE c.id IN $chunkIds{domain_c}{asof_c}
    OPTIONAL MATCH (c)-[:PART_OF]->(d:Document){neighbor_call}
    RETURN c {{ .id, .name, .doc_id, ._domain, .header_path, valid_from: c._valid_from, valid_to: c._valid_to, .text }} AS chunk,
           d {{ .id, .name, .path, .source_path, ._domain, valid_from: d._valid_from, valid_to: d._valid_to, .superseded_by, {supersedes_field("d")},
                title: coalesce(d.title, d.name), date: d._valid_from,
                superseded: EXISTS {{ MATCH (:Document)-[:SUPERSEDES]->(d) }} }} AS document{neighbor_return}
    ORDER BY c.id
    """


def _brief_chunk_rows(rows: list[dict]) -> list[dict]:
    """`chunks --shape brief`: each row as `chunk` plus a `doc {id,title,domain,date,status}`."""
    from artmind import brief

    out = []
    for r in rows:
        d = r.get("document") or {}
        chunk = r.get("chunk") or {}
        row = {"chunk": chunk,
               "doc": brief.doc_ref(d.get("id") or chunk.get("doc_id"), d.get("title"), d.get("name"),
                                    d.get("_domain") or chunk.get("_domain"), d.get("date"), d.get("superseded"))}
        if "neighbors" in r:
            row["neighbors"] = r["neighbors"]
        out.append(row)
    return out


def chunks_by_id(
    domains: "str | Sequence[str] | None",
    chunk_ids: Sequence[str],
    expand: int = 0,
    as_of: str | None = None,
    *,
    shape: str = "full",
) -> dict:
    """Fetch chunk text by exact id — the deterministic grounding step for the
    chunk ids that patterns 2/3/4 return as doc_sources and conflicts return
    as evidence. expand=N also returns up to N adjacent chunks per hit from
    the same document.

    domains=None looks the ids up across every domain; the output's domains are
    then the ones the returned chunks carry. Given domains, the lookup is scoped to them."""
    if shape not in ("brief", "full"):
        raise ValueError("--shape must be one of brief, full")
    scoped = domains is not None
    domains = normalize_domains(domains) if scoped else []
    as_of = resolve_as_of(as_of)
    ids = [str(c).strip() for c in chunk_ids if str(c).strip()]
    if not ids:
        raise ValueError("At least one chunk id is required (--idList)")
    expand = int(expand)
    if expand < 0:
        raise ValueError("--expand must be >= 0")
    cypher = _chunks_query(expand, as_of, scoped=scoped)
    params = {
        "chunkIds": ids,
        **({"domains": domains} if scoped else {}),
        **({"expand": expand} if expand > 0 else {}),
        **({"asOf": as_of} if as_of else {}),
    }
    rows = _run_read_query(cypher, params)
    if not scoped:
        domains = sorted({str((r.get("chunk") or {}).get("_domain")) for r in rows
                          if (r.get("chunk") or {}).get("_domain")})
    if shape == "brief":
        rows = _brief_chunk_rows(rows)
    else:
        for r in rows:
            if isinstance(r.get("document"), dict):
                r["document"]["status"] = "superseded" if r["document"].pop("superseded", False) else "current"
    return {
        **_domain_output(domains),
        "query_type": "graph",
        "command": "chunks",
        "parameters": {"chunkIds": ids, "expand": expand, **({"asOf": as_of} if as_of else {}),
                       **({"shape": "brief"} if shape == "brief" else {})},
        "rows": rows,
    }


# entity_context output bounds. A hub entity (a person who appears in a
# thousand journal entries) aggregates hundreds of observations: unbounded, its
# dossier ran to ~270 KB -- 547 relationship edges each carrying its full
# chunk_ids/doc_ids lists, every list property at full length -- which agent
# harnesses truncate before the model reads the part that answers the question.
ENTITY_CONTEXT_MAX_CONNECTIONS = 25
ENTITY_CONTEXT_MAX_LIST_ITEMS = 10
ENTITY_CONTEXT_MAX_MORE_CHUNKS = 20
ENTITY_CONTEXT_MAX_SOURCE_DOCUMENTS = 10

# Projection bookkeeping that means nothing to a reader of the dossier.
_ENTITY_CONTEXT_DROPPED_PROPS = frozenset({"_observation_set_hash", "embedding_stale", "_name_src", "_name_embed_key"})


def _query_score(var: str) -> str:
    """Cosine of `var`'s embedding against $queryVector, null when either is
    missing -- an un-embedded node then ranks after every scored one rather
    than failing the query."""
    return (
        f"CASE WHEN $queryVector IS NULL OR {var}.embedding IS NULL THEN null "
        f"ELSE vector.similarity.cosine({var}.embedding, $queryVector) END"
    )


# Entities a curated same-as group links to this one (`same_as.yaml`, a group
# across classes or domains; within one class and domain the group is merged
# into one entity instead). Not domain-scoped on the far side: the link's point
# is that the same thing also lives elsewhere.
SAME_AS_CYPHER = """
UNWIND $ids AS id
MATCH (e:Entity {_id: id})-[r:SAME_AS]-(t:Entity)
// `same_as_role` is the far node's role: `canonical` when this entity points at it (this is the
// member), `member` when it points at this one (P7b link groups; a merge-group link has the same shape).
RETURN id, collect(DISTINCT t {._id, .name, .entity_class, ._domain,
  same_as_role: CASE WHEN startNode(r) = e THEN 'canonical' ELSE 'member' END}) AS same_as
"""


def same_as_links(session, ids) -> dict[str, list[dict]]:
    """`{entity _id: [{_id, name, entity_class, _domain}, ...]}` for the ids that
    have a SAME_AS link, sorted by domain then name. Empty for none; a failed
    read is logged and empty (the link is extra context, never the answer)."""
    ids = sorted({i for i in ids if i})
    if not ids:
        return {}
    try:
        rows = session.run(SAME_AS_CYPHER, ids=ids).data()
    except Exception as exc:
        logger.warning("same-as links unavailable: {}", exc)
        return {}
    out: dict[str, list[dict]] = {}
    for r in rows:
        links = [t for t in (r.get("same_as") or []) if t and t.get("_id") != r.get("id")]
        if links:
            out[r["id"]] = sorted(links, key=lambda t: (t.get("_domain") or "", t.get("name") or ""))
    return out


def _entity_context_queries() -> dict[str, str]:
    """The reads behind entity_context, run in one session.

    No `--asOf` (Phase 4) — the entity and its projected chunks are current by
    construction.

    Split rather than one query so that nothing heavy is collected before it is
    ranked and capped: `connections` and `chunk_refs` return one small row per
    edge / chunk (no text, no chunk_ids/doc_ids lists) and are ranked in Python;
    only the chunks that make the cut have their text fetched (`chunk_text`).
    `chunk_keyword` is the BM25 leg of `--query` ranking over the entity's
    chunks' passages (best passage per chunk); `chunk_refs` scores a chunk by
    its best passage's similarity (MaxP).

    Source chunks are reached via `(e)-[:AGGREGATES]->(:Observation)
    -[:EXTRACTED_FROM]->(c:DocChunk)` — an Entity has never had a direct
    EXTRACTED_FROM edge since Phase 3 moved that provenance onto observations.
    `DISTINCT c`: several observations of one entity in one chunk (renamed
    mentions, re-extraction) must not repeat the chunk.

    `source_documents` joins each observation's `doc_id` to its :Document
    instead, so a table-derived entity -- which has no chunks -- still names
    the spreadsheet it came from.
    """
    anchor = f"MATCH (e:Entity {{_id: $entityId}})\n    WHERE {domain_predicate('e')}"
    return {
        "entity": f"""
    {anchor}
    RETURN e {{.*, label: labels(e)}} AS entityData
    """,
        "connections": f"""
    {anchor}
    MATCH (e)-[r:RELATES_TO]-(t:Entity)
    WHERE {domain_predicate("t")}
    RETURN r.rel_type AS rel_type,
           CASE WHEN startNode(r) = e THEN 'out' ELSE 'in' END AS direction,
           t._id AS target_id, t.name AS target_name, t.entity_class AS target_class,
           r.observation_count AS observation_count,
           size(coalesce(r.doc_ids, [])) AS doc_count,
           r.role AS role, coalesce(r._derivation, 'stated') AS derivation,
           r.stated_count AS stated_count, r.inferred_count AS inferred_count,
           {_query_score("t")} AS score
    """,
        "chunk_refs": f"""
    {anchor}
    MATCH (e)-[:AGGREGATES]->(:Observation)-[:EXTRACTED_FROM]->(c:DocChunk)
    WITH DISTINCT c
    OPTIONAL MATCH (c)-[:PART_OF]->(d:Document)
    OPTIONAL MATCH (p:DocPassage)-[:PART_OF]->(c)
    WITH c, d, max({_query_score("p")}) AS score
    RETURN c.id AS id, c.name AS name, c.doc_id AS doc_id,
           c._valid_to IS NULL AS current,
           CASE WHEN coalesce(d._valid_precision, 'day') = 'none' THEN null ELSE d._valid_from END AS doc_valid_from,
           score
    """,
        "chunk_keyword": """
    CALL db.index.fulltext.queryNodes('passage_text_ft', $ftQuery)
    YIELD node, score
    WHERE node.chunk_id IN $chunkIds
    WITH node.chunk_id AS id, max(score) AS score
    RETURN id, score
    ORDER BY score DESC
    """,
        "chunk_text": """
    UNWIND $chunkIds AS cid
    MATCH (c:DocChunk {id: cid})
    OPTIONAL MATCH (c)-[:PART_OF]->(d:Document)
    RETURN c {
      .id, .name, .doc_id, ._domain, .header_path, valid_to: c._valid_to, .text,
      document: d { .id, .name, .path, .source_path, ._domain, valid_from: d._valid_from, valid_to: d._valid_to, .superseded_by,
                    title: coalesce(d.title, d.name), date: d._valid_from,
                    superseded: EXISTS { MATCH (:Document)-[:SUPERSEDES]->(d) } }
    } AS chunk
    """,
        "source_documents": f"""
    {anchor}
    MATCH (e)-[:AGGREGATES]->(so:Observation)
    WITH DISTINCT so.doc_id AS did
    MATCH (sd:Document {{id: did}})
    RETURN sd {{ .id, .name, .path, .source_path, ._domain, valid_from: sd._valid_from }} AS document
    """,
    }


# Question words that carry no topic. Kept small on purpose: a dropped content
# word costs ranking, a kept stopword only adds a little noise.
_QUERY_STOPWORDS = frozenset(
    "a about an and any are as at be been by can could did do does for from had has have "
    "her hers him his how i in into is it its me my of on or our she so than that the "
    "their them they this to was we were what when where which who whom whose why will "
    "with would you your".split()
)
_TERM_RE = re.compile(r"[a-z0-9]+")


def _stem(token: str) -> str:
    # plural/possessive folding only -- "birthdays" and "birthday's" meet "birthday"
    return token[:-1] if len(token) > 3 and token.endswith("s") else token


def _query_terms(text: str, exclude: Sequence[str] = ()) -> list[str]:
    """Topic words of `text`, minus stopwords and any word of `exclude`.

    `exclude` is the anchor entity's own names: in its neighbourhood "Holmes"
    matches everything and ranks nothing. Returned unstemmed (for Lucene) in
    first-seen order; compare against `_stem`med words.
    """
    excluded = {_stem(t) for name in exclude for t in _TERM_RE.findall(str(name).lower())}
    out: list[str] = []
    seen: set[str] = set()
    for token in _TERM_RE.findall(text.lower()):
        stem = _stem(token)
        if token in _QUERY_STOPWORDS or len(token) < 2 or stem in excluded or stem in seen:
            continue
        seen.add(stem)
        out.append(token)
    return out


def _term_hits(text: str | None, terms: Sequence[str]) -> int:
    words = {_stem(t) for t in _TERM_RE.findall((text or "").lower())}
    return sum(1 for t in terms if _stem(t) in words)


def _fuse_ranks(*rankings: Sequence[str], k: int = 60) -> dict[str, float]:
    """Reciprocal Rank Fusion over id rankings (best first) -- the same fusion
    vector-text uses, so a chunk strong on either leg surfaces."""
    fused: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            fused[item] = fused.get(item, 0.0) + 1.0 / (k + rank)
    return fused


def _sort_desc(rows: list[dict], field: str) -> None:
    """Stable in-place sort on `field`, largest first, missing values last.

    Callers chain these least-significant key first (stability carries the
    earlier passes through as tie-breaks)."""

    def key(row: dict) -> tuple:
        value = row.get(field)
        return (value is not None, value if value is not None else 0)

    rows.sort(key=key, reverse=True)


def _rank_connections(
    rows: list[dict],
    *,
    ranked: bool,
    terms: Sequence[str] = (),
    anchor_terms: Sequence[str] = (),
    rel_types: Sequence[str] = (),
    max_connections: int = ENTITY_CONTEXT_MAX_CONNECTIONS,
) -> dict:
    """Summarise every edge, then return the top `max_connections` of those
    matching `rel_types` (all when empty) in compact form.

    The summary always covers every edge, so a capped or filtered result still
    shows the entity's whole shape -- the cue for which `--relType` to drill
    into. When `ranked` (a `--query` was given), edges whose target name or
    rel_type shares the question's topic `terms` come first -- among those,
    the ones also naming the anchor itself (`anchor_terms`: "Holmes's First
    Case" over "Watson's First Case") -- then embedding similarity; target
    embeddings alone crowd together (every neighbour of a person is "about"
    that person), so the name match is what lifts the asked-about edge above
    the rest. Unranked -- and as the tie-break --
    evidence weight (observation_count, then doc_count), then target name.
    """
    summary: dict[tuple[str, str], int] = {}
    for row in rows:
        key = (row.get("rel_type") or "", row.get("direction") or "")
        summary[key] = summary.get(key, 0) + 1
    wanted = {t.strip().upper() for t in rel_types if t and t.strip()}
    selected = sorted(
        (dict(r) for r in rows if not wanted or (r.get("rel_type") or "").upper() in wanted),
        key=lambda r: (str(r.get("target_name") or ""), str(r.get("target_id") or "")),
    )
    _sort_desc(selected, "doc_count")
    _sort_desc(selected, "observation_count")
    if ranked:
        _sort_desc(selected, "score")
        if terms:
            for row in selected:
                # the edge's type counts too: "what gifts did she receive" names
                # RECEIVES/GIFTS edges, not their targets
                rel_words = (row.get("rel_type") or "").replace("_", " ")
                row["_hits"] = _term_hits(f"{row.get('target_name') or ''} {rel_words}", terms)
                # a tie-break among topic matches only: nearly every neighbour
                # of a person names that person, so on its own it ranks nothing
                row["_anchor_hits"] = (
                    _term_hits(row.get("target_name"), anchor_terms) if row["_hits"] else 0
                )
            _sort_desc(selected, "_anchor_hits")
            _sort_desc(selected, "_hits")
    connections = [
        {
            "rel_type": row.get("rel_type"),
            "direction": row.get("direction"),
            "target": {
                "id": row.get("target_id"),
                "name": row.get("target_name"),
                "entity_class": row.get("target_class"),
            },
            "observation_count": row.get("observation_count"),
            "doc_count": row.get("doc_count"),
            "role": row.get("role"),
            "derivation": row.get("derivation") or "stated",
            **{k: row[k] for k in ("stated_count", "inferred_count") if row.get(k) is not None},
        }
        for row in selected[:max_connections]
    ]
    return {
        "connection_summary": [
            {"rel_type": rt, "direction": d, "count": n}
            for (rt, d), n in sorted(summary.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "connections_total": len(rows),
        "connections_matched": len(selected),
        "connections": connections,
    }


def _rank_chunk_refs(
    rows: list[dict], *, ranked: bool, keyword_ids: Sequence[str] = ()
) -> list[dict]:
    """Current chunks first; then, when `ranked`, the RRF of best-passage
    similarity and the BM25 order `keyword_ids`; else newest document first
    (valid_from, then doc id -- time-ordered on ingest). Chunk id keeps a
    document's chunks in reading order."""
    ordered = sorted((dict(r) for r in rows), key=lambda r: str(r.get("id") or ""))
    _sort_desc(ordered, "doc_id")
    _sort_desc(ordered, "doc_valid_from")
    if ranked:
        by_vector = sorted(
            (r for r in ordered if r.get("score") is not None), key=lambda r: -r["score"]
        )
        fused = _fuse_ranks([r["id"] for r in by_vector], list(keyword_ids))
        for row in ordered:
            row["_relevance"] = fused.get(row.get("id"))
        _sort_desc(ordered, "_relevance")
    ordered.sort(key=lambda r: bool(r.get("current")), reverse=True)
    return ordered


def _cap_entity_lists(entity: dict, max_items: int) -> tuple[dict, dict]:
    """Drop projection bookkeeping and keep only the newest `max_items` of each
    list property (lists are unioned oldest-first, so the tail is the newest).

    Returns the capped entity and `{property: full_length}` for every list cut.
    """
    capped: dict = {}
    truncated: dict = {}
    for prop, value in entity.items():
        if prop in _ENTITY_CONTEXT_DROPPED_PROPS:
            continue
        if isinstance(value, list) and prop != "label" and len(value) > max_items:
            truncated[prop] = len(value)
            value = value[-max_items:] if max_items else []
        capped[prop] = value
    return capped, truncated


def _order_source_documents(
    documents: list[dict], first_doc_ids: Sequence[str], cap: int
) -> list[dict]:
    """The documents behind the returned chunks first (in chunk order), then the
    rest newest first, up to `cap` -- never dropping a returned chunk's own
    document, which is the one a Sources link must name."""
    by_id = {d.get("id"): d for d in documents}
    ordered: list[dict] = []
    seen: set = set()
    for did in first_doc_ids:
        if did in by_id and did not in seen:
            seen.add(did)
            ordered.append(by_id[did])
    rest = [d for d in documents if d.get("id") not in seen]
    _sort_desc(rest, "id")
    _sort_desc(rest, "valid_from")
    return ordered + rest[: max(cap - len(ordered), 0)]


def _read_rows(session, cypher: str, params: dict) -> list[dict]:
    return [serialize_record(record) for record in session.run(cypher, **params)]


def _keyword_chunk_ids(session, cypher: str, terms: Sequence[str], chunk_ids: list[str]) -> list[str]:
    """BM25 order of the entity's chunks for the question's topic terms; empty
    when there are none or the fulltext index is missing (vector leg alone).
    Each term is OR-ed with its `_stem` -- the index's analyzer doesn't stem,
    so "gifts" would otherwise miss "gift"."""
    variants = dict.fromkeys(v for t in terms for v in (t, _stem(t)))
    ft_query = sanitize_lucene_query(" ".join(variants))
    if not ft_query or not chunk_ids:
        return []
    try:
        rows = _read_rows(session, cypher, {"ftQuery": ft_query, "chunkIds": chunk_ids})
    except ClientError as exc:
        if "index" in str(exc).lower():
            return []
        raise
    return [r["id"] for r in rows]


def _entity_chunk(chunk: dict, shape: str, rank: int) -> dict:
    """An entity-context source chunk: full keeps every key and gains the document's
    status; brief is a passage-row-shaped record (the chunk text cut to 1,200 characters)."""
    from artmind import brief

    doc = dict(chunk.get("document") or {})
    superseded = doc.pop("superseded", False)
    if shape == "brief":
        ref = brief.doc_ref(doc.get("id") or chunk.get("doc_id"), doc.get("title"), doc.get("name"),
                            doc.get("_domain") or chunk.get("_domain"), doc.get("date"), superseded)
        return brief.passage_row(rank, None, chunk.get("id"), chunk.get("text"), None, ref)
    if doc:
        doc["status"] = brief.doc_status(superseded)
        return {**chunk, "document": doc}
    return chunk


def entity_context_cut(row: dict, max_connections: int) -> dict | None:
    """What a hub's cut hides, for a full or brief entity-context row: only the parts that
    were cut ({connections|chunks: {shown, total}, properties: [names]}); None when nothing was."""
    cut: dict = {}
    conns_total = row.get("connections_total") or 0
    shown_conns = len(row.get("connections") or [])
    if conns_total > max_connections and conns_total > shown_conns:
        cut["connections"] = {"shown": shown_conns, "total": conns_total}
    chunks_total = row.get("chunks_total") or 0
    shown_chunks = len(row.get("chunks") or [])
    if chunks_total > shown_chunks:
        cut["chunks"] = {"shown": shown_chunks, "total": chunks_total}
    truncated = row.get("truncated_properties")
    if truncated:
        cut["properties"] = list(truncated)
    return cut or None


def entity_context(
    domains: "str | Sequence[str]",
    entity_id: str,
    include_chunks: int = 5,
    *,
    query: str | None = None,
    rel_types: Sequence[str] = (),
    max_connections: int = ENTITY_CONTEXT_MAX_CONNECTIONS,
    max_list_items: int = ENTITY_CONTEXT_MAX_LIST_ITEMS,
    shape: str = "full",
) -> dict:
    """One-call grounded picture of a resolved entity: properties, one-hop
    relationships, and the text of its most relevant source chunks. Replaces
    the pattern4 + chunk-fetch sequence for entity-anchored questions.

    Bounded for hub entities: connections are summarised in full but returned
    only up to `max_connections` (filterable by `rel_types`), list properties
    are cut to their newest `max_list_items`, and overflow chunk ids / source
    documents are capped -- each cut reported as a `*_total` count. `query`
    (the user's question) ranks chunks and connections by relevance to it, so
    the evidence that answers it is what makes the cut.
    """
    if shape not in ("brief", "full"):
        raise ValueError("--shape must be one of brief, full")
    domains = normalize_domains(domains)
    if not (entity_id or "").strip():
        raise ValueError("--entityId is required")
    include_chunks = int(include_chunks)
    if include_chunks < 0:
        raise ValueError("--includeChunks must be >= 0")
    max_connections = int(max_connections)
    if max_connections < 0:
        raise ValueError("--maxConnections must be >= 0")
    max_list_items = int(max_list_items)
    if max_list_items < 0:
        raise ValueError("--maxListItems must be >= 0")
    entity_id = entity_id.strip()
    query = (query or "").strip() or None
    rel_types = [t.strip() for t in rel_types if t and t.strip()]

    query_vector = None
    if query:
        # deferred: vector_query imports this module
        from artmind.vector_query import embed_question

        query_vector = embed_question(query)
    ranked = query_vector is not None

    queries = _entity_context_queries()
    params = {"domains": domains, "entityId": entity_id, "queryVector": query_vector}
    rows: list[dict] = []
    with read_session() as session:
        entity_rows = _read_rows(session, queries["entity"], params)
        if entity_rows:
            raw_entity = entity_rows[0]["entityData"]
            anchor_names = [raw_entity.get("name") or "", *(raw_entity.get("aliases") or [])]
            terms = _query_terms(query, anchor_names) if ranked else []
            anchor_terms = _query_terms(" ".join(anchor_names)) if ranked else []
            connection_rows = _read_rows(session, queries["connections"], params)
            chunk_rows = _read_rows(session, queries["chunk_refs"], params)
            keyword_ids = (
                _keyword_chunk_ids(session, queries["chunk_keyword"], terms, [c["id"] for c in chunk_rows])
                if ranked
                else []
            )
            chunk_refs = _rank_chunk_refs(chunk_rows, ranked=ranked, keyword_ids=keyword_ids)
            top_refs = chunk_refs[:include_chunks]
            texts = {}
            if top_refs:
                for r in _read_rows(session, queries["chunk_text"], {"chunkIds": [c["id"] for c in top_refs]}):
                    texts[r["chunk"]["id"]] = r["chunk"]
            documents = [
                r["document"] for r in _read_rows(session, queries["source_documents"], params)
            ]

            entity, truncated = _cap_entity_lists(raw_entity, max_list_items)
            row = {"entityData": entity}
            place = part_place(raw_entity)
            if place:
                row["part"] = place
            links = same_as_links(session, [raw_entity.get("_id")]).get(raw_entity.get("_id"))
            if links:
                row["same_as"] = links
            if truncated:
                row["truncated_properties"] = truncated
            row.update(
                _rank_connections(
                    connection_rows,
                    ranked=ranked,
                    terms=terms,
                    anchor_terms=anchor_terms,
                    rel_types=rel_types,
                    max_connections=max_connections,
                )
            )
            row["chunks_total"] = len(chunk_refs)
            row["chunks"] = [_entity_chunk(texts[c["id"]], shape, i) for i, c in
                             enumerate((c for c in top_refs if c["id"] in texts), 1)]
            row["more_chunks"] = [
                {"id": c["id"], "name": c.get("name"), "doc_id": c.get("doc_id")}
                for c in chunk_refs[include_chunks : include_chunks + ENTITY_CONTEXT_MAX_MORE_CHUNKS]
            ]
            row["source_documents_total"] = len(documents)
            row["source_documents"] = _order_source_documents(
                documents, [c.get("doc_id") for c in top_refs], ENTITY_CONTEXT_MAX_SOURCE_DOCUMENTS
            )
            rows.append(row)

    rows = strip_internal_props(rows)
    extra: dict = {}
    if shape == "brief":
        from artmind import brief

        orders, schema_warnings = _declared_orders(_row_domains(rows))
        rows = [brief.entity_context_row(r, _declared_for(orders, r.get("entityData"))) for r in rows]
        if schema_warnings:
            extra["warnings"] = schema_warnings
        extra["next"] = ("every key of this row (full properties, connection properties, chunk text "
                         "and source document paths): rerun with --shape full")
    return {
        **_domain_output(domains),
        "query_type": "graph",
        "command": "entity_context",
        **extra,
        "parameters": {
            "entityId": entity_id,
            "includeChunks": include_chunks,
            "maxConnections": max_connections,
            "maxListItems": max_list_items,
            **({"relType": rel_types} if rel_types else {}),
            **({"query": query} if query else {}),
            **({"shape": "brief"} if shape == "brief" else {}),
        },
        "rows": rows,
    }


def _add_view_and_insight_counts(overview: dict) -> list[str]:
    """Add `views` (valid saved views `views list --domain <d>` would return)
    and `insights` (a latest snapshot exists) to every row. Disk reads only.
    A failed read omits that key from every row and returns a warning saying so."""
    warnings: list[str] = []
    try:
        from artmind.kg_views import store as views_store

        valid, _invalid = views_store.list_views()
        counts = {}
        for entry in overview.values():
            d = entry.get("domain")
            if isinstance(d, str):
                counts[d] = sum(
                    1 for v in valid if any(views_store.domain_related(d, vd) for vd in v.spec.domains)
                )
        for entry in overview.values():
            if entry.get("domain") in counts:
                entry["views"] = counts[entry["domain"]]
    except Exception as exc:
        warnings.append(
            f"views count unavailable ({type(exc).__name__}); the rows carry no `views` key, "
            "so run `views list` per domain"
        )
    try:
        from artmind.insights import store as insights_store

        for entry in overview.values():
            d = entry.get("domain")
            if isinstance(d, str):
                try:
                    entry["insights"] = (insights_store.domain_dir(d) / insights_store.LATEST).is_file()
                except Exception:
                    pass  # invalid domain name: no key
    except Exception as exc:
        warnings.append(f"insights flag unavailable ({type(exc).__name__}); the rows carry no `insights` key")
    return warnings


def domains_overview() -> dict:
    """One aggregation grouped by n._domain: doc names/counts, entity counts, top classes.

    The cheap routing input that maps an area ("banking") to concrete sibling domains.
    """
    cypher = """
    CALL () {
      MATCH (d:Document)
      RETURN d._domain AS domain, 'documents' AS k,
             count(d) AS c, collect(DISTINCT d.name)[0..25] AS names
    UNION
      MATCH (e:Entity)
      RETURN e._domain AS domain, 'entities' AS k, count(e) AS c, null AS names
    UNION
      MATCH (e:Entity)
      WITH e._domain AS domain, e.entity_class AS cls, count(*) AS n
      ORDER BY n DESC
      WITH domain, collect(cls)[0..8] AS top
      RETURN domain, 'top_classes' AS k, 0 AS c, top AS names
    }
    WITH domain, collect({k: k, c: c, names: names}) AS parts
    RETURN domain, parts
    ORDER BY domain
    """
    rows = _run_read_query(cypher, {})
    overview: dict = {}
    for row in rows:
        raw = row["domain"]
        # `domain` is written as a scalar string, but a node carrying a
        # list-valued domain (multi-domain / bad data) must not crash the
        # aggregation on an unhashable dict key. Attribute such a row to each
        # concrete domain instead, and accumulate/union so an expanded element
        # merges cleanly with any scalar row for the same domain. For the normal
        # one-row-per-scalar-domain case this is behaviour-identical.
        keys = (
            [d for d in dict.fromkeys(raw) if d is not None]
            if isinstance(raw, list)
            else [raw]
        )
        for d in keys:
            entry = overview.setdefault(d, {"domain": d})
            for p in row["parts"]:
                if p["k"] == "documents":
                    entry["document_count"] = entry.get("document_count", 0) + p["c"]
                    merged = list(dict.fromkeys((entry.get("documents") or []) + (p["names"] or [])))
                    entry["documents"] = merged[:25]
                elif p["k"] == "entities":
                    entry["entity_count"] = entry.get("entity_count", 0) + p["c"]
                elif p["k"] == "top_classes":
                    merged = list(dict.fromkeys((entry.get("top_classes") or []) + (p["names"] or [])))
                    entry["top_classes"] = merged[:8]

    # Union in domains that hold structured tables. Without this the aggregation
    # above only ever reports domains with Document/Entity nodes, so a corpus
    # whose tables sit at a coarser root than its documents (banking.cases,
    # banking.policy, ... for documents; bare banking for tables) never surfaces
    # the table-bearing domain at all -- and the routing workflow that starts
    # here can't discover a structured store that plainly exists.
    try:
        from artmind.structured import registry as structured_registry

        for table in structured_registry.list_tables():
            entry = overview.setdefault(table["domain"], {"domain": table["domain"]})
            entry["table_count"] = entry.get("table_count", 0) + 1
            entry.setdefault("tables", []).append(table["table_name"])
    except Exception:
        # A query-only host has no registry DB ($ARTMIND_DATA_DIR absent). The
        # graph half of this overview must still work there.
        pass

    from artmind.schema_validate import domain_graph_extraction

    for entry in overview.values():
        stores = [
            name
            for name, present in (
                ("graph", bool(entry.get("document_count") or entry.get("entity_count"))),
                ("structured", bool(entry.get("table_count"))),
            )
            if present
        ]
        # A chunks-only domain (`graph_extraction: false`, read from this
        # machine's schema) holds documents for vector-text search, no graph.
        if isinstance(entry.get("domain"), str) and not domain_graph_extraction(entry["domain"]):
            entry["graph_extraction"] = False
            stores = ["chunks" if s == "graph" else s for s in stores]
        entry["stores"] = stores
    warnings = _add_view_and_insight_counts(overview)

    return {
        "query_type": "graph",
        "command": "domains_overview",
        "domains": sorted(overview.keys()),
        "rows": [overview[k] for k in sorted(overview.keys())],
        **({"warnings": warnings} if warnings else {}),
    }


def list_conflicts(
    domains: "str | Sequence[str]",
    entity_ids: "Sequence[str] | None" = None,
    entity_name: str | None = None,
    status: str = "open",
) -> dict:
    """List live conflicts, scoped to the given domains.

    Matches the bidirectional CONFLICTS_WITH shortcut edge directly (written by
    detect-conflicts' materialize() alongside the Conflict node, on both entities)
    rather than requiring the Conflict/CONFLICT_OF/EVIDENCE subgraph to still exist.
    This degrades gracefully: CONFLICTS_WITH edges carry their own conflict_id/aspect
    and remain queryable even if the Conflict node they were minted with has since been
    deleted (observed live on the banking-corpus graph — CONFLICTS_WITH edges survived,
    Conflict/EVIDENCE nodes did not) — the old Conflict-node-only query silently
    returned zero rows in that state. The Conflict node, when present, is joined in as
    optional enrichment (severity, claim_a/claim_b, detected_at) — see `materialized` on
    each row. status='all' returns every status; otherwise filters against
    coalesce(Conflict.status, 'open'), since an orphaned edge with no Conflict node has
    no recorded status and defaults to the same 'open' value materialize() sets on create.
    """
    domains = normalize_domains(domains)
    entity_ids = list(entity_ids or [])
    cypher = f"""
    MATCH (a:Entity)-[r:CONFLICTS_WITH]->(b:Entity)
    WHERE {domain_predicate("a")} AND {domain_predicate("b")} AND a._id < b._id
    WITH r.conflict_id AS conflictId, r.aspect AS aspect,
         collect(DISTINCT a {{ ._id, .name, .entity_class, ._domain }})
           + collect(DISTINCT b {{ ._id, .name, .entity_class, ._domain }}) AS entities
    WHERE ($entityIds = [] OR any(e IN entities WHERE e._id IN $entityIds))
      AND ($entityName IS NULL OR any(e IN entities WHERE toLower(e.name) CONTAINS toLower($entityName)))
    OPTIONAL MATCH (co:Conflict {{id: conflictId}})
    WITH conflictId, aspect, entities, co, coalesce(co.status, 'open') AS effectiveStatus
    WHERE $status = 'all' OR effectiveStatus = $status
    OPTIONAL MATCH (co)-[ev:EVIDENCE]->(c:DocChunk)
    OPTIONAL MATCH (c)-[:PART_OF]->(cd:Document)
    WITH conflictId, aspect, entities, co, effectiveStatus,
         [x IN collect(CASE WHEN c IS NULL THEN NULL ELSE {{
           side: ev.side, chunk_id: c.id, doc_id: c.doc_id, domain: c._domain, text: c.text,
           document: cd {{ .name, .path, .source_path }}
         }} END) WHERE x IS NOT NULL] AS evidence
    RETURN {{
      id: conflictId, aspect: aspect, status: effectiveStatus,
      severity: co.severity, claim_a: co.claim_a, claim_b: co.claim_b,
      domains: co.domains, detected_at: co.detected_at, detected_by_model: co.detected_by_model,
      materialized: co IS NOT NULL
    }} AS conflict, entities, evidence
    ORDER BY co.severity DESC, co.detected_at DESC
    """
    return {
        **_domain_output(domains),
        "query_type": "graph",
        "command": "conflicts",
        "status": status,
        "rows": _run_read_query(
            cypher,
            {"domains": domains, "entityIds": entity_ids, "entityName": entity_name, "status": status},
        ),
    }


def timeline(
    domains: "str | Sequence[str]",
    from_: str | None = None,
    to: str | None = None,
) -> dict:
    """Domain-scoped: every entity of an `occasion` class (`schema_validate.classes_with_identity`),
    ordered by `_valid_from` (undated rows last), windowed by `--from`/`--to`.

    Re-specified (Phase 4) from a per-entity two-hop relationship traversal
    that pulled `event_at`/`valid_from` off *neighbouring* entities and their
    connecting edges (deleted, along with `event_at` and its index — for an
    occurrent entity `valid_from` already IS the event date, so a second axis
    was redundant). "The timeline" is now a property of a domain's occurrent
    classes, not of one entity's neighbours, which is also why `--entityId` is
    gone — an entity-scoped history now lives in `entity-history`, a
    fact-level command over one entity's *observations*; this one is a
    class-level preset over the same Entity-matching shape `entity_listing`
    uses (domain-scoped, no `--asOf` — the same reasoning applies: the
    projection is current by construction).
    """
    from artmind.schema_validate import classes_with_identity, family_schema

    domains = normalize_domains(domains)
    occurrent_labels: set[str] = set()
    for domain in domains:
        schema = family_schema(domain)  # a family root carries its children's classes
        for cls in classes_with_identity(schema, "occasion"):
            try:
                occurrent_labels.add(normalize_entity_class(cls))
            except ValueError:
                continue

    if not occurrent_labels:
        return {**_domain_output(domains), "query_type": "graph", "command": "timeline", "rows": []}

    params: dict = {"domains": domains, "labels": sorted(occurrent_labels)}
    window = ""
    undated = "(e._valid_from IS NULL OR coalesce(e._valid_precision, '') = 'none')"
    if from_:
        params["from_"] = from_
        window += f"\n      AND ({undated} OR e._valid_from >= $from_)"
    if to:
        params["to"] = to
        window += f"\n      AND ({undated} OR e._valid_from <= $to)"
    cypher = f"""
    MATCH (e:Entity)
    WHERE {domain_predicate("e")}
      AND any(l IN labels(e) WHERE l IN $labels)
      AND {member_hidden("e")}{window}
    RETURN e {{ ._id, .name, .entity_class, label: labels(e), valid_from: e._valid_from, valid_to: e._valid_to,
      valid_precision: e._valid_precision, valid_time_of_day: e._valid_time_of_day }} AS entity
    ORDER BY CASE WHEN {undated} THEN 1 ELSE 0 END, e._valid_from, e._valid_time_of_day
    """
    return {
        **_domain_output(domains),
        "query_type": "graph",
        "command": "timeline",
        "window": {"from": from_, "to": to},
        "rows": _run_read_query(cypher, params),
    }


#: Names / ids a full happening row lists at most per list (distinct, sorted).
_HAPPENING_LIST_CAP = 20
#: Full-text hits read from `entity_name_ft`; at this many the rows may be incomplete.
HAPPENING_HIT_LIMIT = 5000

_UNDATED = "({v}._valid_from IS NULL OR coalesce({v}._valid_precision, '') = 'none')"

#: `query happenings` (spec 2026-11-15 §5.2, plan question 16): occasion-class entities whose
#: name or aliases hold every term (field-scoped Lucene on `entity_name_ft`; `description` is
#: left out, it pulls in every happening that merely mentions the word), their same-as group,
#: and those whose `type` equals the term. A default date (`_valid_precision` 'none') is
#: undated: never inside a --from/--to window, sorted last. `rows_total`, `undated`,
#: `periods` and `documents_in_rows` are over every match; `rows` is the first `$limit`.
_HAPPENINGS = """
CALL db.index.fulltext.queryNodes('entity_name_ft', $ft_query, {{limit: $hit_limit}}) YIELD node
WITH collect(node) AS raw
WITH size(raw) AS scanned, [h IN raw WHERE {scope_h} AND h.entity_class IN $classes] AS hits
CALL (hits) {{
  CALL (hits) {{
    UNWIND hits AS h RETURN h AS e
    UNION
    UNWIND hits AS h MATCH (h)-[:SAME_AS]-(e:Entity) WHERE {scope_e} AND e.entity_class IN $classes RETURN e
    UNION
    // `type` has no index: this reads every in-scope entity of the occasion classes (the
    // `_domain` index narrows it to the domains). Fine at journal sizes (thousands).
    MATCH (e:Entity) WHERE {scope_e} AND e.entity_class IN $classes AND toLower(e.type) = toLower($term) RETURN e
  }}
  // a link member (SAME_AS -> canonical, P7b) stands as its canonical: one row, the canonical's date
  WITH DISTINCT e, {canon_e} AS canon
  RETURN collect(DISTINCT canon) AS found
}}
WITH scanned, COLLECT {{
  UNWIND found AS e
  WITH e, {undated_e} AS undated
  WHERE ($inferred OR {stated_e})
    AND ($from_ IS NULL OR (NOT undated AND e._valid_from >= $from_))
    AND ($to IS NULL OR (NOT undated AND e._valid_from <= $to))
    AND ($withId IS NULL OR EXISTS {{ MATCH (e)-[r:RELATES_TO]-(:Entity {{_id: $withId}}) WHERE $inferred OR {stated_r} }})
  RETURN e ORDER BY undated, e._valid_from, e._valid_time_of_day, e.name
}} AS matched
RETURN scanned, size(matched) AS rows_total,
  size([m IN matched WHERE {undated_m}]) AS undated,
  [m IN matched WHERE NOT {undated_m} | left(m._valid_from, $width)] AS period_keys,
  COUNT {{ UNWIND matched AS m MATCH {members_m}-[:AGGREGATES]->(o:Observation)
          WHERE o.doc_id IS NOT NULL AND {member_of_m}
          RETURN DISTINCT o.doc_id }} AS documents_in_rows,
  [e IN matched[..$limit] | {{
    id: e._id, name: e.name, entity_class: e.entity_class, type: e.type,
    date: CASE WHEN {undated_e} THEN null ELSE e._valid_from END,
    precision: CASE WHEN {undated_e} THEN 'none' ELSE coalesce(e._valid_precision, 'day') END,
    time_of_day: e._valid_time_of_day,
    derivation: coalesce(e._derivation, 'stated'),
    participants: COLLECT {{ MATCH (e)-[r:RELATES_TO]-(n:Entity) WHERE {people_where} AND {scope_n}
                            AND ($inferred OR {stated_r})
                            RETURN DISTINCT n.name AS v ORDER BY v LIMIT {cap} }},
    places: COLLECT {{ MATCH (e)-[r:RELATES_TO]-(n:Entity) WHERE {places_where} AND {scope_n}
                      AND ($inferred OR {stated_r})
                      RETURN DISTINCT n.name AS v ORDER BY v LIMIT {cap} }},
    chunk_ids: COLLECT {{ MATCH (e)-[:AGGREGATES]->(o:Observation) WHERE o.chunk_id IS NOT NULL
                         RETURN DISTINCT o.chunk_id AS v ORDER BY v LIMIT {cap} }},
    doc_ids: COLLECT {{ MATCH (e)-[:AGGREGATES]->(o:Observation) WHERE o.doc_id IS NOT NULL
                       RETURN DISTINCT o.doc_id AS v ORDER BY v LIMIT {cap} }},
    members: COUNT {{ {link_members_e} }},
    member_doc_ids: COLLECT {{ {link_members_e}
                              MATCH (x)-[:AGGREGATES]->(o:Observation) WHERE o.doc_id IS NOT NULL
                              RETURN DISTINCT o.doc_id AS v ORDER BY v LIMIT {cap} }}
  }}] AS rows
"""


def happenings(
    domains: "str | Sequence[str]",
    match: str,
    *,
    entity_class: str | None = None,
    from_: str | None = None,
    to: str | None = None,
    by: str | None = None,
    with_id: str | None = None,
    limit: int = 200,
    inferred: bool = False,
) -> dict:
    """Every dated happening (an `identity: occasion` class) matching `match` (spec 2026-11-15 §5.2).

    `from_` / `to` are ISO dates already resolved by the caller (`to` widened). Every term of
    `match` must appear (`+lake +trip`), in the name/aliases match and in the coverage count.
    Returns one row per happening ordered by date (undated last), `rows_total` / `truncated`,
    `undated`, `periods` with `by` (all three over every match, not just the rows shown), and
    `coverage`: documents whose passage text matches in the window (`topics.grid.count_subject`)
    against the documents every matched happening comes from; when text matches more documents,
    `next` names a survey (`hints.happenings_survey`). At `HAPPENING_HIT_LIMIT` name hits
    `rows_total_capped` says the match may be incomplete.

    Stated happenings only, and only stated role edges, unless `inferred` (`--inferred`) lifts
    both filters (P6). Participants are the far ends of `role: who` edges and places of `role:
    where` edges when a domain's schema declares roles; otherwise the class lists.
    """
    from artmind import hints
    from artmind.schema_validate import classes_with_identity, family_schema
    from artmind.topics.grid import count_subject
    from artmind.vector_query import _expand

    domains = normalize_domains(domains)
    term = (match or "").strip()
    required = sanitize_lucene_query(term, drop_stopwords=True, all_terms=True)
    if not required:
        raise ValueError("--match contains no searchable text")
    occasion: set[str] = set()
    for domain in domains:
        schema = family_schema(domain)  # a family root carries its children's classes
        for cls in classes_with_identity(schema, "occasion"):
            try:
                occasion.add(normalize_entity_class(cls))
            except ValueError:
                continue
    classes = sorted(occasion)
    if entity_class:
        wanted = normalize_entity_class(entity_class)
        if wanted not in occasion:
            raise ValueError(f"--entityClass {wanted} is not an `identity: occasion` class here; "
                             f"occasion classes: {', '.join(classes) or 'none'}")
        classes = [wanted]
    base = {**_domain_output(domains), "query_type": "graph", "command": "happenings", "match": term,
            "classes": classes, "window": {"from": from_, "to": to}, "by": by, "inferred": inferred}
    if not classes:
        return {**base, "warnings": [f"no `identity: occasion` class in {', '.join(domains)}"],
                "rows_total": 0, "truncated": False, "undated": 0, "rows": []}

    params = {
        "domains": domains, "classes": classes, "term": term,
        "ft_query": f"name:({required}) OR aliases:({required})", "hit_limit": HAPPENING_HIT_LIMIT,
        "from_": from_, "to": to, "withId": with_id, "limit": limit, "width": 7 if by == "month" else 4,
        "inferred": inferred,
    }
    # Participants and places are read from the edge's role only; an edge with no role (a v1
    # graph) lists nobody (the pre-contract class-name guess was removed in P8c).
    people_where = "r.role = 'who'"
    places_where = "r.role = 'where'"
    cypher = _HAPPENINGS.format(people_where=people_where, places_where=places_where,
                                stated_e=stated_predicate("e"), stated_r=stated_predicate("r"),
                                scope_h=domain_predicate("h"), scope_e=domain_predicate("e"),
                                canon_e=canonical_of("e"), members_m=members_pattern("m", "x"),
                                member_of_m=member_of("x", "m"), link_members_e=link_members("e", "x"),
                                scope_n=domain_predicate("n"), undated_e=_UNDATED.format(v="e"),
                                undated_m=_UNDATED.format(v="m"), cap=_HAPPENING_LIST_CAP)
    scoped = _expand(domains)
    with read_session() as session:
        rec = session.run(cypher, **params).single()
        matching, at_least = count_subject(session, term, scoped, all_terms=True)
    record = serialize_record(rec) if rec is not None else {}
    rows = list(record.get("rows") or [])
    rows_total = int(record.get("rows_total") or 0)

    def in_window(day) -> bool:
        if not (from_ or to):
            return True
        if not day:
            return False
        day = str(day)[:10]
        return (not from_ or day >= from_) and (not to or day <= to)

    in_text = {d["doc_id"] for d in matching if in_window(d.get("date"))}
    coverage: dict = {"matching_documents": len(in_text),
                      "documents_in_rows": int(record.get("documents_in_rows") or 0)}
    if at_least:
        coverage["at_least"] = True
    out = {**base, "rows_total": rows_total, "truncated": rows_total > len(rows),
           "undated": int(record.get("undated") or 0), "coverage": coverage}
    if int(record.get("scanned") or 0) >= HAPPENING_HIT_LIMIT:
        out["rows_total_capped"] = True
        out["warnings"] = [f"the name index returned {HAPPENING_HIT_LIMIT} hits (all domains, before the "
                           "domain filter): the happenings may be incomplete; narrow --match"]
    if by:
        counts: dict[str, int] = {}
        for key in record.get("period_keys") or []:
            if key:
                counts[key] = counts.get(key, 0) + 1
        out["periods"] = [{"period": p, "count": n} for p, n in sorted(counts.items())]
    out["rows"] = rows
    out["next"] = hints.happenings_survey(out, domains, term, by=by, from_=from_, to=to)
    return out


_PROPERTY_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def entity_history(
    domains: "str | Sequence[str]",
    entity_id: str | None = None,
    as_of: str | None = None,
    property: str | None = None,
    *,
    key: str | None = None,
    name: str | None = None,
    entity_class: str | None = None,
    known_as_of: str | None = None,
) -> dict:
    """Every observation behind one entity, ordered by the **fact-level**
    valid-time axis (`_valid_from`/`_valid_to`) — "what was this worth at
    time T", never `_doc_valid_from` (document-level; that only decides the
    projection's *winner* — see projection-pipeline.md, "Two valid-time axes
    on every observation"). Answers a question `entity-context` structurally
    cannot: that command only ever sees `:Observation` (current), by design.

    Spans **both** `:Observation` and `:ObservationHistory` — a document
    being retired or re-ingested doesn't make what it once asserted stop
    having happened. Each row carries `status`: `current` or `history`.

    Exactly one lookup:

    - `entity_id` resolves through the live `:Entity` node's `key`. An entity
      whose observations were all demoted (a re-ingest that dropped a
      misspelled name, a retired document) has no `:Entity` left — the
      projection's zero-latest-observations GC removed it — so this path
      finds nothing for it.
    - `key` (`name|CLASS|domain`, as `entity-resolve` and `ObservationHistory`
      rows show it) matches observations directly, live entity or not.
    - `name` matches observations whose key's name part is `name` normalized
      the way aggregate keys are (`observations.normalize_name`), or whose
      extracted `name` / `canonical_name` equals it ignoring case;
      `entity_class` narrows it. Several keys can match — `keys` lists them.

    `--property` narrows to one property's value at each point rather than
    the full observation. `--asOf` is a point in valid time: facts whose own
    window contains it (`valid_predicate`; undated facts always shown).
    `--knownAsOf` is a point in record time: only observations the graph held
    then (`known_predicate`, both labels), each row's `status` as of that
    moment (retired after it counts as `current`).
    """
    from artmind.observations import OCCASION_TOKEN_PATTERN, normalize_name

    domains = normalize_domains(domains)
    as_of = resolve_as_of(as_of)
    known_as_of = resolve_known_as_of(known_as_of)
    entity_id = (entity_id or "").strip() or None
    key = (key or "").strip() or None
    name = (name or "").strip() or None
    entity_class = (entity_class or "").strip() or None
    if sum(x is not None for x in (entity_id, key, name)) != 1:
        raise ValueError("pass exactly one of --entityId, --key or --name")
    if entity_class and not name:
        raise ValueError("--entityClass only applies with --name")
    if property is not None and not _PROPERTY_NAME_RE.match(property):
        raise ValueError(f"--property must be a plain identifier; got {property!r}")

    params: dict = {"domains": domains}
    filters = []
    if as_of:
        params["asOf"] = as_of
        filters.append(valid_predicate("o"))
    if known_as_of:
        params["knownAsOf"] = known_as_of
        filters.append(known_predicate("o"))
    if property:
        params["property"] = property
        filters.append("o[$property] IS NOT NULL")
    filter_clause = "".join(f"\n      AND {f}" for f in filters)

    if entity_id:
        params["entityId"] = entity_id
        match = f"""
    MATCH (ent:Entity {{_id: $entityId}})
    WHERE {domain_predicate("ent")}
    WITH ent.key AS key
    MATCH (o)
    WHERE (o:Observation OR o:ObservationHistory)
      AND o.key = key"""
    elif key:
        params["key"] = key
        match = f"""
    MATCH (o)
    WHERE (o:Observation OR o:ObservationHistory)
      AND o.key = $key
      AND {domain_predicate("o")}"""
    else:
        params["nameKey"] = normalize_name(name)
        # An occasion's name part is `<name>~<token>`, exactly, the token at its date's
        # precision (`observations.OCCASION_TOKEN_PATTERN`); an empty name has no occasion key.
        params["nameKeyRe"] = (
            re.escape(params["nameKey"]) + "~" + OCCASION_TOKEN_PATTERN if params["nameKey"] else "(?!)"
        )
        params["nameLower"] = name.casefold()
        class_clause = ""
        if entity_class:
            params["entityClass"] = entity_class
            class_clause = "\n      AND o.entity_class = $entityClass"
        match = f"""
    MATCH (o)
    WHERE (o:Observation OR o:ObservationHistory)
      AND {domain_predicate("o")}
      AND (split(o.key, '|')[0] = $nameKey
           OR split(o.key, '|')[0] =~ $nameKeyRe
           OR toLower(o.name) = $nameLower
           OR toLower(o.canonical_name) = $nameLower){class_clause}"""

    status = known_status("o") if known_as_of else "CASE WHEN o:Observation THEN 'current' ELSE 'history' END"
    cypher = f"""{match}{filter_clause}
    RETURN o {{.*}} AS observation,
           {status} AS status
    ORDER BY o._valid_from, o.doc_id
    """
    rows = strip_internal_props(_run_read_query(cypher, params))
    approx = approximate_record_time_warning(
        sum(bool(row["observation"].get("_record_time_approx")) for row in rows)
    ) if known_as_of else None
    keys = sorted({row["observation"].get("key") for row in rows if row["observation"].get("key")})
    if property:
        rows = [
            {
                "value": row["observation"].get(property),
                "valid_from": row["observation"].get("_valid_from"),
                "valid_to": row["observation"].get("_valid_to"),
                "doc_id": row["observation"].get("doc_id"),
                "observation_id": row["observation"].get("id"),
                "status": row.get("status"),
            }
            for row in rows
        ]
    lookup = (
        {"entity_id": entity_id} if entity_id
        else {"key": key} if key
        else {"name": name, **({"entity_class": entity_class} if entity_class else {})}
    )
    return {
        **_domain_output(domains),
        "query_type": "graph",
        "command": "entity_history",
        **lookup,
        "keys": keys,
        "parameters": {
            **({"asOf": as_of} if as_of else {}),
            **({"knownAsOf": known_as_of} if known_as_of else {}),
            **({"property": property} if property else {}),
        },
        "rows": rows,
        **({"warnings": [approx]} if approx else {}),
    }


PART_MAX_PASSAGES = 50
PART_CANDIDATES = 10
PART_SECTIONS_SHOWN = 20


def _part_next(domains: list[str], document: str, number: str | None, path: str | None) -> str:
    from artmind import hints
    where = f"--number {hints.quote(number)}" if number else f"--path {hints.quote(path)}"
    return f"artmind query part {hints.domain_flags(domains)} --document {hints.quote(document)} {where} --compact"


def _find_document(domains: list[str], name: str) -> tuple[dict | None, list[str], dict]:
    """The document named `name` (case-insensitive name, vault path or id; a live one before its retired twin), else a unique
    document whose name is `name` plus a known extension. Returns (document, warnings, extra);
    `extra` holds `candidates` (ambiguous) or `closest` (no match) for the payload."""
    cypher = f"""
    MATCH (d)
    WHERE (d:Document OR d:DocumentHistory) AND {domain_predicate("d")}
      AND (toLower(d.name) = toLower($documentName) OR d.path = $documentName OR d.id = $documentName)
    WITH d, d:DocumentHistory AS retired, EXISTS {{ MATCH (n)-[:SUPERSEDES]->(d) WHERE (n:Document OR n:DocumentHistory) }} AS replaced
    RETURN d.id AS id, d.name AS name, d.title AS title, d.path AS path, d._domain AS _domain, retired,
           CASE WHEN replaced THEN 'superseded' WHEN retired THEN 'retired' ELSE 'current' END AS status
    ORDER BY retired, d.path
    LIMIT {PART_CANDIDATES + 1}
    """

    def lookup(documentName: str) -> list[dict]:
        rows = _run_read_query(cypher, {"domains": domains, "documentName": documentName})
        live = [r for r in rows if not r.get("retired")]
        return live or rows           # a document's retired twin never competes with the live one

    rows = lookup(name)
    if len(rows) == 1:
        return rows[0], [], {}
    if len(rows) > 1:
        candidates = [{k: r.get(k) for k in ("id", "name", "path", "_domain")} for r in rows[:PART_CANDIDATES]]
        return None, [f"{name!r} names more than one document; pass its id"], {"candidates": candidates}
    low = name.casefold()
    if not low.endswith(DOCUMENT_NAME_SUFFIXES):
        suffixed = _document_names_like(domains, names=[low + s for s in DOCUMENT_NAME_SUFFIXES])
        if len(suffixed) == 1:
            rows = lookup(suffixed[0])
            if len(rows) == 1:
                return rows[0], [f"no document named {name!r}; matched {suffixed[0]!r}"], {}
    stem = name
    for suffix in DOCUMENT_NAME_SUFFIXES:
        if low.endswith(suffix):
            stem = name[: -len(suffix)]
            break
    closest = [n for n in (_document_names_like(domains, fragment=stem) if stem.strip() else [])
               if n.casefold() != low]       # never the name just asked for: its `next` would loop
    return None, [f"no document named {name!r} in {', '.join(domains)}"], {"closest": closest}


def _locate_part_texts(passages: list[dict]) -> list[tuple[str, int, int | None]]:
    """For each passage: (text, head, offset) -- its text with what an earlier passage of the same
    chunk already showed removed, the number of leading characters of that text that are not source
    (a re-attached table header, or the blank line a gap in the source left), and the chunk-text
    offset of the first source character after the head (None when unknown)."""
    out: list[tuple[str, int, int | None]] = []
    prev_chunk, prev_end = None, None
    for p in passages:
        text = p.get("text") or ""
        start, end = p.get("char_start"), p.get("char_end")
        head, offset = 0, start if isinstance(start, int) else None
        if p.get("chunk_id") == prev_chunk and isinstance(prev_end, int) and isinstance(start, int):
            prefix = max(len(text) - (end - start), 0) if isinstance(end, int) else 0
            text = text[prefix + max(prev_end - start, 0):]
            offset = max(start, prev_end)
            if start > prev_end:
                text = "\n\n" + text      # the source had a break here (trimmed whitespace)
                head = 2
        elif isinstance(start, int) and isinstance(end, int):
            head = max(len(text) - (end - start), 0)
        out.append((text, head, offset))
        prev_chunk = p.get("chunk_id")
        prev_end = end if isinstance(end, int) else None
    return out


def _trim_part_texts(passages: list[dict]) -> list[str]:
    """Each passage's text with what an earlier passage of the same chunk already showed removed.
    A passage's text is its source span `[char_start, char_end)` plus, when it starts mid-table, the
    table header re-attached in front (`ingest.reattach_table_headers`), so `prefix` is the header's
    length; a later passage of the chunk drops the header and the span's overlap with the previous
    one. The first passage of a chunk keeps its header."""
    return [text for text, _, _ in _locate_part_texts(passages)]


def _body_base(row: dict) -> int | None:
    """Body offset of index 0 of the passage's chunk text (passage offsets are chunk-relative):
    the chunk's `char_start` less any table header re-attached in front of its text."""
    lo, hi, length = row.get("chunk_start"), row.get("chunk_end"), row.get("chunk_len")
    if not (isinstance(lo, int) and isinstance(hi, int)) or lo < 0 or hi < 0:
        return None            # -1: the chunk could not be anchored in the body
    return lo - (max(length - (hi - lo), 0) if isinstance(length, int) else 0)


def _span_trimmed(rows: list[dict], span: tuple[int, int]) -> tuple[list[dict], int]:
    """Rows (`passage` + chunk offsets, in order) cut to the body span `[start, end)`: each row's
    text keeps only the characters inside it, a row wholly outside is dropped. A row whose chunk
    offsets are unknown is kept as is and counted in the second value."""
    start, end = span
    passages = [r["passage"] for r in rows]
    kept, unlocated = [], 0
    for r, (text, head, offset) in zip(rows, _locate_part_texts(passages)):
        base = _body_base(r)
        if base is None or offset is None:
            unlocated += 1
            kept.append({**r["passage"], "text": text})
            continue
        body = text[head:]
        lo = base + offset
        hi = lo + len(body)
        if hi <= start or lo >= end:
            continue
        front, back = max(start - lo, 0), max(hi - end, 0)
        cut = body[front:len(body) - back]
        if not cut.strip():
            continue
        kept.append({**r["passage"], "text": (text[:head] if front == 0 else "") + cut})
    return kept, unlocated


def _section_sort_key(value) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", str(value))), str(value)


def _retired_with_document() -> str:
    """A retired document's passages are `:DocPassageHistory`; only those its retirement or supersession
    moved there (`lifecycle.REVIVABLE`) are its text; `resplit` and `version:<n>` ones are not."""
    from artmind.lifecycle import REVIVABLE        # lifecycle imports this module

    return REVIVABLE.format(v="p")


def _part_passage_rows(doc_id: str, *, number: str | None, path: str | None, history: bool = False) -> list[dict]:
    """One row per passage of the document in that part (`passage` + the total matched), in document
    order, at most PART_MAX_PASSAGES. `history`: the document is retired, read its history passages."""
    if number:
        where = "any(n IN coalesce(p.section_numbers, []) WHERE n = $number OR n STARTS WITH $number + '.')"
        params = {"number": number}
    else:
        where = "any(x IN coalesce(p.section_paths, []) WHERE toLower(x) CONTAINS toLower($path))"
        params = {"path": path}
    label = "DocPassageHistory" if history else "DocPassage"
    retired_filter = f" AND {_retired_with_document()}" if history else ""
    # Chunk ids are `{doc_id}_{seq:03d}`; the integer suffix puts document order ahead of the id text.
    return _run_read_query(
        f"""
        MATCH (p:{label} {{doc_id: $docId}})
        WHERE {where}{retired_filter}
        WITH p ORDER BY coalesce(toInteger(last(split(p.chunk_id, '_'))), 0), p.chunk_id, p.seq
        WITH collect(p) AS ps
        UNWIND ps[..$limit] AS q
        OPTIONAL MATCH (c1:DocChunk {{id: q.chunk_id}})
        OPTIONAL MATCH (c2:DocChunkHistory {{id: q.chunk_id}})
        WITH q, ps, coalesce(c1, c2) AS c
        RETURN q {{.id, .chunk_id, .seq, .char_start, .char_end, .section_path, .section_number,
                   .section_numbers, .text}} AS passage,
               size(ps) AS total,
               c.char_start AS chunk_start, c.char_end AS chunk_end, size(c.text) AS chunk_len
        """,
        {"docId": doc_id, "limit": PART_MAX_PASSAGES, **params},
    )


def _part_identity(domains: list[str], doc: dict, *, number: str | None, path: str | None, history: bool) -> dict | None:
    """The part itself (spec 2026-12-10 §9.3): the document's current observation carrying
    `_part_number` = `number` (or whose `_part_path` holds the fragment, the shallowest first) and
    its entity -- identity, class, type, family, declared measure and closed-value properties,
    members, citations out and in, earlier versions. None when the document has no such part
    (a domain that extracted none). The observation, not the entity, is read for the span: an
    entity shared through an identifier may carry another document's. `span` is for trimming."""
    label = "ObservationHistory" if history else "Observation"
    if number:
        where, params = "o._part_number = $number", {"number": number}
    else:
        where, params = "toLower(o._part_path) CONTAINS toLower($path)", {"path": path}
    rows = _run_read_query(
        f"""
        MATCH (o:{label} {{doc_id: $docId}})
        WHERE {where} AND o._span_start IS NOT NULL
        WITH o ORDER BY size(coalesce(o._part_path, '')), o._span_start LIMIT 1
        OPTIONAL MATCH (e:Entity)-[:AGGREGATES]->(o)
        RETURN o {{.*}} AS observation, e {{.*}} AS entity, e._id AS entity_id
        """,
        {"docId": doc["id"], **params},
    )
    if not rows or not isinstance(rows[0].get("observation"), dict):
        return None
    obs, ent = rows[0]["observation"], rows[0].get("entity") or {}
    cls, ptype = obs.get("entity_class") or ent.get("entity_class"), obs.get("type") or ent.get("type")
    key = obs.get("key") or ent.get("key")
    part: dict = {"key": key, "name": obs.get("name") or ent.get("name"), "class": cls, "type": ptype,
                  "number": obs.get("_part_number"), "path": obs.get("_part_path"), "kind": obs.get("_part_kind"),
                  "family": None, "properties": {}}
    decl = _part_class_decl(doc.get("_domain") or obs.get("_domain"), cls)
    if decl is not None:
        from artmind.schema_validate import type_family
        part["family"] = type_family(decl, ptype)
        props = decl.get("properties") if isinstance(decl.get("properties"), dict) else {}
        for k, pd in props.items():
            if isinstance(pd, dict) and ("unit" in pd or "values" in pd):
                value = obs.get(k) if obs.get(k) is not None else ent.get(k)
                if value is not None:
                    part["properties"][str(k)] = value
    if isinstance(obs.get("_span_start"), int) and isinstance(obs.get("_span_end"), int):
        part["span"] = [obs["_span_start"], obs["_span_end"]]
    part["members"], part["cites"], part["cited_by"] = [], [], []
    if rows[0].get("entity_id"):
        for r in _run_read_query(
            f"""
            MATCH (e:Entity {{_id: $entityId}})-[r:RELATES_TO]-(t:Entity)
            WHERE r.rel_type IN $relTypes AND {domain_predicate("t")}
            OPTIONAL MATCH (t)-[:AGGREGATES]->(to:Observation)
            WITH e, r, t, collect(DISTINCT to.doc_id) AS docIds
            OPTIONAL MATCH (d:Document) WHERE d.id IN docIds AND {domain_predicate("d")}
            RETURN startNode(r) = e AS outgoing, r.rel_type AS rel_type, t.name AS name, t.key AS key,
                   t._part_number AS number, t._span_start AS span_start, collect(DISTINCT d.name) AS documents
            ORDER BY coalesce(span_start, 0), name
            """,
            {"entityId": rows[0]["entity_id"], "relTypes": ["HAS_MEMBER", "AMENDS", "REFERS_TO"],
             "domains": domains},
        ):
            if r.get("rel_type") == "HAS_MEMBER":
                if r.get("outgoing"):
                    part["members"].append(r.get("name"))
                continue
            item = {"rel_type": r.get("rel_type"), "name": r.get("name"), "number": r.get("number"),
                    "key": r.get("key"), "documents": r.get("documents") or []}
            part["cites" if r.get("outgoing") else "cited_by"].append(item)
    part["no_relations"] = not rows[0].get("entity_id")
    part["versions"] = []
    if key:
        for r in _run_read_query(
            f"""
            MATCH (h:ObservationHistory {{key: $key}})
            WHERE {domain_predicate("h")}
            RETURN h.doc_id AS doc_id, h.doc_version AS doc_version, h._retired_at AS _retired_at,
                   h.name AS title
            ORDER BY h._retired_at DESC, h.id
            LIMIT {PART_CANDIDATES * 2}
            """,
            {"key": key, "domains": domains},
        ):
            part["versions"].append({k: r.get(k) for k in ("doc_id", "doc_version", "_retired_at", "title")})
    return part


def _part_class_decl(domain: str | None, cls: str | None) -> dict | None:
    """The class declaration from this machine's schema for `domain`, None when unreadable."""
    if not domain or not cls:
        return None
    try:
        from artmind.temporal import load_schema
        decl = (load_schema(domain).get("entity_types") or {}).get(cls)
    except Exception as exc:   # a missing or malformed schema only costs the family and measures
        logger.warning(f"part lookup: {domain}: schema unreadable: {exc}")
        return None
    return decl if isinstance(decl, dict) else None


def part_passages(
    domains: "str | Sequence[str]", document: str, *, number: str | None = None, path: str | None = None,
) -> dict:
    """A part's text by document and clause number or path fragment (spec 2026-12-10 §9.3).

    `number` returns the document's current passages that start in that clause or inside one of
    its sub-clauses (`12` holds `12.1`, `12.3.1`); a clause that continues into a later chunk is
    only seen by `number` where a passage there carries the number. `path` is a case-insensitive
    fragment of the chunk's `header_path` joined to the passage's `section_path`, so it also finds
    a section continuing into a later chunk. Rows are the passages in document order; each row's
    `text` has what the previous passage of its chunk already showed removed (overlap and a
    re-attached table header; a gap in the source opens with a blank line), so concatenating the
    rows' text gives the section. `number` returns passages that start in the clause or contain
    its start, so it may include the tail of the previous clause. `document.status` is `current`,
    `superseded` or `retired`; a retired document is read from its history passages. The payload has
    no top-level `text`, so the output budget cuts and pages whole rows. When the document's domain extracted parts, `part` carries the part
    (key, class, type, family, declared measures, members, `cites`, `cited_by`, `versions`) and each
    row's `text` is cut to the part's span (passage offsets are chunk-relative; the chunk's `char_start`
    makes them body offsets); without parts the payload has no `part` and rows are whole."""
    from artmind import passages as passage_module

    domains = normalize_domains(domains)
    document = (document or "").strip()
    if not document:
        raise ValueError("--document is required")
    number = (number or "").strip().rstrip(".").strip() or None
    path = (path or "").strip() or None
    if (number is None) == (path is None):
        raise ValueError("pass exactly one of --number or --path")
    doc, warnings, extra = _find_document(domains, document)
    out = {
        **_domain_output(domains),
        "query_type": "graph",
        "parameters": {"document": document, **({"number": number} if number else {"path": path})},
        "document": doc,
        "rows": [],
        "rows_total": 0,
        "truncated": False,
        "warnings": warnings,
        **extra,
    }
    if doc is None:
        if extra.get("candidates"):
            out["next"] = _part_next(domains, extra["candidates"][0]["id"], number, path)
        elif extra.get("closest"):
            out["next"] = _part_next(domains, extra["closest"][0], number, path)
        return out
    if doc.get("status") in ("superseded", "retired"):
        successor = _run_read_query(
            """
            MATCH (n)-[:SUPERSEDES]->(d {id: $docId})
            WHERE (n:Document OR n:DocumentHistory)
            RETURN n.id AS id, n.name AS name
            ORDER BY n._valid_from DESC, n.id
            LIMIT 1
            """,
            {"docId": doc["id"]},
        )
        note = f"{doc.get('name') or doc['id']!r} is {doc['status']}"
        if successor:
            note += f" by {successor[0].get('name') or successor[0]['id']!r}"
            out["next"] = _part_next(domains, successor[0]["id"], number, path)
        out["warnings"].append(note + "; its text may be out of date")
    history = bool(doc.get("retired"))
    part = _part_identity(domains, doc, number=number, path=path, history=history)
    rows = _part_passage_rows(doc["id"], number=number, path=path, history=history)
    found = [r["passage"] for r in rows]
    out["rows_total"] = rows[0].get("total", len(found)) if rows else 0
    out["truncated"] = out["rows_total"] > len(found)
    if part and isinstance(part.get("span"), list) and rows:
        found, unlocated = _span_trimmed(rows, (part["span"][0], part["span"][1]))
        out["rows"] = found
        out["rows_total"] = max(out["rows_total"] - (len(rows) - len(found)), len(found))
        out["truncated"] = out["rows_total"] > len(found)
        if unlocated:
            out["warnings"].append(
                f"{unlocated} passage(s) could not be placed in the body (chunk offsets missing); shown whole")
    else:
        out["rows"] = [{**{k: v for k, v in p.items() if k != "text"}, "text": text}
                       for p, text in zip(found, _trim_part_texts(found))]
    if part:
        if part.get("no_relations"):
            out["warnings"].append("relations are not shown for this part (it has no current entity, "
                                   "e.g. its document is retired)")
        out["part"] = {k: v for k, v in part.items() if k not in ("span", "no_relations")}
    if not found:
        what = f"no section {number}" if number else f"no section matching {path!r}"
        state = _run_read_query(
            """
            MATCH (p:%s {doc_id: $docId})%s
            RETURN count(p) AS total,
                   sum(CASE WHEN p._split_key = $splitKey THEN 1 ELSE 0 END) AS current,
                   [x IN collect(DISTINCT p.section_number) WHERE x IS NOT NULL][..$shown] AS sections
            """ % ("DocPassageHistory" if history else "DocPassage",
                   f" WHERE {_retired_with_document()}" if history else ""),
            {"docId": doc["id"], "splitKey": passage_module.split_key(), "shown": PART_SECTIONS_SHOWN},
        )
        row = state[0] if state else {}
        total, current = row.get("total") or 0, row.get("current") or 0
        out["passages_current"] = total > 0 and current == total
        if total and current < total and not history:
            out["warnings"].append(
                "passages predate structure-aware splitting; run `artmind ingest embed-passages`")
        else:
            sections = ", ".join(str(s) for s in sorted(row.get("sections") or [], key=_section_sort_key))
            out["warnings"].append(
                f"{what} in this document" + (f"; sections present: {sections}" if sections else ""))
            if history:
                out["warnings"].append("a retired document's passages keep the cut they had when it was retired")
    return out


#: Most documents a `document-history` name can match before it stops.
DOCUMENT_HISTORY_MAX_DOCUMENTS = 10


DOCUMENT_NAME_SUFFIXES = (".md", ".pdf", ".docx", ".txt", ".html")
DOCUMENT_CLOSEST_LIMIT = 5


def _document_names_like(domains: list[str], *, names: list[str] | None = None, fragment: str | None = None) -> list[str]:
    """Live or retired document names: exact (casefolded) members of `names`, or containing `fragment`."""
    if names is not None:
        where, params = "toLower(d.name) IN $names", {"names": names}
    else:
        where, params = "toLower(d.name) CONTAINS toLower($fragment)", {"fragment": fragment}
    rows = _run_read_query(
        f"""
        MATCH (d)
        WHERE (d:Document OR d:DocumentHistory) AND {domain_predicate("d")} AND {where}
        RETURN DISTINCT d.name AS name
        ORDER BY name
        LIMIT $limit
        """,
        {"domains": domains, "limit": DOCUMENT_CLOSEST_LIMIT, **params},
    )
    return [r["name"] for r in rows if r.get("name")]


def document_history(
    domains: "str | Sequence[str]", document_name: str, known_as_of: str | None = None,
) -> dict:
    """What each ingested version of one document asserted: its current
    `:Observation`s next to the `:ObservationHistory` its earlier versions
    left behind.

    A re-ingest (`ingest._retract_prior_version`) demotes the prior
    version's observations, then writes the new version; an observation id
    is deterministic per chunk + canonical name + class + domain, so a fact
    the new version still states is revived in place (`current`, its
    `doc_version` bumped) and only a fact it no longer states stays
    `history` — with the `doc_version` that last asserted it. A renamed or
    corrected entity therefore shows up in `dropped_keys`: keys an earlier
    version asserted that the current one no longer does. (Which current
    keys are *new* is not recoverable: a kept fact's revived observation
    looks the same as a new one.)

    Chunk text is not versioned: a chunk id is `{doc_id}_{seq}`, so the new
    version's chunk replaces the old one's text under the same id, and a
    history observation's `chunk_id` names a chunk that now holds the
    current text. The earlier text survives only in the vault's git history
    (the note, and its `kg/<domain>/<folder>/` staging files).

    Matches `:Document` and retired `:DocumentHistory` nodes whose `name`
    equals `document_name` ignoring case, or whose `path` or `id` equals it.
    When none does, a name missing its extension (`.md`, `.pdf`, `.docx`,
    `.txt`, `.html`) is matched if exactly one document fits: the result
    carries `matched_name` and a warning. Otherwise the rows are empty and
    `closest` lists up to 5 similar document names, with a runnable `next`.

    `known_as_of` reads record time: only observations the graph held then
    (`known_predicate`), with `status` and the document's `retired` as of that
    moment.
    """
    domains = normalize_domains(domains)
    document_name = (document_name or "").strip()
    if not document_name:
        raise ValueError("--documentName is required")
    known_as_of = resolve_known_as_of(known_as_of)
    if known_as_of:
        obs_known = f" AND {known_predicate('o')}"
        obs_status = known_status("o")
        doc_retired = "NOT (d._retired_at IS NULL OR d._retired_at > $knownAsOf)"
        approx_return = ",\n               sum(CASE WHEN o._record_time_approx THEN 1 ELSE 0 END) AS approx"
    else:
        obs_known = approx_return = ""
        obs_status = "CASE WHEN o:Observation THEN 'current' ELSE 'history' END"
        doc_retired = "d:DocumentHistory"
    approx_count = 0

    def _rows_for(name: str) -> tuple[list[dict], bool]:
        nonlocal approx_count
        params = {
            "domains": domains,
            "documentName": name,
            "limit": DOCUMENT_HISTORY_MAX_DOCUMENTS + 1,
            **({"knownAsOf": known_as_of} if known_as_of else {}),
        }
        cypher = f"""
        MATCH (d)
        WHERE (d:Document OR d:DocumentHistory)
          AND {domain_predicate("d")}
          AND (toLower(d.name) = toLower($documentName)
               OR d.path = $documentName
               OR d.id = $documentName)
        WITH d ORDER BY d.path LIMIT $limit
        OPTIONAL MATCH (o)
        WHERE (o:Observation OR o:ObservationHistory) AND o.doc_id = d.id{obs_known}
        WITH d, o ORDER BY o.doc_version, o.key
        RETURN d {{.id, .name, .path, .version}} AS document,
               {doc_retired} AS retired,
               collect(CASE WHEN o IS NULL THEN null ELSE o {{
                   .id, .name, .entity_class, .key, .chunk_id, .doc_version,
                   .description, ._valid_from,
                   status: {obs_status}
               }} END) AS observations{approx_return}
        """
        found = _run_read_query(cypher, params)
        rows = []
        for row in found[:DOCUMENT_HISTORY_MAX_DOCUMENTS]:
            approx_count += row.get("approx") or 0
            observations = row.get("observations") or []
            current = {o.get("key") for o in observations if o.get("status") == "current"}
            history = {o.get("key") for o in observations if o.get("status") == "history"}
            current.discard(None)
            history.discard(None)
            rows.append({
                "document": row.get("document"),
                "retired": bool(row.get("retired")),
                "summary": {
                    "current": sum(o.get("status") == "current" for o in observations),
                    "history": sum(o.get("status") == "history" for o in observations),
                    "history_versions": sorted(
                        {o["doc_version"] for o in observations
                         if o.get("status") == "history" and o.get("doc_version") is not None}
                    ),
                },
                "dropped_keys": sorted(history - current),
                "observations": observations,
            })
        return rows, len(found) > DOCUMENT_HISTORY_MAX_DOCUMENTS

    def _approx_warned(out: dict) -> dict:
        warning = approximate_record_time_warning(approx_count)
        if warning:
            out["warnings"] = [*(out.get("warnings") or []), warning]
        return out

    rows, truncated = _rows_for(document_name)
    out: dict = {
        **_domain_output(domains),
        "query_type": "graph",
        "command": "document_history",
        "document_name": document_name,
        **({"known_as_of": known_as_of} if known_as_of else {}),
        "truncated": truncated,
        "rows": rows,
    }
    if rows:
        return _approx_warned(out)
    # Nothing by exact name, path or id (spec 2026-10-22 §5.4.4): a unique
    # suffixed name is used, with a warning; otherwise name the closest ones.
    low = document_name.casefold()
    suffixed = (
        []
        if low.endswith(DOCUMENT_NAME_SUFFIXES)
        else _document_names_like(domains, names=[low + s for s in DOCUMENT_NAME_SUFFIXES])
    )
    if len(suffixed) == 1:
        rows, truncated = _rows_for(suffixed[0])
        out.update(rows=rows, truncated=truncated, matched_name=suffixed[0],
                   warnings=[f"no document named {document_name!r}; matched {suffixed[0]!r}"])
        return _approx_warned(out)
    stem = document_name
    for suffix in DOCUMENT_NAME_SUFFIXES:
        if low.endswith(suffix):
            stem = document_name[: -len(suffix)]
            break
    out["closest"] = _document_names_like(domains, fragment=stem) if stem.strip() else []
    if out["closest"]:
        out["next"] = (
            f"artmind query document-history --domain {shlex.quote(','.join(domains))} "
            "--documentName <one of closest> --compact"
        )
    return out


# ── hierarchy ────────────────────────────────────────────────────────────────
#
# Design: docs/superpowers/specs/2026-10-02-graph-hierarchy-traversal-design.md
#
# Why a bounded BFS in Python rather than one Cypher query: every entity-to-
# entity edge is `:RELATES_TO` with the real meaning in `rel_type`, and that
# meaning points child->parent for some rel types (reports_to) and parent->
# child for others (manages) in the same org chart. A variable-length Cypher
# pattern can't express "stop expanding a node I've already visited" (so a
# cycle or a dense DAG enumerates exponentially), can't report *where* it
# stopped, and can't tell multi-parent nodes from a cycle. A level-at-a-time
# BFS makes every one of those safeguards an explicit, testable step.

HIERARCHY_MAX_DEPTH = 10
HIERARCHY_DEFAULT_DEPTH = 5
HIERARCHY_DEFAULT_LIMIT = 1500
HIERARCHY_MAX_LIMIT = 2000

# Caps how many back edges the response body carries; `summary.back_edges`
# always holds the true count. A dense DAG can produce far more of these than
# anyone would read.
_HIERARCHY_BACK_EDGES_CAP = 50


def _run_in_session(session, cypher: str, params: dict) -> list[dict]:
    """Like `_run_read_query`, but reuses an already-open session.

    `hierarchy` makes several round trips (one BFS level each) that must all
    see the same read snapshot and share one driver round trip budget --
    `_run_read_query` opens a fresh `read_session()` per call, which is right
    for every single-query command but wrong here.
    """
    return [serialize_record(record) for record in session.run(cypher, **params)]


def _flatten_repeatable(value: "str | Sequence[str] | None") -> list[str]:
    """Flatten a str/sequence of (possibly comma-separated) values into a
    deduped, stripped list, same splitting rule as `normalize_domains` but
    without that function's "at least one" requirement -- every caller here
    (childOf/parentOf/nodeClass) is optional."""
    if not value:
        return []
    raw: list[str] = [value] if isinstance(value, str) else list(value)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        for part in str(item).split(","):
            v = part.strip()
            if v and v not in seen:
                seen.add(v)
                out.append(v)
    return out


def _normalize_rel_types(value: "str | Sequence[str] | None") -> list[str]:
    """Flatten + normalize a str/sequence of rel types, same rule ingestion
    writes `rel_type` with (`ingest.py`'s relationship-write path: upper-case,
    non-alphanumerics to `_`), so a `--childOf "reports to"` matches what is
    actually stored."""
    out: list[str] = []
    seen: set[str] = set()
    for item in _flatten_repeatable(value):
        rel = re.sub(r"[^A-Za-z0-9_]", "_", item).upper()
        if rel and rel not in seen:
            seen.add(rel)
            out.append(rel)
    return out


def _hierarchy_level_query(direction: str) -> str:
    """Cypher for one BFS level: expand `$frontier` by one hop along the
    `--childOf`/`--parentOf` edge spec.

    `direction='down'`: a `childOf` rel type matches when the *candidate* `c`
    is the edge's startNode (child-points-at-parent), a `parentOf` rel type
    matches when the *frontier node* `p` is the startNode (parent-points-at-
    child). `direction='up'` walks ancestors by swapping which side must be
    the startNode for each set -- same edge spec, orientation reversed, so
    one mental model (and one query shape) covers both directions.
    """
    if direction == "up":
        child_match, parent_match = "startNode(r) = p", "startNode(r) = c"
    else:
        child_match, parent_match = "startNode(r) = c", "startNode(r) = p"
    return f"""
    UNWIND $frontier AS pid
    MATCH (p:Entity {{_id: pid}})-[r:RELATES_TO]-(c:Entity)
    WHERE {domain_predicate("c")}
      AND (   (r.rel_type IN $childOf  AND {child_match})
           OR (r.rel_type IN $parentOf AND {parent_match}))
      AND ($nodeLabels IS NULL OR any(l IN labels(c) WHERE l IN $nodeLabels))
    RETURN pid AS parent_id, c {{._id, .name, .entity_class}} AS node, r.rel_type AS via,
           r.role AS role
    ORDER BY parent_id, node.name
    LIMIT $levelCap
    """


def hierarchy_edge_candidates(
    session, domains: list[str], root_id: str, node_labels: "list[str] | None" = None
) -> list[dict]:
    """Discovery mode: the `rel_type` vocabulary one hop around `root_id`.

    `graph metadata` only ever reports the Neo4j relationship *type*, which is
    always `RELATES_TO` -- this is the only cheap way to learn which
    `rel_type` values actually surround an entity, and which direction they
    run, before picking a `--childOf`/`--parentOf` edge spec. Convention: an
    `in` edge (the neighbour is the edge's startNode) means the neighbour
    points at the root, e.g. for `REPORTS_TO` that makes the neighbour a
    child.
    """
    cypher_params: dict = {"domains": domains, "rootId": root_id, "nodeLabels": node_labels}
    cypher = f"""
    MATCH (p:Entity {{_id: $rootId}})-[r:RELATES_TO]-(c:Entity)
    WHERE {domain_predicate("c")}
      AND ($nodeLabels IS NULL OR any(l IN labels(c) WHERE l IN $nodeLabels))
    WITH r.rel_type AS relType,
         CASE WHEN startNode(r) = c THEN 'in' ELSE 'out' END AS direction,
         c.entity_class AS neighborClass, r.role AS role
    RETURN relType AS rel_type, direction, count(*) AS count,
           collect(DISTINCT neighborClass) AS neighbor_classes,
           collect(DISTINCT role) AS roles
    ORDER BY count DESC, relType
    """
    return _run_in_session(session, cypher, cypher_params)


def _resolve_hierarchy_root(
    session,
    domains: list[str],
    entity_id: str | None,
    entity_name: str | None,
    entity_class: str | None,
) -> dict:
    """The walk's root. An id must match exactly (0 or 1 rows, ids are
    unique); a name (+ optional class) must match exactly one entity or the
    command errors out listing every candidate -- a fan-out here would
    silently merge separate trees, which `_entity_selector`'s normal
    CONTAINS-match callers tolerate but a traversal root cannot.
    """
    if not entity_id and not entity_name:
        raise ValueError("--entityId or --entityName is required")
    cypher_params: dict = {"domains": domains}
    selector = _entity_selector({"entityId": entity_id, "entityName": entity_name}, cypher_params, "e")
    class_filter = f" AND e:{normalize_entity_class(entity_class)}" if entity_class else ""
    rows = _run_in_session(
        session,
        f"""
        MATCH (e:Entity)
        WHERE {domain_predicate("e")}
          AND {selector}{class_filter}
        RETURN e {{._id, .name, .entity_class}} AS entity
        ORDER BY e.name
        """,
        cypher_params,
    )
    if not rows:
        descriptor = entity_id or entity_name
        raise ValueError(f"No entity found matching {descriptor!r}")
    if len(rows) > 1:
        candidates = "; ".join(f"{r['entity']['name']} ({r['entity']['_id']})" for r in rows)
        raise ValueError(
            f"--entityName {entity_name!r} matched {len(rows)} entities -- "
            f"pass --entityId instead: {candidates}"
        )
    return rows[0]["entity"]


def hierarchy(
    domains: "str | Sequence[str]",
    entity_id: str | None = None,
    entity_name: str | None = None,
    entity_class: str | None = None,
    child_of: "str | Sequence[str] | None" = None,
    parent_of: "str | Sequence[str] | None" = None,
    direction: str = "down",
    max_depth: int = HIERARCHY_DEFAULT_DEPTH,
    limit: int = HIERARCHY_DEFAULT_LIMIT,
    node_class: "str | Sequence[str] | None" = None,
    question: str | None = None,
) -> dict:
    """Bounded BFS over the `--childOf`/`--parentOf` edge spec, rooted at one
    resolved entity. Neither option given -> discovery mode: no traversal,
    just the `rel_type` vocabulary around the root (`edge_candidates`).

    All levels run inside one `read_session()` -- a cycle or a dense matrix
    org can mean several round trips, and they must all see one consistent
    read snapshot rather than drifting across separately-opened sessions.
    """
    domains = normalize_domains(domains)
    max_depth = int(max_depth)
    if not (1 <= max_depth <= HIERARCHY_MAX_DEPTH):
        raise ValueError(f"--maxDepth must be between 1 and {HIERARCHY_MAX_DEPTH}; got {max_depth}")
    limit = int(limit)
    if not (1 <= limit <= HIERARCHY_MAX_LIMIT):
        raise ValueError(f"--limit must be between 1 and {HIERARCHY_MAX_LIMIT}; got {limit}")
    if direction not in ("down", "up"):
        raise ValueError("--direction must be 'down' or 'up'")

    child_rels = _normalize_rel_types(child_of)
    parent_rels = _normalize_rel_types(parent_of)
    overlap = sorted(set(child_rels) & set(parent_rels))
    if overlap:
        raise ValueError(
            f"Relationship type(s) {', '.join(overlap)} cannot appear in both "
            "--childOf and --parentOf"
        )
    node_labels = [normalize_entity_class(c) for c in _flatten_repeatable(node_class)] or None

    with read_session() as session:
        root = _resolve_hierarchy_root(session, domains, entity_id, entity_name, entity_class)
        root_id = root["_id"]

        output_parameters: dict = {}
        if entity_id:
            output_parameters["entityId"] = entity_id
        if entity_name:
            output_parameters["entityName"] = entity_name
        if entity_class:
            output_parameters["entityClass"] = normalize_entity_class(entity_class)
        if node_labels:
            output_parameters["nodeClass"] = node_labels

        if not child_rels and not parent_rels:
            candidates = hierarchy_edge_candidates(session, domains, root_id, node_labels)
            return {
                **_domain_output(domains),
                "query_type": "graph",
                "command": "hierarchy",
                "parameters": output_parameters,
                "question": question,
                "root": root,
                "edge_candidates": candidates,
            }

        output_parameters["childOf"] = child_rels
        output_parameters["parentOf"] = parent_rels
        output_parameters["maxDepth"] = max_depth
        output_parameters["limit"] = limit

        level_cypher = _hierarchy_level_query(direction)
        visited: dict[str, dict] = {root_id: {"depth": 0, "parents": []}}
        rows_by_id: dict[str, dict] = {}
        back_edges: list[dict] = []
        total_nodes = 0
        truncated = False
        truncated_reason: str | None = None
        max_depth_reached = 0

        frontier = [root_id]
        depth = 0
        while depth < max_depth and frontier:
            depth += 1
            budget_left = limit - total_nodes
            level_cap = budget_left + 1
            level_rows = _run_in_session(
                session,
                level_cypher,
                {
                    "domains": domains,
                    "frontier": frontier,
                    "childOf": child_rels,
                    "parentOf": parent_rels,
                    "nodeLabels": node_labels,
                    "levelCap": level_cap,
                },
            )
            hit_cap = len(level_rows) > budget_left
            new_frontier: list[str] = []
            for row in level_rows[:budget_left]:
                parent_id = row["parent_id"]
                node = row["node"]
                rel_type = row["via"]
                child_id = node["_id"]
                if child_id not in visited:
                    visited[child_id] = {
                        "depth": depth,
                        "parents": [{"_id": parent_id, "rel_type": rel_type}],
                    }
                    rows_by_id[child_id] = node
                    new_frontier.append(child_id)
                    total_nodes += 1
                elif visited[child_id]["depth"] == depth:
                    visited[child_id]["parents"].append({"_id": parent_id, "rel_type": rel_type})
                else:
                    back_edges.append({"from": parent_id, "to": child_id, "rel_type": rel_type})
            # Only count this depth as "reached" if it actually surfaced a new
            # node (or was where the limit cut things off) -- a level whose
            # rows were all back-edges/multi-parent re-visits found nothing
            # new, so by_depth has no entry for it and max_depth_reached must
            # not claim one either (this is what the live banking-adjacent
            # performance_management check caught: depth 5 returned zero new
            # rows yet still advanced the counter past depth 4's real stop).
            if new_frontier or hit_cap:
                max_depth_reached = depth
            if hit_cap:
                truncated, truncated_reason = True, "limit"
                frontier = []
                break
            frontier = new_frontier

        if not truncated and frontier:
            probe_rows = _run_in_session(
                session,
                level_cypher,
                {
                    "domains": domains,
                    "frontier": frontier,
                    "childOf": child_rels,
                    "parentOf": parent_rels,
                    "nodeLabels": node_labels,
                    "levelCap": 1,
                },
            )
            if probe_rows:
                truncated, truncated_reason = True, "max_depth"

        rows = [
            {**rows_by_id[nid], "depth": v["depth"], "parents": v["parents"]}
            for nid, v in visited.items()
            if nid != root_id
        ]
        by_depth: dict[str, int] = {}
        by_class: dict[str, int] = {}
        multi_parent = 0
        for nid, v in visited.items():
            if nid == root_id:
                continue
            depth_key = str(v["depth"])
            by_depth[depth_key] = by_depth.get(depth_key, 0) + 1
            cls = rows_by_id[nid].get("entity_class")
            if cls:
                by_class[cls] = by_class.get(cls, 0) + 1
            if len(v["parents"]) > 1:
                multi_parent += 1

        summary = {
            "total": len(rows),
            "by_depth": by_depth,
            "by_class": by_class,
            "max_depth_reached": max_depth_reached,
            "truncated": truncated,
            "truncated_reason": truncated_reason,
            "multi_parent": multi_parent,
            "back_edges": len(back_edges),
        }

        return {
            **_domain_output(domains),
            "query_type": "graph",
            "command": "hierarchy",
            "direction": direction,
            "parameters": output_parameters,
            "question": question,
            "root": root,
            "rows": rows,
            "summary": summary,
            "back_edges": back_edges[:_HIERARCHY_BACK_EDGES_CAP],
        }
