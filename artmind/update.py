# artmind/update.py
import json
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import yaml
from loguru import logger

from artmind.db import (
    _create_update_draft,
    _create_update_session,
    _get_latest_pending_draft,
    _get_update_session,
    _list_update_sessions,
    _update_draft_status,
    _update_session_status,
)
from artmind.extraction import (
    build_properties_prompt,
    embed_document,
    embed_key,
    extract_with_retry,
)
from artmind.graph_query import neo4j_session, read_session
from artmind.ingest import (
    RESERVED_REL_TYPES,
    UPDATE_FOLDER_PREFIX,
    USER_CHAT_SOURCE_KIND,
    _commit_document_tx,
    _load_staged,
    _sanitize_label,
    embed_missing_entity_embeddings,
    write_staging,
)
from paths import DOMAIN_SCHEMAS_DIR
from artmind.vault import RELATIVE, vault_ref
from utils.functions import load_env, resolve_llm_model


def _classify_input(text: str) -> str:
    text = text.strip()
    if len(text) > 500:
        return "bulk"
    lower = text.lower()
    sentences = [s.strip() for s in text.split(".") if s.strip()]
    if len(sentences) <= 1:
        if any(kw in lower for kw in ("todo", "task", "remind", "need to", "should")):
            return "todo"
        return "atomic_fact"
    return "passage"


def extract_facts(
    text: str, domain: str, schema: dict, text_model: str | None = None
) -> dict:
    """The facts of `text` through the linking calls (spec 2026-12-10 §6.4), as `ingest` extracts
    a chunk: call 1 links mentions to the domain vocabulary, call 2 relates them, the code checks
    drop what the schema does not allow (`drops`: counts by reason). A mention linked to a
    vocabulary entry keeps the entry's name, so `find_candidates` matches it exactly."""
    from artmind.linking import run as linking_run
    from artmind.observations import declared_property_keys
    from artmind.vocabulary import model as vocab_model

    env = load_env()
    model = resolve_llm_model(env, text_model)

    vocab = vocab_model.load_for(domain)
    if not vocab.entries:
        logger.warning("domain {!r} has an empty vocabulary; linking proposes every name", domain)

    # Only classes that declare a property are asked (spec 2026-11-15 §2.3).
    with_props = {c for c, keys in declared_property_keys(schema).items() if keys}

    def step(name: str, build) -> tuple[list, bool]:
        return extract_with_retry(f"update_{name}", model, build(text))

    def properties_step(linked: list[dict]) -> tuple[list, bool]:
        prop_entities = [e for e in linked if e.get("entity_class") in with_props]
        if not prop_entities:
            return [], True
        return extract_with_retry(
            "update_properties", model, build_properties_prompt(text, prop_entities, schema)
        )

    linked = linking_run.extract_text(
        text, schema, domain=domain, vocab=vocab, step=step, properties_step=properties_step,
    )

    props_by_id = {
        p.get("id", p.get("name", "")): p.get("properties") or {} for p in linked.properties
    }
    entities = [
        {
            "temp_id": e.get("id", f"e{i}"),
            "name": e.get("name", ""),
            "entity_class": e.get("entity_class", "UNKNOWN"),
            "properties": props_by_id.get(e.get("id")) or props_by_id.get(e.get("name")) or {},
        }
        for i, e in enumerate(linked.entities)
    ]
    temp_of = {e.get("id"): ent["temp_id"] for e, ent in zip(linked.entities, entities)}
    relationships = [
        {
            "source_temp_id": temp_of[r["source_id"]],
            "target_temp_id": temp_of[r["target_id"]],
            "rel_type": r.get("rel_type", "RELATED_TO"),
            "description": r.get("context", ""),
            "role": r.get("role"),
            "_derivation": r.get("_derivation"),
        }
        for r in linked.relationships
        if r.get("source_id") in temp_of and r.get("target_id") in temp_of
    ]

    return {"entities": entities, "relationships": relationships,
            "drops": dict(linked.drops.counts)}


def find_candidates(
    entity_name: str, entity_class: str, domain: str, top_n: int = 5
) -> list[dict]:
    # Lucene fulltext scores are unbounded (often 4-8), so exact matches must be
    # ranked via a separate flag rather than a remapped score, or they lose to
    # fuzzy hits. Same-class candidates rank next: `link` resolves by
    # name + entity_class, so cross-class candidates are rarely the right target.
    cypher_domain = """
    CALL db.index.fulltext.queryNodes('entity_name_ft', $name)
    YIELD node AS e, score AS ftScore
    WHERE (e._domain = $domain OR e._domain STARTS WITH ($domain + '.'))
    RETURN elementId(e) AS node_id, e.name AS name, e.entity_class AS entity_class,
           e.description AS context_snippet, ftScore AS match_score,
           (toLower(e.name) = toLower($name)) AS is_exact
    ORDER BY is_exact DESC, (e.entity_class = $entity_class) DESC,
             match_score DESC, size(e.name) ASC
    LIMIT $top_n
    """
    cypher_global = """
    CALL db.index.fulltext.queryNodes('entity_name_ft', $name)
    YIELD node AS e, score AS ftScore
    RETURN elementId(e) AS node_id, e.name AS name, e.entity_class AS entity_class,
           e.description AS context_snippet, ftScore AS match_score,
           (toLower(e.name) = toLower($name)) AS is_exact
    ORDER BY is_exact DESC, (e.entity_class = $entity_class) DESC,
             match_score DESC, size(e.name) ASC
    LIMIT $top_n
    """
    with neo4j_session() as session:
        rows = session.run(
            cypher_domain, domain=domain, name=entity_name,
            entity_class=entity_class, top_n=top_n,
        ).data()
        if not rows:
            rows = session.run(
                cypher_global, name=entity_name,
                entity_class=entity_class, top_n=top_n,
            ).data()
    return rows


