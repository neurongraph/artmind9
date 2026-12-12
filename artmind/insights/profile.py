"""Shape profile, effective kind and anchor inference (spec 2026-10-17 §4.2, §4.4)."""

from __future__ import annotations

import datetime
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field

import networkx as nx
from loguru import logger

from artmind.insights.config import InsightsConfig
from artmind.insights.model import InsightsError
from artmind.insights.projections import SKIP_PROPERTY_KEYS, Projector
from artmind.insights.stats import period_of

_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EFFECTIVE_KIND_MIN_ENTITIES = 20
ANCHOR_COVERAGE = 0.8
ANCHOR_MIN_DAYS = 5
MAX_RELATION_TARGETS = 2000


@dataclass(frozen=True)
class EntityRow:
    _id: str
    name: str
    cls: str
    type: str | None
    days: tuple[str, ...]  # sorted distinct ISO dates
    docs: int
    key: str = ""  # the stored `name|class|domain` key (an occasion's carries its date token)


@dataclass
class ClassProfile:
    name: str
    declared_kind: str | None
    effective_kind: str
    entities: int
    median_days: float
    single_day_share: float
    type_counts: dict[str, int]
    properties: dict[str, dict] = field(default_factory=dict)


@dataclass
class Profile:
    domain: str
    classes: dict[str, ClassProfile]
    relations: list[dict]
    docs_per_period: dict[str, int]
    default_time_share: float
    latest_doc: str | None
    dated_days: int
    open_conflicts: list[dict]
    documents: int = 0
    entity_edges: list = field(default_factory=list)  # sorted (a, b) _id pairs, a < b; never serialised
    components: dict = field(default_factory=dict)    # {"count", "largest", "isolated"}

    def to_dict(self) -> dict:
        return {
            "domain": self.domain,
            "classes": {name: asdict(cp) for name, cp in sorted(self.classes.items())},
            "relations": [{k: v for k, v in r.items() if k != "targets"} for r in self.relations],
            "docs_per_period": self.docs_per_period,
            "default_time_share": self.default_time_share,
            "latest_doc": self.latest_doc,
            "dated_days": self.dated_days,
            "open_conflicts": self.open_conflicts,
            "documents": self.documents,
            "components": self.components,
        }


def day_of(value) -> str | None:
    text = str(value)[:10] if value is not None else ""
    if not _ISO_DAY.match(text):
        return None
    try:
        datetime.date.fromisoformat(text)
    except ValueError:
        return None
    return text


def iso_days(values) -> tuple[str, ...]:
    return tuple(sorted({d for d in (day_of(v) for v in values or []) if d}))


def effective_kind(declared: str | None, median_days: float, single_share: float, entities: int) -> str:
    """The declared kind unless the graph contradicts it (spec §4.2)."""
    declared = declared or "recurrent"
    if entities < EFFECTIVE_KIND_MIN_ENTITIES:
        return declared
    if declared == "recurrent" and median_days <= 1 and single_share >= 0.8:
        return "occurrent"
    if declared == "occurrent" and median_days >= 3:
        return "recurrent"
    return declared


def summarise_class(name: str, declared: str | None, rows: list[EntityRow], properties: dict | None) -> ClassProfile:
    dated_rows = [r for r in rows if r.days]
    counts = [len(r.days) for r in dated_rows]
    median = float(statistics.median(counts)) if counts else 0.0
    single = sum(1 for c in counts if c <= 1) / len(counts) if counts else 0.0
    types = Counter(r.type.strip().lower() for r in rows if r.type and r.type.strip())
    props = {k: dict(v) for k, v in (properties or {}).items()}
    for stats in props.values():
        stats["filled_rate"] = round(stats.get("filled", 0) / len(rows), 4) if rows else 0.0
    return ClassProfile(
        name=name, declared_kind=declared, effective_kind=effective_kind(declared, median, single, len(dated_rows)),
        entities=len(rows), median_days=median, single_day_share=round(single, 4),
        type_counts=dict(types.most_common(15)), properties=props,
    )


def declared_triples(schema: dict) -> set[tuple[str, str, str]]:
    """{(REL_TYPE, SRC, DST)} from every class's `relates_to` (string or map entries)."""
    from artmind.schema_validate import relationship_entries

    out: set[tuple[str, str, str]] = set()
    for src, decl in (schema.get("entity_types") or {}).items():
        for dst, verbs in ((decl or {}).get("relates_to") or {}).items():
            for entry in relationship_entries(verbs):
                out.add((entry.name, src, dst))
    return out


