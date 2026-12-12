"""`mart build` (spec §8): graph + records → tables → storage + metadata. No LLM."""
from __future__ import annotations

from artmind.mart import graph as mart_graph
from artmind.mart import metadata, records, storage, tables


def _generation(domains) -> int:
    from artmind.catalogue.state import generations
    from artmind.graph_query import read_session

    with read_session() as session:
        return sum(generations(session, list(domains)).values())


def _part_classes(decl) -> list[str]:
    from artmind.schema_validate import classes_without_identity_tools, family_schema

    try:
        return sorted(classes_without_identity_tools(family_schema(decl.domain)))
    except Exception:  # an unreadable schema: no part filter (`mart validate` reports the schema)
        return []


def assemble_all(decl, domains) -> dict[str, list[dict]]:
    classes = sorted(set(decl.happening_classes))
    members = {decl.person.entity_class: mart_graph.members(domains, decl.person.entity_class),
               decl.place.entity_class: mart_graph.members(domains, decl.place.entity_class)}
    dim_props = sorted({p for dim in (decl.person, decl.place) for props in dim.from_properties.values() for p in props})
    happen = mart_graph.happenings(domains, classes, dim_props)
    mention = mart_graph.mentions(domains, decl.mention_classes)
    bridge = mart_graph.bridges(domains, classes, [decl.person.entity_class, decl.place.entity_class],
                                _part_classes(decl))
    same = {dim.entity_class: mart_graph.same_chunk_members(domains, classes, dim.entity_class)
            for dim in (decl.person, decl.place) if dim.same_chunk}
    recs = records.load_dimensions(decl.domain)
    out = tables.assemble(decl, happen, mention, bridge, recs, records.load_periods(decl.domain), members=members,
                          same_chunk=same)
    if decl.wholes:
        from artmind.mart import wholes

        out.update(wholes.compute(decl, out))
    return out


def require_dimensions(decl) -> None:
    """Refuse to go on with a dimension class the schema leaves ambiguous (several `who` / `where` classes)."""
    import click

    if getattr(decl, "dimension_errors", None):
        raise click.ClickException("; ".join(decl.dimension_errors))


def build(decl, domains, *, dry_run: bool) -> dict:
    require_dimensions(decl)
    assembled = assemble_all(decl, domains)
    result = {"domain": decl.domain, "generation": _generation(domains),
              "rows": {k: len(v) for k, v in assembled.items()}}
    if dry_run:
        return result
    storage.write_tables(decl.domain, assembled)
    result["metadata"] = str(metadata.write(decl.domain, assembled))
    return result