def find_supersession_candidates(
    source_node_id: str, rel_type: str, target_name: str, top_n: int = 3
) -> list[dict]:
    """Existing (source)-[rel_type]->(other) `RELATES_TO` edges to a DIFFERENT
    target than the one just extracted — a signal the new fact replaces the
    old one rather than adding beside it (e.g. a branch's headed_by changing
    from one manager to another). Matched by elementId since `source_node_id`
    comes from `find_candidates`.

    Resolved down to the underlying `ASSERTS_RELATION` edge id(s) — via
    `AGGREGATES` on both sides — since that is what a resolution's `retracts`
    field can actually act on. Entity-level supersession no longer exists;
    what a confirmed candidate retracts is the specific relationship
    assertion(s) behind the aggregate, not the target entity itself. Purely a
    suggestion surfaced to the user; never applied automatically.
    """
    sanitized_type = _sanitize_label(rel_type)
    cypher = """
    MATCH (s:Entity) WHERE elementId(s) = $sourceNodeId
    MATCH (s)-[r:RELATES_TO]->(existing:Entity)
    WHERE r.rel_type = $relType AND toLower(existing.name) <> toLower($targetName)
    OPTIONAL MATCH (s)-[:AGGREGATES]->(:Observation)-[ar:ASSERTS_RELATION]->(:Observation)<-[:AGGREGATES]-(existing)
    WHERE ar.rel_type = $relType
    RETURN elementId(existing) AS node_id, existing.name AS name,
           existing.entity_class AS entity_class, r.rel_type AS rel_type,
           collect(DISTINCT ar.id) AS relation_observation_ids
    LIMIT $top_n
    """
    with neo4j_session() as session:
        rows = session.run(
            cypher, sourceNodeId=source_node_id, relType=sanitized_type,
            targetName=target_name, top_n=top_n,
        ).data()
    return rows


def _load_schema(domain: str) -> dict:
    schema_file = DOMAIN_SCHEMAS_DIR / f"{domain}_schema.yaml"
    if not schema_file.exists():
        schema_file = DOMAIN_SCHEMAS_DIR / "general_schema.yaml"
    return yaml.safe_load(schema_file.read_text(encoding="utf-8"))


def _ensure_user_chat_schema(session, embedding_dim: int = 768) -> None:
    session.run(
        "CREATE CONSTRAINT user_chat_id IF NOT EXISTS FOR (n:UserChat) REQUIRE n.id IS UNIQUE"
    )
    session.run(
        f"CREATE VECTOR INDEX user_chat_embedding IF NOT EXISTS "
        f"FOR (c:UserChat) ON (c.embedding) "
        f"OPTIONS {{indexConfig: {{`vector.dimensions`: {embedding_dim}, "
        f"`vector.similarity_function`: 'cosine'}}}}"
    )


def _find_existing_entity(
    session, name: str, entity_class: str, domain: str, occurs_on: str | None = None
) -> dict | None:
    """The projected entity already holding this identity, if any. `occurs_on` is the
    fact's date token for an `identity: occasion` class (`_occasion_token`), part of its key.
    (It never matches a document-scoped entity -- its key carries a `#d-...` token; a user fact
    creates an unscoped one.)"""
    from artmind.observations import aggregate_key, entity_id

    eid = entity_id(aggregate_key(name, entity_class, domain, occurs_on=occurs_on))
    rec = session.run(
        "MATCH (e:Entity {_id: $id}) RETURN e._id AS id, e.name AS name, e.key AS key LIMIT 1", id=eid
    ).single()
    return {"id": rec["id"], "name": rec["name"], "key": rec.get("key")} if rec else None


def _resolve_target_identity(
    session, node_ref: str | None, name: str, entity_class: str, domain: str,
    occurs_on: str | None = None,
) -> dict | None:
    """The identity a resolution should be recorded AGAINST — not a write.

    This is the fix for the defect `CLAUDE.md` describes. `update confirm` used
    to patch entity properties matched by the **LLM's extracted name**, so a
    user who picked "Alice Smith" for an extracted "Alice" silently updated
    nothing while the returned counts still reported success.

    Under the observation model the fix is structural rather than careful: the
    write is no longer "find the Entity and patch it". We look up the node the
    user actually chose, take *its* name/class/domain, and record the
    observation under that canonical name. The aggregate key then lands the
    observation on that same entity by construction — there is no separate
    matching step left to get wrong.

    `node_ref` is whichever identifier the caller has in hand: the elementId
    `find_candidates` returns, or the app-managed `id` property
    `entity_context`/`pattern2` return.
    """
    if node_ref:
        rec = session.run(
            """
            MATCH (e:Entity) WHERE elementId(e) = $ref OR e._id = $ref
            RETURN e._id AS id, e.name AS name, e.entity_class AS entity_class,
                   e._domain AS domain, e.key AS key
            LIMIT 1
            """,
            ref=node_ref,
        ).single()
        if rec:
            return {
                "id": rec["id"],
                "name": rec["name"],
                "key": rec.get("key"),
                "entity_class": rec["entity_class"] or entity_class,
                "_domain": rec["domain"] or domain,
            }
        return None

    existing = _find_existing_entity(session, name, entity_class, domain, occurs_on)
    if existing:
        return {**existing, "entity_class": entity_class, "_domain": domain}
    return None