def build_profile(projector, schema: dict, config: InsightsConfig) -> tuple[Profile, list[EntityRow]]:
    from artmind.schema_validate import classes_without_identity_tools

    parts = classes_without_identity_tools(schema)  # a part is never an entity of the insights (spec §9.4)
    entities = sorted(
        (
            EntityRow(
                _id=r["_id"], name=r.get("name") or r["_id"], cls=r.get("cls") or "UNKNOWN",
                type=r.get("type") if isinstance(r.get("type"), str) else None,
                days=iso_days(r.get("days")), docs=int(r.get("docs") or 0),
                key=r.get("key") if isinstance(r.get("key"), str) else "",
            )
            for r in projector.rows("entity_evidence")
            if (r.get("cls") or "UNKNOWN") not in parts
        ),
        key=lambda e: e._id,
    )
    props: dict[str, dict] = defaultdict(dict)
    for r in projector.rows("property_stats", skip_keys=list(SKIP_PROPERTY_KEYS)):
        props[r.get("cls") or "UNKNOWN"][r["property"]] = {
            "filled": int(r.get("filled") or 0),
            "distinct": int(r.get("distinct_values") or 0),
            "sample": sorted(str(s) for s in r.get("sample") or [] if s is not None),
        }
    by_cls: dict[str, list[EntityRow]] = defaultdict(list)
    for e in entities:
        by_cls[e.cls].append(e)
    decl = schema.get("entity_types") or {}
    classes = {
        cls: summarise_class(cls, (decl.get(cls) or {}).get("kind"), rows, props.get(cls))
        for cls, rows in sorted(by_cls.items())
    }

    docs = projector.rows("documents")
    dated = [
        d for d in (day_of(row.get("valid_from")) for row in docs if row.get("time_source") != "default_ingestion") if d
    ]
    defaulted = sum(1 for row in docs if not day_of(row.get("valid_from")) or row.get("time_source") == "default_ingestion")
    per_period = Counter(period_of(d, config.period) for d in dated)

    declared = declared_triples(schema)
    relations = sorted(
        (
            {"rel": r["rel"], "src": r["src"], "dst": r["dst"], "n": int(r["n"]),
             "declared": (r["rel"], r["src"], r["dst"]) in declared, "targets": list(r.get("targets") or [])}
            for r in projector.rows("relation_triples", max_targets=MAX_RELATION_TARGETS)
            if r.get("rel") is not None
        ),
        key=lambda r: (-r["n"], str(r["rel"]), str(r["src"]), str(r["dst"])),
    )
    conflicts = sorted(
        ({"cls": r.get("cls"), "property": r.get("property"), "n": int(r["n"])} for r in projector.rows("open_conflicts")),
        key=lambda r: (-r["n"], str(r["cls"]), str(r["property"])),
    )
    edges = sorted({
        (min(r["a"], r["b"]), max(r["a"], r["b"]))
        for r in projector.rows("entity_edges")
        if r.get("a") and r.get("b") and r["a"] != r["b"]
    })
    g = nx.Graph()
    g.add_nodes_from(e._id for e in entities)
    g.add_edges_from(edges)
    sizes = sorted((len(c) for c in nx.connected_components(g)), reverse=True)
    components = {"count": len(sizes), "largest": sizes[0] if sizes else 0, "isolated": sizes.count(1)}
    profile = Profile(
        domain=config.domain, classes=classes, relations=relations,
        docs_per_period=dict(sorted(per_period.items())),
        default_time_share=round(defaulted / len(docs), 4) if docs else 1.0,
        latest_doc=max(dated) if dated else None, dated_days=len(set(dated)), open_conflicts=conflicts, documents=len(docs),
        entity_edges=edges, components=components,
    )
    return profile, entities


def domain_narrator(domain: str) -> dict | None:
    """The domain's narrator (vocabulary first); None when none or its file is unreadable."""
    from artmind import domain_config

    try:
        return domain_config.narrator(domain)
    except domain_config.DomainConfigError as exc:
        logger.warning("insights: narrator unreadable, anchoring without it: {}", exc)
        return None


def projector_for(domain: str, schema: dict, session_factory=None):
    """The one way insights builds its Projector: the domain family, part classes skipped."""
    from artmind.graph_query import expand_domain_family
    from artmind.schema_validate import classes_without_identity_tools

    return Projector(expand_domain_family(domain), session_factory=session_factory,
                     skip_classes=classes_without_identity_tools(schema))


def narrator_anchor(entities: list[EntityRow], narrator: dict | None) -> list[dict]:
    """The entity of the narrator's class named like the narrator or one of its aliases, one per
    domain of the family (a narrator held in two child domains anchors both). A domain with two
    matches is ambiguous and falls through; nothing matching is logged."""
    from artmind.insights.detectors.same_as import norm

    if not narrator:
        return []
    forms = {norm(n) for n in [narrator.get("name"), *(narrator.get("aliases") or [])] if n}
    by_domain: dict[str, list[EntityRow]] = defaultdict(list)
    for e in entities:
        if e.cls == narrator.get("entity_class") and norm(e.name) in forms:
            by_domain[e.key.rsplit("|", 1)[-1] if "|" in e.key else ""].append(e)
    if not by_domain:
        logger.warning("insights: narrator {!r} matches no {} entity", narrator.get("name"), narrator.get("entity_class"))
        return []
    if any(len(v) > 1 for v in by_domain.values()):
        logger.warning("insights: narrator {!r} matches several entities in one domain", narrator.get("name"))
        return []
    return [{"_id": v[0]._id, "name": v[0].name, "rule": "narrator"} for _, v in sorted(by_domain.items())]


def infer_anchors(entities: list[EntityRow], config: InsightsConfig, dated_days: int,
                  narrator: dict | None = None) -> list[dict]:
    """Config first, then the domain's narrator, then (legacy) a single PERSON of type `self`, then
    >= 80% day coverage (spec §4.4, 2026-12-10 §9.4)."""
    if config.anchors:
        out = []
        for ref in config.anchors:
            if ref.startswith("@"):
                match = [e for e in entities if e._id == ref[1:]]
            else:
                match = [e for e in entities if str(e.name).casefold() == ref.casefold()]
            if len(match) != 1:
                raise InsightsError(f"anchor {ref!r} matched {len(match)} entities in {config.domain}; use @<_id>")
            out.append({"_id": match[0]._id, "name": match[0].name, "rule": "config"})
        return out
    by_narrator = narrator_anchor(entities, narrator)
    if by_narrator:
        return by_narrator
    # legacy: removed in P8
    selves = [e for e in entities if e.cls == "PERSON" and (e.type or "").strip().lower() == "self"]
    if len(selves) == 1:
        return [{"_id": selves[0]._id, "name": selves[0].name, "rule": "type=self"}]
    if dated_days < ANCHOR_MIN_DAYS:
        return []
    return [
        {"_id": e._id, "name": e.name, "rule": "coverage"}
        for e in entities if len(e.days) / dated_days >= ANCHOR_COVERAGE
    ]
