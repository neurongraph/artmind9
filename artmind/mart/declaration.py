"""A domain's mart declaration: `<DOMAIN_MART_DIR>/<domain>.yaml` (spec §5)."""
from __future__ import annotations

from dataclasses import dataclass, field

import yaml

import paths


class MartDeclarationError(ValueError):
    pass


@dataclass
class PersonDim:
    entity_class: str = "PERSON"  # legacy: removed in P8 (default for a schema that declares no roles)
    seed_property: str | None = None
    words: str | None = None
    collectives: dict[str, list[str]] = field(default_factory=dict)  # "children" -> [person names]
    #: Fact class -> properties whose values name members of this dimension (spec 2026-11-19 §3).
    from_properties: dict[str, list[str]] = field(default_factory=dict)
    #: Link members extracted from the fact's own chunks when edges and properties gave none.
    same_chunk: bool = False


@dataclass
class PlaceDim:
    entity_class: str = "LOCATION"  # legacy: removed in P8 (default for a schema that declares no roles)
    seed_property: str | None = None
    seed_edges: list[str] = field(default_factory=list)
    from_properties: dict[str, list[str]] = field(default_factory=dict)
    same_chunk: bool = False


@dataclass
class TypeDim:
    classes: list[str] = field(default_factory=list)
    property: str = "type"
    families: dict[str, list[str]] = field(default_factory=dict)
    families_by_name: dict[str, list[str]] = field(default_factory=dict)

    def family_by_name(self, name) -> str | None:
        """A family named by a keyword in the fact's name (e.g. a rite typed `celebration`)."""
        low = str(name or "").lower()
        for family, words in self.families_by_name.items():
            if any(str(w).lower() in low for w in words):
                return family
        return None

    def family_of(self, value) -> str | None:
        v = str(value or "").strip().lower()
        for family, members in self.families.items():
            if v in {m.lower() for m in members}:
                return family
        return None


@dataclass
class Whole:
    kind: str
    source: str = "happening"
    families: list[str] = field(default_factory=list)
    place: str | None = None                 # "away" | None
    consecutive_days: int = 1
    share: list[str] = field(default_factory=list)
    alone_never_joins: list[str] = field(default_factory=list)
    anchor: str | None = None                # "person" | None
    match: list[str] = field(default_factory=list)
    window_gap_days: int | None = None


@dataclass
class MartDeclaration:
    domain: str
    version: int
    home_city: str | None
    happening_classes: list[str]
    mention_classes: list[str]
    calendar: bool
    person: PersonDim
    place: PlaceDim
    type: TypeDim
    wholes: dict[str, Whole]
    raw: dict
    away_place_types: list[str] = field(default_factory=list)
    #: {class: {type_key: family}} read from the schema (spec 2026-12-10 §7.5); the declaration's own
    #: `dimensions.type.families` stays an override.
    schema_families: dict[str, dict[str, str]] = field(default_factory=dict)
    #: Set by `resolve_from_schema`: why a dimension class could not be chosen, and softer notes.
    dimension_errors: list[str] = field(default_factory=list)
    dimension_warnings: list[str] = field(default_factory=list)


def declaration_path(domain: str):
    return paths.DOMAIN_MART_DIR / f"{domain}.yaml"


def _from_properties(dim: dict) -> dict[str, list[str]]:
    raw = dim.get("from_properties") or {}
    if not isinstance(raw, dict):
        raise MartDeclarationError("from_properties must map a fact class to a list of property names")
    return {str(c): [str(p) for p in (v if isinstance(v, list) else [v]) if p] for c, v in raw.items()}


def resolve_from_schema(decl: MartDeclaration, schema: dict, person_given: bool = True,
                        place_given: bool = True) -> MartDeclaration:
    """Fill what the schema declares (P6 spec §9.1): a dimension whose `class:` the declaration omits takes the
    schema's `who` / `where` role class (one: it; several: an error naming them; none: the legacy default with
    a warning), and the type families the schema's `types:` maps declare. A schema declaring no roles changes
    nothing. Pure; mutates and returns `decl`."""
    from artmind.schema_validate import class_types, declares_roles, role_classes, type_key, type_family

    types = (schema or {}).get("entity_types") if isinstance(schema, dict) else None
    types = types if isinstance(types, dict) else {}
    decl.schema_families = {}
    for cls, cdecl in types.items():
        fams = {type_key(t): f for t in class_types(cdecl) if (f := type_family(cdecl, t))}
        if fams:
            decl.schema_families[cls] = fams
    decl.dimension_errors, decl.dimension_warnings = [], []
    if not declares_roles(schema):
        return decl  # legacy: removed in P8
    for label, dim, given, role in (("person", decl.person, person_given, "who"),
                                    ("place", decl.place, place_given, "where")):
        if given:
            continue
        found = role_classes(schema, role)
        if len(found) == 1:
            dim.entity_class = found[0]
        elif len(found) > 1:
            decl.dimension_errors.append(
                f"dimensions.{label}.class: the schema has several `{role}` role classes ({', '.join(found)}); "
                f"name one with `class:`")
        else:
            decl.dimension_warnings.append(
                f"dimensions.{label}.class: the schema declares no `{role}` role class; using {dim.entity_class}")  # legacy: removed in P8
    return decl