def user_chat_id(session_id: str, draft_id: int | str) -> str:
    """`update:<session_id>:<draft_id>` -- the UserChat's id and its staging
    folder's document id.

    Deterministic per confirmed draft, so a retried `confirm` of the same
    draft rewrites the same folder and MERGEs onto the same nodes rather than
    duplicating the fact. Unique across machines: `session_id` is a uuid4
    minted once by `update draft`, and `draft_id` is that draft's row id in
    the registry of the one machine the session lives on."""
    return f"update:{session_id}:{draft_id}"


def update_folder(domain: str, session_id: str, draft_id: int | str) -> Path:
    """`kg/<domain>/update__<session_id>__<draft_id>/` -- one staging folder
    per confirmed draft (a session may confirm several)."""
    import paths

    return Path(paths.KG_DIR) / domain / f"{UPDATE_FOLDER_PREFIX}{session_id}__{draft_id}"


def _update_effect(summary: dict, observations: list[dict], session_id: str, draft_part, domain: str) -> dict:
    """The `effect` block of a confirmed update, from the observations it will write."""
    from artmind.cli_conventions import Change, Effect
    from artmind.effects import topics_touching

    facts = [o for o in observations if not o.get("_retracts")]
    keys = sorted({o["key"] for o in observations if o.get("key")})
    retracted = [o["_retracts"] for o in observations if o.get("_retracts")]
    changes = [Change("fact_write", len(facts), [{"key": o["key"]} for o in facts])]
    if retracted:
        changes.append(Change("fact_retract", len(retracted), retracted))
    if summary["nodes_created"]:
        changes.append(Change("entity_create", summary["nodes_created"], []))
    if summary["nodes_updated"]:
        changes.append(Change("entity_change", summary["nodes_updated"], []))
    return Effect(
        summary=(
            f"Record {len(facts)} fact(s) and {len(retracted)} retraction(s) from update session "
            f"{session_id[:8]}: {summary['nodes_created']} entit(ies) created, {summary['nodes_updated']} updated, "
            f"{summary['relationships_written']} relationship(s)."
        ),
        changes=changes,
        stale_topics=topics_touching(entity_keys=keys, doc_ids=[summary["user_chat_id"]]),
        reversible=True,
        undo=f"artmind update retract --session {session_id} --draft {draft_part}",
        travels=True,
        records=[vault_ref(RELATIVE.kg_dir / domain / f"{UPDATE_FOLDER_PREFIX}{session_id}__{draft_part}")],
    ).to_json()


def _clocks() -> tuple[str, str]:
    """(record time, document date): record time is UTC, the document date is local."""
    return datetime.now(timezone.utc).isoformat(), date.today().isoformat()


def write_user_chat(
    session_id: str,
    raw_text: str,
    domain: str,
    user_id: str,
    resolutions: list[dict],
    extracted_entities: list[dict],
    extracted_relationships: list[dict],
    *,
    draft_id: int | str | None = None,
    dry_run: bool = False,
) -> dict:
    """Record a UserChat and the Observations it asserts, then rebuild.

    **The graph must be rebuildable from the vault (spec 2026-09-26 §7, D6).**
    The chat is written as a staging folder,
    `kg/<domain>/update__<session_id>__<draft_id>/` (`document.json` holding
    the UserChat, `observations.json`, `relationships.json`), atomically, and
    then committed from that folder through `ingest._commit_document_tx` --
    exactly what `vault sync` does with the same folder on another machine.
    One code path, so the replay produces the graph this write did. The
    fingerprint the commit records lets a shared graph's `vault sync` skip it.

    A conversational correction is a **source**, exactly like a document, and
    it earns its authority the same way every other source does: its
    observations carry today's date as their document-level `valid_from`, so
    the projection's winner rule prefers them over an older schedule without
    any special-casing. Nothing here writes to an `:Entity` directly — the
    projection owns every entity property, and a direct write would be silently
    reverted by the next rebuild.

    Entity-level supersession (`apply_node_supersession`, `Entity.superseded_by`,
    `status='superseded'`) is gone — those were projection-owned properties, so
    a chat that set them would have been wiped by the next rebuild. Its
    replacement is observation-level: a resolution's `retracts` field names
    the observation id(s) (or `ASSERTS_RELATION` edge id(s), for a
    relationship fact) it declares no longer true. Declarative, survives
    rebuilds, never mutates the retracted observation — see
    `projection.apply_retractions`.

    `dry_run` resolves every link and builds every observation (reads only),
    then returns the same summary and `effect` without the embedding call, the
    schema setup, the staging folder or the commit.
    """
    from artmind.observations import (
        LLM_BAG_OWN_KEYS, aggregate_key, build_observation, declared_property_keys, filter_declared,
        key_string, normalize_identifier,
        normalize_property_keys, property_key_rules, strip_occasion_date,
    )
    from artmind.schema_validate import class_identifier, class_identity

    env = load_env()
    embed_model = env.get("ARTMIND_KG_EMBEDDINGS_MODEL", "nomic-embed-text:latest")
    embedding_dim = int(env.get("ARTMIND_KG_EMBEDDING_DIMENSIONS", "768"))
    # Clocks (spec 2026-11-15 §6.1): record time (`created_at`) is UTC, the
    # document date (`today`) is local.
    now, today = _clocks()
    draft_part = draft_id if draft_id is not None else uuid.uuid4().hex[:12]
    chat_id = user_chat_id(session_id, draft_part)
    embedding = None if dry_run else embed_document(embed_model, raw_text)
    input_hint = _classify_input(raw_text)
    # A domain with no schema file of its own falls back to general_schema.yaml, as the draft
    # step (`_load_schema`) does, so it does not lose every property to the declared-key filter;
    # `load_schema` first, for a dotted child's inherited `property_aliases`.
    from artmind.ingest import _fact_valid_time
    from artmind.temporal import _entity_temporal_mapping, load_schema

    schema = load_schema(domain) or _load_schema(domain) or {}
    entity_dates = _entity_temporal_mapping(schema)
    declared = declared_property_keys(schema)
    key_rules = property_key_rules(schema)
    rules = (entity_dates, declared, key_rules)
    dropped_property_values = 0

    observations: list[dict] = []
    resolved: dict[str, dict] = {}
    nodes_created = 0
    nodes_updated = 0
    nodes_retracted = 0

    with (read_session() if dry_run else neo4j_session()) as session:
        if not dry_run:
            _ensure_user_chat_schema(session, embedding_dim)

        for res in resolutions:
            temp_id = res["entity_temp_id"]
            action = res["action"]
            entity_data = next(
                (e for e in extracted_entities if e["temp_id"] == temp_id), None
            )
            if not entity_data:
                continue

            entity_class = entity_data["entity_class"]
            canonical_name = entity_data["name"]
            target_domain = domain
            identity = None

            # An occasion keys on its fact's date token, and is named without it, as ingest
            # keys and names it (spec 2026-11-15 §5.2).
            occurs_on = _occasion_token(entity_data.get("properties"), entity_class, schema, today, rules)
            if class_identity(schema, entity_class) == "occasion":
                canonical_name = strip_occasion_date(canonical_name)
            if action == "link":
                target = _resolve_target_identity(
                    session, res.get("node_id"), canonical_name, entity_class, domain, occurs_on
                )
                if not target:
                    # Counting a link that matched nothing would report a write
                    # that never happened.
                    logger.warning(
                        "link resolution for {!r} ({}) matched no node "
                        "(node_id={!r}, domain={!r}); skipped",
                        entity_data["name"], entity_class, res.get("node_id"), domain,
                    )
                    continue
                # The chosen node's identity, NOT the extracted surface form.
                canonical_name = target["name"]
                entity_class = target["entity_class"]
                target_domain = target["_domain"]
                # ...and its STORED key, not one recomputed from its display
                # name: `normalize_name` strips a digit-bearing parenthetical,
                # so re-deriving "Pooja Jain (002PZE744)" (a table2graph
                # identity) would land on "pooja jain" -- a different entity.
                identity = _stored_identity(target.get("key"))
                nodes_updated += 1
            elif action == "create":
                if _find_existing_entity(session, canonical_name, entity_class, domain, occurs_on):
                    nodes_updated += 1
                else:
                    nodes_created += 1
            else:
                continue

            # Spec 2026-11-15 §2.2: only the class's declared keys, as extraction keeps.
            domain_props, gone = filter_declared(
                normalize_property_keys(dict(entity_data.get("properties") or {}), *key_rules),
                entity_class, declared, own=LLM_BAG_OWN_KEYS,  # a raw LLM bag: only declared keys
            )
            dropped_property_values += len(gone)
            # A fact stating its own date is dated by it (spec 2026-11-15 §3.1), else by today.
            fact = _fact_valid_time(entity_dates, entity_class, domain_props)
            # A declared identifier keys the entity, as ingest keys it (spec 2026-12-10 §7.2).
            id_prop = class_identifier(schema, entity_class)
            key_identity = normalize_identifier(domain_props.get(id_prop)) if id_prop else None
            if key_identity:
                identity = key_identity
            observation = build_observation(
                {
                    "name": entity_data["name"],
                    "entity_class": entity_class,
                    "_domain": target_domain,
                    "type": entity_data.get("type"),
                    "description": entity_data.get("description"),
                    "context": entity_data.get("context"),
                    "aliases": entity_data.get("aliases"),
                },
                canonical_name=canonical_name,
                domain_props=domain_props,
                doc_id=chat_id,
                doc_version=1,
                chunk_id=chat_id,
                kind=_class_kind(schema, entity_class),
                doc_valid_from=today,
                valid_from=fact.valid_from,
                valid_to=fact.valid_to,
                valid_time_source="property" if fact.valid_from else "user_chat",
                valid_precision=fact.precision or "day",
                valid_time_of_day=fact.time_of_day,
                identity=identity,
                identity_kind=class_identity(schema, entity_class),
            )
            if key_identity:
                observation["_key_identity"] = key_identity
            observation["source_kind"] = "user_chat"
            observation["created_by"] = user_id
            observations.append(observation)
            resolved[temp_id] = {
                # One rule: the id of the key `build_observation` just built.
                "id": _entity_id_for(tuple(observation["key"].rsplit("|", 2))), "name": canonical_name,
                "observation_id": observation["id"],
            }

            # `retracts`: this resolution declares one or more existing
            # observations (or ASSERTS_RELATION edges — a relationship fact)
            # no longer true. Each becomes its OWN thin observation under this
            # SAME aggregate key (never a separate synthetic entity), carrying
            # no domain properties of its own — `_retracts` is its only job.
            # See `_retraction_target_ids` / `projection.apply_retractions`.
            target_ids = _retraction_target_ids(res.get("retracts"))
            for i, target_id in enumerate(target_ids):
                retraction = build_observation(
                    {"name": canonical_name, "entity_class": entity_class, "_domain": target_domain},
                    canonical_name=canonical_name,
                    domain_props=None,
                    doc_id=chat_id,
                    doc_version=1,
                    chunk_id=f"{chat_id}_retract_{i}",
                    kind=_class_kind(schema, entity_class),
                    doc_valid_from=today,
                    valid_time_source="user_chat",
                    valid_precision="day",
                    retracts=target_id,
                    identity=identity,
                )
                # Under the fact's own key: an occasion's date comes from the fact, not the chat.
                retraction["key"] = observation["key"]
                retraction["source_kind"] = "user_chat"
                retraction["created_by"] = user_id
                observations.append(retraction)
                nodes_retracted += 1

        # The vault first, then the graph FROM the vault: the folder is
        # written atomically (spec R2), read back exactly as `vault sync`
        # reads it, and committed in one transaction -- observations,
        # retractions, relationship observations and the rebuild they dirty,
        # same as a document commit (`ingest._commit_document_tx`).
        folder = update_folder(domain, session_id, draft_part)
        relationships = _chat_relationships(extracted_relationships, resolved, chat_id)
        summary = {
            "user_chat_id": chat_id,
            "nodes_created": nodes_created,
            "nodes_updated": nodes_updated,
            "nodes_retracted": nodes_retracted,
            "observations_written": len(observations),
            "relationships_written": len(relationships),
            "staging_dir": str(folder),
        }
        if dropped_property_values:
            summary["dropped_property_values"] = dropped_property_values
            logger.info("update: dropped {} undeclared property value(s)", dropped_property_values)
        effect = _update_effect(summary, observations, session_id, draft_part, domain)
        if dry_run:
            return {**summary, "effect": effect, "dry_run": True}
        document = {
            "id": chat_id,
            "source_kind": USER_CHAT_SOURCE_KIND,
            "name": f"update {session_id[:8]} #{draft_part}",
            "_domain": domain,
            "session_id": session_id,
            "raw_text": raw_text,
            "input_hint": input_hint,
            "created_at": now,
            "created_by": user_id,
            "_status": "latest",
            "_valid_from": today,
        }
        write_staging(folder, {
            "document.json": document,
            "chunks.json": [],
            "observations.json": observations,
            "relationships.json": relationships,
        })
        staged = _load_staged(folder, domain)
        if not staged or not staged.get("document"):
            raise RuntimeError(f"could not read the update's staging folder back from {folder}")
        committed = session.execute_write(_commit_document_tx, staged, False)

        # The vector is derived (text + local model), so it is never staged --
        # like a chunk's. This machine has it already; `vault sync` embeds
        # the chat on the others (`embed_user_chats`).
        if embedding:
            session.run(
                "MATCH (c:UserChat {id: $id}) SET c.embedding = $embedding, c._embed_key = $embed_key",
                id=chat_id, embedding=embedding, embed_key=embed_key(embed_model),
            )
        embed_missing_entity_embeddings(session, domain, embed_model)

    return {**summary, "relationships_written": committed["relationships"], "effect": effect}