def load_declaration(domain: str) -> MartDeclaration | None:
    path = declaration_path(domain)
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise MartDeclarationError(f"{path.name}: not valid YAML ({e})") from e
    if not isinstance(data, dict) or data.get("format") != 1:
        raise MartDeclarationError(f"{path.name}: needs `format: 1`")
    dims = data.get("dimensions") or {}
    person = dims.get("person") or {}
    place = dims.get("place") or {}
    typ = dims.get("type") or {}
    wholes = {}
    for kind, w in (data.get("wholes") or {}).items():
        where = w.get("where") or {}
        join = w.get("join") or {}
        wholes[kind] = Whole(
            kind=kind, source=w.get("from", "happening"), families=list(where.get("type_family") or []),
            place=where.get("place"), consecutive_days=int(join.get("consecutive_days", 1)),
            share=list(join.get("share") or []), alone_never_joins=list(w.get("alone_never_joins") or []),
            anchor=w.get("anchor"), match=list(w.get("match") or []),
            window_gap_days=(w.get("window") or {}).get("grows_while_gap_days"))
    facts = data.get("facts") or {}
    decl = MartDeclaration(
        domain=data.get("domain") or domain, version=int(data.get("version") or 1),
        home_city=(data.get("home") or {}).get("city"),
        happening_classes=list(facts.get("happening") or []), mention_classes=list(facts.get("mention") or []),
        calendar=bool((dims.get("time") or {}).get("calendar")),
        person=PersonDim(person.get("class", "PERSON"), (person.get("seed") or {}).get("property"), person.get("words"),
                         {str(k).lower(): list(v or []) for k, v in (person.get("collectives") or {}).items()},
                         _from_properties(person), bool(person.get("same_chunk"))),
        place=PlaceDim(place.get("class", "LOCATION"), (place.get("seed") or {}).get("property"),
                       list((place.get("seed") or {}).get("edges") or []),
                       _from_properties(place), bool(place.get("same_chunk"))),
        type=TypeDim(list(typ.get("classes") or []), typ.get("property", "type"),
                     {k: list(v or []) for k, v in (typ.get("families") or {}).items()},
                     {k: list(v or []) for k, v in (typ.get("families_by_name") or {}).items()}),
        wholes=wholes, raw=data,
        away_place_types=[str(x).lower() for x in ((data.get("home") or {}).get("away_place_types") or [])])
    try:
        from artmind.schema_validate import family_schema

        schema = family_schema(domain)
    except Exception:  # an unreadable schema leaves the declaration as written; `mart validate` reports it
        schema = {}
    return resolve_from_schema(decl, schema, "class" in person, "class" in place)


def validate_declaration(decl: MartDeclaration, schema: dict) -> tuple[list[str], list[str]]:
    """Errors (refuse to build) and warnings against the domain's schema."""
    errors: list[str] = []
    warnings: list[str] = []
    classes = set((schema or {}).get("entity_types") or {})
    for label, names in (("facts.happening", decl.happening_classes), ("facts.mention", decl.mention_classes),
                         ("dimensions.type.classes", decl.type.classes)):
        for c in names:
            if c not in classes:
                errors.append(f"{label}: class {c!r} is not in the domain schema")
    for label, c in (("dimensions.person.class", decl.person.entity_class),
                     ("dimensions.place.class", decl.place.entity_class)):
        if c not in classes:
            errors.append(f"{label}: class {c!r} is not in the domain schema")
    errors.extend(decl.dimension_errors)
    warnings.extend(decl.dimension_warnings)
    for fam in decl.type.families_by_name:
        if fam not in decl.type.families:
            errors.append(f"dimensions.type.families_by_name: {fam!r} is not declared under dimensions.type.families")
    for kind, w in decl.wholes.items():
        schema_fams = {f for m in decl.schema_families.values() for f in m.values()}
        for fam in w.families:
            if fam not in decl.type.families and fam not in schema_fams:
                errors.append(f"wholes.{kind}: type_family {fam!r} is not declared under dimensions.type.families")
        if w.source != "happening":
            errors.append(f"wholes.{kind}: `from` must be `happening`")
        if w.anchor not in (None, "person"):
            errors.append(f"wholes.{kind}: anchor must be `person`")
    types = (schema or {}).get("entity_types") or {}
    for label, dim in (("person", decl.person), ("place", decl.place)):
        for cls, props in dim.from_properties.items():
            if cls not in types:
                errors.append(f"dimensions.{label}.from_properties: class {cls!r} is not in the domain schema")
                continue
            declared = set((types[cls] or {}).get("properties") or {})
            for prop in props:
                if prop not in declared:
                    errors.append(f"dimensions.{label}.from_properties: {cls} declares no property {prop!r}")
        if dim.same_chunk:
            warnings.append(f"dimensions.{label}.same_chunk: a fact with no edge or property match is linked to every "
                            f"{dim.entity_class} named in its chunks")
    if not decl.home_city:
        warnings.append("home.city is not set: every place counts as away")
    return errors, warnings