def embed_user_chats(*, domain: str | None = None, chat_ids: list[str] | None = None) -> int:
    """Embed every `:UserChat` with no vector yet -- in `domain`, or among
    `chat_ids` -- and return how many were embedded. `vault sync` runs this
    for the update folders it replayed: a chat's vector is never staged."""
    env = load_env()
    embed_model = env.get("ARTMIND_KG_EMBEDDINGS_MODEL", "nomic-embed-text:latest")
    embedded = 0
    with neo4j_session() as session:
        rows = session.run(
            """
            MATCH (c:UserChat)
            WHERE (c.embedding IS NULL OR c._embed_key IS NULL OR c._embed_key <> $embed_key)
              AND ($domain IS NULL OR c._domain = $domain)
              AND ($ids IS NULL OR c.id IN $ids)
            RETURN c.id AS id, c.raw_text AS raw_text
            """,
            domain=domain, ids=chat_ids, embed_key=embed_key(embed_model),
        ).data()
        for row in rows:
            vector = embed_document(embed_model, row.get("raw_text") or "")
            if vector:
                session.run(
                    "MATCH (c:UserChat {id: $id}) SET c.embedding = $embedding, c._embed_key = $embed_key",
                    id=row["id"], embedding=vector, embed_key=embed_key(embed_model),
                )
                embedded += 1
    return embedded


def _stored_identity(key: str | None) -> str | None:
    """The name part of an Entity's stored `name|class|domain` key, or None
    when it is absent or malformed (fall back to recomputing from the name)."""
    if not key or key.count("|") < 2:
        return None
    return key.rsplit("|", 2)[0] or None


def _occasion_token(raw_props, entity_class: str, schema: dict, today: str, rules) -> str | None:
    """The date token an `identity: occasion` fact keys on -- `build_observation`'s rule over the
    values `confirm` passes it (the fact's own date, else today); None for other classes."""
    from artmind.ingest import _fact_valid_time
    from artmind.observations import LLM_BAG_OWN_KEYS, filter_declared, normalize_property_keys, occasion_token
    from artmind.schema_validate import class_identity

    if class_identity(schema, entity_class) != "occasion":
        return None
    entity_dates, declared, key_rules = rules
    props, _ = filter_declared(normalize_property_keys(dict(raw_props or {}), *key_rules),
                               entity_class, declared, own=LLM_BAG_OWN_KEYS)
    fact = _fact_valid_time(entity_dates, entity_class, props)
    return occasion_token(fact.valid_from or today, fact.precision or "day")


def _entity_id_for(key) -> str:
    from artmind.observations import entity_id

    return entity_id(key)


def _class_kind(schema: dict, entity_class: str) -> str:
    from artmind.observations import class_kind

    return class_kind(schema, entity_class)


def _retraction_target_ids(retracts) -> list[str]:
    """Normalize a resolution's `retracts` field to a flat list of target ids.

    Accepts a bare id string, a list of id strings, or a list of dicts (the
    shape `find_supersession_candidates` returns, `{"id": ..., ...}` or
    `{"relation_observation_id": ...}`) — whatever the caller most naturally
    has in hand. Anything that doesn't resolve to a string is dropped rather
    than raised: a malformed retraction is a missed retraction, not a reason
    to fail the whole chat write.
    """
    if not retracts:
        return []
    items = [retracts] if isinstance(retracts, str) else list(retracts)
    out: list[str] = []
    for item in items:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            target = item.get("id") or item.get("observation_id") or item.get("relation_observation_id")
            if target:
                out.append(str(target))
    return out


def _chat_relationships(extracted_relationships, resolved, chat_id) -> list[dict]:
    """The relationships a chat asserted, in the staging shape
    `ingest._write_relation_observations` commits: between the Observations
    this chat records (named by id, so nothing is re-resolved by name on
    replay), chunk- and doc-scoped to the chat. That writer turns each into
    an immutable `ASSERTS_RELATION` edge with id
    `relation_observation_id(chat_id, source, rel_type, target)` -- never a
    direct Entity-Entity write.

    A relationship naming an unresolved endpoint, a self-loop, or a reserved
    rel_type is dropped here, with the reserved case logged.
    """
    staged = []
    for rel in extracted_relationships:
        src = resolved.get(rel.get("source_temp_id", ""))
        tgt = resolved.get(rel.get("target_temp_id", ""))
        if not src or not tgt or src["id"] == tgt["id"]:
            continue
        rel_type = _sanitize_label(rel.get("rel_type", "RELATED_TO"))
        if rel_type in RESERVED_REL_TYPES:
            logger.warning(
                "Reserved rel_type skipped ({} -[{}]-> {}); "
                "only artmind-owned machinery may assert this rel_type",
                src["name"], rel_type, tgt["name"],
            )
            continue
        staged.append({
            "source_observation_id": src["observation_id"],
            "target_observation_id": tgt["observation_id"],
            "source_name": src["name"],
            "target_name": tgt["name"],
            "rel_type": rel_type,
            "chunk_id": chat_id,
            "doc_id": chat_id,
        })
    return staged


def _detect_supersession_candidates(
    entities: list[dict], relationships: list[dict], candidates_per_entity: list[dict]
) -> list[dict]:
    """Flag extracted relationships whose source already has a same-rel_type
    edge to a DIFFERENT target — e.g. a branch's headed_by changing from one
    manager to another. Only triggered when the source resolves to an exact
    existing-node match (a fuzzy/no match means there's no prior fact yet to
    replace). Purely a suggestion for the caller to confirm with the user;
    resolution into an actual `supersedes` action happens at confirm time.
    """
    name_by_temp = {e["temp_id"]: e["name"] for e in entities}
    candidates_by_temp = {c["temp_id"]: c["top_n"] for c in candidates_per_entity}

    detected = []
    for rel in relationships:
        source_hits = candidates_by_temp.get(rel["source_temp_id"], [])
        if not source_hits or not source_hits[0].get("is_exact"):
            continue
        target_name = name_by_temp.get(rel["target_temp_id"], "")
        if not target_name:
            continue
        replaces = find_supersession_candidates(
            source_hits[0]["node_id"], rel["rel_type"], target_name,
        )
        if replaces:
            detected.append({
                "source_temp_id": rel["source_temp_id"],
                "source_name": source_hits[0]["name"],
                "target_temp_id": rel["target_temp_id"],
                "new_target_name": target_name,
                "rel_type": rel["rel_type"],
                "replaces": replaces,
            })
    return detected


def draft_update(
    domain: str, text: str, session_id: str | None, user_id: str
) -> dict:
    if session_id:
        # confirm_update writes with the *session's* domain (joined from
        # update_sessions), not the one passed here, so a resumed turn given a
        # different --domain would extract and offer candidates from one domain
        # and write to another. Rejected up front rather than half-applied.
        # An unknown session id is caught here too: FKs are never enforced in
        # this DB, so the draft would insert cleanly and only fail at confirm
        # with a misleading "no pending draft".
        existing = _get_update_session(session_id)
        if not existing:
            raise ValueError(f"No such update session: {session_id!r}")
        if existing["domain"] != domain:
            raise ValueError(
                f"Session {session_id!r} belongs to domain {existing['domain']!r}, "
                f"not {domain!r} — confirm writes with the session's domain. "
                f"Start a new session for a different domain."
            )
    else:
        session_id = uuid.uuid4().hex
        _create_update_session(session_id, domain, user_id)

    schema = _load_schema(domain)

    facts = extract_facts(text, domain, schema)

    candidates_per_entity = [
        {
            "entity": e["name"],
            "temp_id": e["temp_id"],
            "top_n": find_candidates(e["name"], e["entity_class"], domain),
        }
        for e in facts["entities"]
    ]

    supersession_candidates = _detect_supersession_candidates(
        facts["entities"], facts["relationships"], candidates_per_entity
    )

    _create_update_draft(
        session_id=session_id,
        raw_text=text,
        input_hint=_classify_input(text),
        extraction_json=json.dumps(facts),
        candidates_json=json.dumps(candidates_per_entity),
    )

    return {
        "session_id": session_id,
        "extracted_entities": facts["entities"],
        "extracted_relationships": facts["relationships"],
        "candidates_per_entity": candidates_per_entity,
        "supersession_candidates": supersession_candidates,
        "drops": facts.get("drops", {}),
    }


def confirm_update(session_id: str, resolutions: list[dict], user_id: str, dry_run: bool = False) -> dict:
    draft = _get_latest_pending_draft(session_id)
    if not draft:
        raise ValueError(f"No pending draft for session {session_id!r}")

    facts = json.loads(draft["extraction_json"])

    result = write_user_chat(
        session_id=session_id,
        raw_text=draft["raw_text"],
        domain=draft["domain"],
        user_id=user_id,
        resolutions=resolutions,
        extracted_entities=facts["entities"],
        extracted_relationships=facts["relationships"],
        draft_id=draft["id"],
        dry_run=dry_run,
    )
    if dry_run:
        return result

    _update_draft_status(draft["id"], "confirmed")
    _update_session_status(session_id, "confirmed")

    return result


def _retract_effect(
    session_id: str, retracted: list[str], observations: int, keys: set, summary: dict, folders: list[Path]
) -> dict:
    """The `effect` block of retracting an update; real and dry runs both build it here."""
    from artmind.cli_conventions import Change, Effect
    from artmind.effects import topics_touching
    from artmind.observations import key_string

    changes = [Change("fact_retract", observations, sorted(retracted))]
    if summary.get("rebuilt"):
        changes.append(Change("entity_change", summary["rebuilt"], []))
    if summary.get("deleted"):
        changes.append(Change("entity_delete", summary["deleted"], []))
    return Effect(
        summary=(
            f"Withdraw {len(retracted)} confirmed update(s) of session {session_id[:8]}: "
            f"{observations} observation(s) move to history, {summary.get('rebuilt', 0)} entit(ies) rebuilt, "
            f"{summary.get('deleted', 0)} removed; {len(folders)} staging folder(s) deleted."
        ),
        changes=changes,
        stale_topics=topics_touching(entity_keys=[key_string(k) for k in keys], doc_ids=retracted),
        reversible=False,
        undo=None,
        travels=True,
        records=[str(f) for f in folders],
    ).to_json()


def retract_update(session_id: str, draft_id: int | None = None, dry_run: bool = False) -> dict:
    """Retract a confirmed update -- every confirmed draft of `session_id`,
    or only `draft_id`.

    Its UserChat and observations move to history (`ingest.retract_document`,
    the retraction `vault sync` applies when a staging folder disappears),
    the keys it touched are rebuilt with every same-as group touching them,
    and then its `update__<session_id>__<draft_id>` staging folder is
    deleted. The deletion is what travels: Obsidian Git commits it, and
    every other machine's `vault sync` retracts the same UserChat. The graph
    goes first, so a failed graph write leaves the folder for a retry.

    `dry_run` reads the same counts (observations, affected keys, the rebuild
    plan) and returns the same `effect`, writing nothing: no demotion, rebuild,
    sweep, folder deletion or status change.
    """
    import shutil

    import paths
    from artmind import ingest, projection, same_as
    from artmind.atomic_dir import is_scratch
    from artmind.table2graph import _rebuild_in_batches

    session = _get_update_session(session_id)
    if not session:
        raise ValueError(f"No such update session: {session_id!r}")
    domain = session["domain"]
    suffix = "*" if draft_id is None else str(draft_id)
    folders = sorted(
        p for p in (Path(paths.KG_DIR) / domain).glob(f"{UPDATE_FOLDER_PREFIX}{session_id}__{suffix}")
        if p.is_dir() and not is_scratch(p)
    )
    if not folders:
        which = f"draft {draft_id} of session" if draft_id is not None else "session"
        raise ValueError(f"No confirmed update to retract for {which} {session_id!r} (no {UPDATE_FOLDER_PREFIX}* folder)")

    retracted: list[str] = []
    keys: set = set()
    observations = 0
    if dry_run:
        groups = same_as.load_groups()
        with read_session() as rsession:
            for folder in folders:
                doc_id = json.loads((folder / "document.json").read_text(encoding="utf-8"))["id"]
                keys |= rsession.execute_read(lambda tx, d=doc_id: projection.keys_for_document(tx, d))
                rec = rsession.run(
                    "MATCH (o:Observation {doc_id: $doc_id}) RETURN count(o) AS n", doc_id=doc_id
                ).single()
                observations += int(rec["n"]) if rec else 0
                retracted.append(doc_id)
            keys = projection.affected_keys(incoming=sorted(keys), same_as_groups=groups)
            summary = (
                rsession.execute_read(lambda tx: projection.plan_rebuild(tx, sorted(keys), same_as_groups=groups))
                if keys
                else {"rebuilt": 0, "deleted": 0, "absent": 0, "keys": 0}
            )
        return {
            "session_id": session_id,
            "retracted": retracted,
            "folders_removed": [str(f) for f in folders],
            "projection": summary,
            "effect": _retract_effect(session_id, retracted, observations, keys, summary, folders),
            "dry_run": True,
        }
    # ── phase 1: the graph, every folder -- must all succeed before phase 2 ──
    for folder in folders:
        doc_id = json.loads((folder / "document.json").read_text(encoding="utf-8"))["id"]
        result = ingest.retract_document(doc_id, domain)
        keys |= {tuple(k) for k in result.get("affected_keys") or []}
        observations += int(result.get("observations_demoted") or 0)
        retracted.append(doc_id)
    groups = same_as.load_groups()
    keys = projection.affected_keys(incoming=sorted(keys), same_as_groups=groups)
    summary = (
        _rebuild_in_batches(sorted(keys), groups=groups)
        if keys
        else {"rebuilt": 0, "deleted": 0, "absent": 0, "keys": 0, "batches": 0}
    )
    for d in sorted({k[2] for k in keys}):
        ingest._sweep_embeddings(d, [k for k in keys if k[2] == d])

    # ── phase 2: the filesystem, only after every graph write succeeded ──
    for folder in folders:
        shutil.rmtree(folder)
        draft = folder.name.rsplit("__", 1)[-1]
        if draft.isdigit():
            _update_draft_status(int(draft), "retracted")
    if draft_id is None:
        _update_session_status(session_id, "retracted")
    logger.info("update: retracted {} ({} folder(s) removed)", ", ".join(retracted), len(folders))
    return {
        "session_id": session_id,
        "retracted": retracted,
        "folders_removed": [str(f) for f in folders],
        "projection": summary,
        "effect": _retract_effect(session_id, retracted, observations, keys, summary, folders),
    }


def export_chats(
    domain: str | None, format: str, output_dir: Path
) -> list[Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    if format == "sequential":
        # Hierarchical rollup, matching graph_query.domain_predicate and
        # find_candidates above: a parent-domain filter includes descendants.
        # Entities a chat touched are reached the same way a document's are —
        # there is no direct UserChat->Entity edge (:MENTIONS was never
        # written since the observation model landed; this used to silently
        # return zero mentions rather than erroring).
        cypher = """
        MATCH (c:UserChat)
        WHERE $domain IS NULL OR c._domain = $domain
           OR c._domain STARTS WITH ($domain + '.')
        OPTIONAL MATCH (c)<-[:EXTRACTED_FROM]-(:Observation)<-[:AGGREGATES]-(e:Entity)
        WITH c, collect(DISTINCT e.name) AS mentions
        ORDER BY c.created_at ASC
        RETURN c.session_id AS session_id, c.id AS id, c.raw_text AS raw_text,
               c._domain AS domain, c.created_by AS created_by,
               c.created_at AS created_at, c.input_hint AS input_hint,
               mentions
        """
        with neo4j_session() as session:
            rows = session.run(cypher, domain=domain).data()

        sessions: dict[str, list[dict]] = {}
        for row in rows:
            sessions.setdefault(row["session_id"], []).append(row)

        for sid, chats in sessions.items():
            lines = [f"# Session {sid}\n"]
            for chat in chats:
                lines.append(f"**{chat['created_at']}** — {chat['created_by']}")
                lines.append(f"*Domain:* {chat['domain']}  *Hint:* {chat['input_hint']}")
                lines.append(f"\n{chat['raw_text']}\n")
                if chat["mentions"]:
                    lines.append(f"*Mentions:* {', '.join(chat['mentions'])}\n")
                lines.append("---\n")
            out = output_dir / f"session_{sid[:8]}.md"
            out.write_text("\n".join(lines), encoding="utf-8")
            written.append(out)

    elif format == "by-entity":
        cypher = """
        MATCH (c:UserChat)<-[:EXTRACTED_FROM]-(:Observation)<-[:AGGREGATES]-(e:Entity)
        WHERE $domain IS NULL OR c._domain = $domain
           OR c._domain STARTS WITH ($domain + '.')
        WITH e.name AS entity_name, collect(DISTINCT {
            id: c.id, raw_text: c.raw_text, created_by: c.created_by,
            created_at: c.created_at, domain: c._domain
        }) AS chats
        ORDER BY entity_name
        RETURN entity_name, chats
        """
        with neo4j_session() as session:
            rows = session.run(cypher, domain=domain).data()

        for row in rows:
            entity_name = row["entity_name"]
            safe_name = "".join(c if c.isalnum() else "_" for c in entity_name)
            lines = [f"# {entity_name}\n"]
            for chat in row["chats"]:
                lines.append(f"**{chat['created_at']}** — {chat['created_by']}")
                lines.append(f"\n{chat['raw_text']}\n")
                lines.append("---\n")
            out = output_dir / f"entity_{safe_name}.md"
            out.write_text("\n".join(lines), encoding="utf-8")
            written.append(out)

    return written
