"""`artmind query survey` (spec 2026-11-01 §2): the documents a question needs
when its answer spans documents. Three legs each rank documents and RRF fuses
them (`retrieval_rank.survey_fuse`):

- D: document summaries (`:DocSummary` level `document`), vector + keyword 2:1
- C: chunk summaries (level `chunk`), best hit per document
- P: passages, Spec A's fused ranking, best chunk per document

A document without summaries is ranked by P alone; `warnings` says how many
documents in scope lack one. `vector-text` is unchanged: it is the needle tool.
"""
from __future__ import annotations

from collections.abc import Sequence

from neo4j.exceptions import ClientError

from artmind import brief, retrieval_rank, scope_check, vector_query
from artmind.graph_query import read_session, sanitize_lucene_query, serialize_record, supersedes_list

LEGS = ("D", "C", "P")
POOL = 300
MAX_TOP_DOCS = 50
#: The CLI allows 1-3 passages per document; `topic build` asks for more.
MAX_PASSAGES = 8
MISSING_SUMMARY_INDEX = (
    "the summary index is missing: run `artmind setup` inside the vault, then "
    "`artmind ingest summarise` to build summaries."
)

_SUMMARY_ROW = "kind: 'summary', id: s.id, doc_id: s.doc_id, chunk_id: s.chunk_id, text: s.text"

_SUMMARY_VECTOR = f"""
CYPHER 25
MATCH (s:DocSummary)
  SEARCH s IN (
    VECTOR INDEX summary_embedding
    FOR $embedding
    WHERE s._domain IN $domains AND s.level = $level
    LIMIT $pool
  )
WITH s, vector.similarity.cosine(s.embedding, $embedding) AS score
RETURN s {{ {_SUMMARY_ROW}, cosine: score }} AS row
ORDER BY score DESC
"""

_SUMMARY_TEXT = f"""
CALL db.index.fulltext.queryNodes('summary_text_ft', $ft_query)
YIELD node AS s, score
WHERE s._domain IN $domains AND s.level = $level
RETURN s {{ {_SUMMARY_ROW} }} AS row
ORDER BY score DESC
LIMIT $pool
"""

_DOCUMENTS = """
UNWIND $docIds AS did
MATCH (d:Document {id: did})
OPTIONAL MATCH (s:DocSummary {id: did + ':summary'})
RETURN d.id AS doc_id, coalesce(d.title, d.name) AS title, d.name AS name, d._domain AS domain,
       s.text AS summary, d._valid_from AS date,
       EXISTS { MATCH (:Document)-[:SUPERSEDES]->(d) } AS superseded,
       """ + supersedes_list("d") + """ AS supersedes
"""

#: `--by`: the date of every fused document (`_valid_from`); a default date (`_valid_precision`
#: `none`, spec 2026-11-15 §2) is no date, so the document counts as undated.
_PERIOD_DATES = """
UNWIND $docIds AS did
MATCH (d:Document {id: did})
RETURN d.id AS doc_id,
       CASE WHEN coalesce(d._valid_precision, 'day') = 'none' THEN null ELSE d._valid_from END AS date
"""

#: `--by`: keyword hits per document date over the whole passage index, not just the ranked pool.
#: A default-dated document counts as undated, as in `_PERIOD_DATES`.
_PERIOD_HITS = """
CALL db.index.fulltext.queryNodes('passage_text_ft', $ft_query, {limit: $hit_limit})
YIELD node AS p
WHERE p._domain IN $domains
MATCH (d:Document {id: p.doc_id})
RETURN CASE WHEN coalesce(d._valid_precision, 'day') = 'none' THEN null ELSE d._valid_from END AS date,
       count(DISTINCT d) AS hits
"""

HIT_LIMIT = 5000
BY_PERIODS = ("year", "month")

_COVERAGE = """
MATCH (d:Document) WHERE d._domain IN $domains
RETURN d._domain AS domain, count(d) AS total,
       count(CASE WHEN EXISTS { MATCH (:DocSummary {level: 'document'})-[:SUMMARIZES]->(d) } THEN 1 END) AS summarised
ORDER BY domain
"""


def _is_missing_summary_index(e: ClientError) -> bool:
    text = str(e).lower()
    return "summary_embedding" in text or "summary_text_ft" in text


_WINDOW = ("MATCH (d:Document {{id: {var}.doc_id}}) "
           "WHERE ($date_from IS NULL OR d._valid_from >= $date_from) "
           "AND ($date_to IS NULL OR d._valid_from <= $date_to) "
           "AND coalesce(d._valid_precision, 'day') <> 'none'\n    ")


def _windowed(cypher: str, var: str, params: dict) -> str:
    """Restrict a leg to documents dated inside --from/--to, before fusion (a leg's pool is cut first, then
    filtered). Without a window the query is returned untouched."""
    if "date_from" not in params:
        return cypher
    marker = f"RETURN {var} {{"
    return cypher.replace(marker, _WINDOW.format(var=var) + marker, 1)


def _summary_leg(session, level: str, embedding, ft_query: str, params: dict) -> list[dict]:
    vec = (vector_query._rows(session, _windowed(_SUMMARY_VECTOR, "s", params),
                              {**params, "level": level, "embedding": embedding})
           if embedding is not None else [])
    text = (vector_query._rows(session, _windowed(_SUMMARY_TEXT, "s", params),
                               {**params, "level": level, "ft_query": ft_query})
            if ft_query else [])
    return retrieval_rank.fuse_ids(vec, text)


def survey_search(
    domains,
    question: str,
    top_docs: int = 50,
    passages: int = 1,
    *,
    legs: Sequence[str] = LEGS,
    shape: str = "full",
    passage_docs: int = 3,
    gist_docs: int = 10,
    expand: Sequence[str] | None = None,
    by: str | None = None,
    per_period: int = 2,
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict:
    from artmind.graph_query import _domain_output, normalize_domains

    top_docs, passages = int(top_docs), int(passages)
    if shape not in brief.SHAPES:
        raise ValueError(f"--shape must be one of {', '.join(brief.SHAPES)}")
    passage_docs, gist_docs = int(passage_docs), int(gist_docs)
    if not 0 <= passage_docs <= 10:
        raise ValueError("--passageDocs must be between 0 and 10")
    if not 0 <= gist_docs <= 50:
        raise ValueError("--gistDocs must be between 0 and 50")
    expand = [e for e in (expand or []) if e]
    if by is not None and by not in BY_PERIODS:
        raise ValueError(f"--by must be one of {', '.join(BY_PERIODS)}")
    if by and expand:
        raise ValueError("--by and --expand cannot be combined")
    per_period = int(per_period)
    if not 1 <= per_period <= 5:
        raise ValueError("--perPeriod must be between 1 and 5")
    if not 1 <= top_docs <= MAX_TOP_DOCS:
        raise ValueError(f"--topDocs must be between 1 and {MAX_TOP_DOCS}")
    if not 1 <= passages <= MAX_PASSAGES:
        raise ValueError(f"--passages must be between 1 and {MAX_PASSAGES}")
    legs = tuple(leg for leg in LEGS if leg in set(legs))
    if not legs:
        raise ValueError("--legs needs at least one of D, C, P")
    for label, value in (("--from", date_from), ("--to", date_to)):
        if value is not None and not _is_iso_date(value):
            raise ValueError(f"{label} must be a date as YYYY-MM-DD")
    if date_from and date_to and date_from > date_to:
        raise ValueError("--from must not be after --to ('from' is before 'to')")
    domains = normalize_domains(domains)
    expanded = vector_query._expand(domains)
    warnings: list[str] = []
    ft_query = sanitize_lucene_query(question, drop_stopwords=True)
    embedding = None
    try:
        embedding = vector_query.embed_question(question)
    except Exception as e:
        warnings.append(f"vector leg unavailable: {e}")
    params = {"domains": expanded, "pool": POOL}
    if date_from or date_to:
        params.update(date_from=date_from, date_to=date_to)

    keyword_docs: set = set()
    keyword_floor = False
    rankings: dict[str, list[str]] = {}
    doc_units: dict[str, list] = {}
    passage_hits: dict[str, int] = {}
    chunk_summary: dict[str, dict] = {}
    chunk_summary_hits: dict[str, int] = {}
    with read_session() as session:
        if "P" in legs:
            try:
                vec = (vector_query._rows(session, _windowed(vector_query._passage_vector_cypher(None), "p", params),
                                          {**params, "embedding": embedding}) if embedding is not None else [])
                text = (vector_query._rows(session, _windowed(vector_query._passage_text_cypher(None), "p", params),
                                           {**params, "ft_query": ft_query}) if ft_query else [])
                keyword_docs = {r.get("doc_id") for r in text if r.get("doc_id")}
                keyword_floor = len(text) >= POOL
            except ClientError as e:
                if vector_query._is_missing_index(e):
                    raise ValueError(vector_query.MISSING_INDEX) from e
                raise
            order: list[str] = []
            for unit in retrieval_rank.passage_fuse(vec, text):
                if unit.kind != "chunk" or not unit.doc_id:
                    continue
                if unit.doc_id not in doc_units:
                    order.append(unit.doc_id)
                    doc_units[unit.doc_id] = []
                doc_units[unit.doc_id].append(unit)
                passage_hits[unit.doc_id] = passage_hits.get(unit.doc_id, 0) + unit.passages_matched
            rankings["P"] = order
        try:
            if "D" in legs:
                rankings["D"] = retrieval_rank.first_per_doc(
                    _summary_leg(session, "document", embedding, ft_query, params))
            if "C" in legs:
                fused = _summary_leg(session, "chunk", embedding, ft_query, params)
                for item in fused:
                    doc_id = item["row"].get("doc_id")
                    if doc_id:
                        chunk_summary_hits[doc_id] = chunk_summary_hits.get(doc_id, 0) + 1
                        chunk_summary.setdefault(doc_id, item["row"])
                rankings["C"] = retrieval_rank.first_per_doc(fused)
        except ClientError as e:
            if _is_missing_summary_index(e):
                raise ValueError(MISSING_SUMMARY_INDEX) from e
            raise
        fused_all = retrieval_rank.survey_fuse(rankings, weights=retrieval_rank.survey_leg_weights())
        picked = fused_all[:top_docs]
        by_info = None
        if by:
            by_info = _periods(session, fused_all, by, per_period, ft_query, expanded)
            picked = by_info["picked"]
            warnings.extend(by_info["warnings"])
        if expand:
            # Same question, no re-ranking: the named documents in the order asked.
            fused_order = {doc_id: (score, ranks, i) for i, (doc_id, score, ranks) in enumerate(picked, 1)}
            picked = [(d, *fused_order.get(d, (0.0, {}, 0))[:2]) for d in expand]
        ids = [doc_id for doc_id, _, _ in picked]
        outside, best_relevance = [], None
        if not expand and not (date_from or date_to):
            # Named documents or a date window: an out-of-scope match would not be comparable.
            best_relevance = max((u.relevance for d in ids for u in doc_units.get(d, []) if u.relevance is not None),
                                 default=None)
            outside = scope_check.outside_scope(session, domains, embedding, best_relevance)
            if outside:
                warnings.append(scope_check.warning(outside, best_relevance))
        meta = ({r["doc_id"]: r for r in (serialize_record(x) for x in session.run(_DOCUMENTS, docIds=ids))}
                if ids else {})
        coverage = [serialize_record(r) for r in session.run(_COVERAGE, domains=expanded)]

    from artmind.schema_validate import domain_summaries

    for row in coverage:
        missing = int(row.get("total") or 0) - int(row.get("summarised") or 0)
        if missing > 0 and domain_summaries(row["domain"]):  # `summaries: false` makes none
            warnings.append(f"summaries missing for {missing} of {row['total']} documents in {row['domain']}; "
                            f"run artmind ingest summarise --domain {row['domain']}")

    if by_info:
        for m in meta.values():
            m["date"] = by_info["dates"].get(m["doc_id"]) or m.get("date")
    if expand:
        return _expanded(domains, question, picked, meta, doc_units, passages, warnings, top_docs, legs)
    if shape == "brief":
        out = {
            **_domain_output(domains),
            "query_type": "survey",
            "question": question,
            "parameters": {"topDocs": top_docs, "passages": passages, "pool": POOL, "legs": list(legs),
                           "shape": "brief", "passageDocs": passage_docs, "gistDocs": gist_docs},
            "warnings": warnings,
            "documents": [],
            **({"outside_scope": outside} if outside else {}),
        }
        # The rows get what the rest of the payload leaves (measured, plus room for the
        # envelope keys `_echo_json` adds and the indentation of a non-compact print).
        envelope = brief.size(out) + brief.ENVELOPE_CHARS
        out["documents"] = _brief_documents(question, picked, meta, doc_units, chunk_summary, passage_hits,
                                            chunk_summary_hits, passage_docs, gist_docs, envelope)
        if by_info:
            _attach_periods(out, by_info, by, per_period, domains, question)
        _attach_coverage(out, keyword_docs, keyword_floor, by,
                         sum(1 for d in out["documents"] if "gist" in d or "passage" in d))
        return out

    documents = []
    for doc_id, score, ranks in picked:
        m = meta.get(doc_id) or {}
        best = chunk_summary.get(doc_id)
        documents.append({
            "doc_id": doc_id, "title": m.get("title"), "name": m.get("name"), "domain": m.get("domain"),
            "date": m.get("date") or None, "status": brief.doc_status(m.get("superseded")),
            "supersedes": m.get("supersedes") or [],
            "summary": m.get("summary"), "score": round(score, 6), "ranks": ranks,
            "hits": {"passages": passage_hits.get(doc_id, 0), "chunk_summaries": chunk_summary_hits.get(doc_id, 0)},
            "passages": [
                {"id": u.best["id"], "chunk_id": u.best["chunk_id"], "text": u.best.get("text"),
                 "relevance": None if u.relevance is None else round(u.relevance, 4)}
                for u in doc_units.get(doc_id, [])[:passages]
            ],
            "chunk_summary": {"chunk_id": best.get("chunk_id"), "text": best.get("text")} if best else None,
        })
    out = {
        **_domain_output(domains),
        "query_type": "survey",
        "question": question,
        "parameters": {"topDocs": top_docs, "passages": passages, "pool": POOL, "legs": list(legs)},
        "warnings": warnings,
        "documents": documents,
        **({"outside_scope": outside} if outside else {}),
    }
    if by_info:
        _attach_periods(out, by_info, by, per_period, domains, question)
    _attach_coverage(out, keyword_docs, keyword_floor, by, len(documents))
    return out


def _attach_coverage(out: dict, keyword_docs: set, floor: bool, by: str | None, shown: int) -> None:
    """Spec 2026-11-10 §4: how many documents match the question's words in scope, and how
    many the payload gives evidence for. A fact, no threshold: present whenever any match.

    `matching_documents` is the distinct documents of the keyword passage leg (POOL deep; at
    POOL it is a floor), or with `--by` the sum of the periods' keyword hits (over the whole
    index, HIT_LIMIT passages deep)."""
    if by and out.get("periods") is not None:
        matching = sum(int(p.get("keyword_hits") or 0) for p in out["periods"])
        floor = any("lower bound" in w for w in out.get("warnings") or [])
    else:
        matching = len(keyword_docs)
    if matching <= 0:
        return
    cov = {"matching_documents": matching, "shown": shown, "by": by}
    if floor:
        cov["at_least"] = True
    out["coverage"] = cov


def _is_iso_date(value: str) -> bool:
    import datetime

    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return len(value) == 10


def _period_of(date, by: str) -> str:
    text = str(date or "")
    if len(text) < (4 if by == "year" else 7) or not text[:4].isdigit():
        return "undated"
    return text[:4] if by == "year" else text[:7]


def _period_key(period: str) -> tuple:
    return (period == "undated", period)


def _periods(session, fused_all, by: str, per_period: int, ft_query: str, expanded) -> dict:
    """Group the whole fused list by period and add the keyword hit counts per period."""
    warnings: list[str] = []
    ids = [d for d, _, _ in fused_all]
    dates = ({r["doc_id"]: r.get("date") for r in (serialize_record(x) for x in session.run(_PERIOD_DATES, docIds=ids))}
             if ids else {})
    ranked: dict[str, list[tuple]] = {}
    for item in fused_all:
        ranked.setdefault(_period_of(dates.get(item[0]), by), []).append(item)
    hits: dict[str, int] = {}
    if ft_query:
        try:
            rows = list(session.run(_PERIOD_HITS, ft_query=ft_query, domains=expanded, hit_limit=HIT_LIMIT))
            for r in (serialize_record(x) for x in rows):
                period = _period_of(r.get("date"), by)
                hits[period] = hits.get(period, 0) + int(r.get("hits") or 0)
        except ClientError as e:
            if vector_query._is_missing_index(e):
                raise ValueError(vector_query.MISSING_INDEX) from e
            raise
        if sum(hits.values()) >= HIT_LIMIT:
            warnings.append(f"keyword_hits are a lower bound (more than {HIT_LIMIT} matching passages)")
    chosen = {p: items[:per_period] for p, items in ranked.items()}
    total = sum(len(v) for v in chosen.values())
    if total > MAX_TOP_DOCS:
        # Fair cut: the top document of every period first (chronological), then fill by fused score.
        order = sorted(chosen, key=_period_key)
        kept_periods = order
        if len(order) > MAX_TOP_DOCS:
            kept_periods = sorted(sorted(order, key=lambda p: (-hits.get(p, 0), _period_key(p)))[:MAX_TOP_DOCS],
                                  key=_period_key)
        keep = {chosen[p][0][0] for p in kept_periods}
        rest = sorted((i for p in kept_periods for i in chosen[p][1:]), key=lambda t: (-t[1], t[0]))
        keep |= {i[0] for i in rest[:MAX_TOP_DOCS - len(keep)]}
        lost = [p for p in order if p not in kept_periods or len([i for i in chosen[p] if i[0] in keep]) < len(chosen[p])]
        chosen = {p: [i for i in v if i[0] in keep] for p, v in chosen.items() if p in kept_periods}
        dropped = [p for p in order if p not in kept_periods]
        msg = f"--by {by}: {total} documents across {len(order)} periods; showing {MAX_TOP_DOCS}"
        if dropped:
            msg += f"; periods dropped (fewest keyword hits): {', '.join(dropped)}"
        trimmed = [p for p in lost if p not in dropped]
        if trimmed:
            msg += f"; periods that lost rows: {', '.join(trimmed)}"
        warnings.append(msg + ". Narrow with --perPeriod or a tighter question.")
    shown = set(chosen)
    periods = []
    for period in sorted(shown | set(hits), key=_period_key):
        docs = chosen.get(period, [])
        periods.append({"period": period, "keyword_hits": hits.get(period, 0), "ranked": len(ranked.get(period, [])),
                        "ids": [d for d, _, _ in docs], "items": docs,
                        "dropped": period in ranked and period not in chosen})
    periods = [p for p in periods if not p["dropped"]]
    picked = [item for p in periods for item in p["items"]]
    return {"picked": picked, "periods": periods, "warnings": warnings,
            "dates": {d: v for d, v in dates.items() if v}}


def _period_bounds(period: str) -> tuple[str, str] | None:
    import calendar

    if period == "undated":
        return None
    if len(period) == 4:
        return f"{period}-01-01", f"{period}-12-31"
    year, month = int(period[:4]), int(period[5:7])
    return f"{period}-01", f"{period}-{calendar.monthrange(year, month)[1]:02d}"


def _attach_periods(out: dict, info: dict, by: str, per_period: int, domains, question: str) -> None:
    """Split the flat `documents` (kept, in period order) into `periods` and sign-post empty ones."""
    from artmind import hints

    rows, at = out["documents"], 0
    periods, nxt, undated_empty = [], None, False
    partial: list[tuple[int, str]] = []
    for p in info["periods"]:
        n = len(p["ids"])
        row = {"period": p["period"], "keyword_hits": p["keyword_hits"], "ranked": p["ranked"], "shown": n,
               "documents": rows[at:at + n]}
        # An empty period has its own signpost below (graph timeline); partial is for a period shown in part.
        if p["keyword_hits"] > n > 0:
            row["partial"] = True
            if _period_bounds(p["period"]):
                partial.append((p["keyword_hits"] - n, p["period"]))
        periods.append(row)
        at += n
        if n or not p["keyword_hits"]:
            continue
        bounds = _period_bounds(p["period"])
        if bounds is None:
            undated_empty = True
        elif nxt is None:
            nxt = (f"artmind query graph timeline {hints.domain_flags(domains)} "
                   f"--from {bounds[0]} --to {bounds[1]} --compact")
    if undated_empty:
        out["warnings"].append("undated documents match the question (keyword_hits) but none is ranked; "
                               "they have no date to narrow by")
    partial_periods = [r["period"] for r in periods if r.get("partial")]
    lead = None
    if partial_periods:
        out["complete"] = False
        out["partial_periods"] = partial_periods
        if partial:
            gap, widest = max(partial, key=lambda t: (t[0], [-ord(c) for c in t[1]]))
            start, end = _period_bounds(widest)
            lead = (f"artmind query survey {hints.domain_flags(domains)} --from {start} --to {end} "
                    f"--shape brief --compact {hints.quote(question)}")
    out["by"] = by
    out["periods"] = periods
    out["parameters"]["by"] = by
    out["parameters"]["perPeriod"] = per_period
    out["next"] = hints.join_next(hints.join_next(lead, out.get("next")), nxt)


def _passage(unit) -> dict:
    return {"passage_id": unit.best["id"], "chunk_id": unit.best["chunk_id"], "text": brief.cut_keep(unit.best.get("text"), brief.PASSAGE_CHARS),
            "relevance": None if unit.relevance is None else round(unit.relevance, 4)}


def _brief_documents(question, picked, meta, doc_units, chunk_summary, passage_hits, chunk_summary_hits,
                     passage_docs, gist_docs, envelope: int = brief.ENVELOPE_CHARS) -> list[dict]:
    """Spec 2026-11-05 §4 / §4.2: every document listed; how much is shown varies."""
    inputs, facts = [], {}
    for rank, (doc_id, score, _) in enumerate(picked, 1):
        m = meta.get(doc_id) or {}
        units = doc_units.get(doc_id, [])
        cs = chunk_summary.get(doc_id)
        title = brief.doc_title(m.get("title"), m.get("name"))
        texts = []
        if units:
            texts.append(("passage", units[0].best.get("text") or ""))
        if cs:
            texts.append(("chunk_summary", cs.get("text") or ""))
        if m.get("summary"):
            texts.append(("document_summary", m["summary"]))
        inputs.append(brief.GistInput(doc_id, texts, title))
        facts[doc_id] = {
            "rank": rank, "doc_id": doc_id, "title": title, "domain": m.get("domain"), "date": m.get("date") or None,
            "status": brief.doc_status(m.get("superseded")), "score": round(score, 6),
            "replaced": brief.replaced_refs(m.get("supersedes")),
            "hits": {"passages": passage_hits.get(doc_id, 0), "chunk_summaries": chunk_summary_hits.get(doc_id, 0)},
            "best": {"passage_id": units[0].best["id"] if units else None,
                     "chunk_id": units[0].best["chunk_id"] if units else (cs or {}).get("chunk_id")},
            "passage": _passage(units[0]) if units else None,
            "_relevance": units[0].relevance if units else None,
        }
    for doc_id, g in brief.build_gists(question, inputs).items():
        facts[doc_id].update(g)
    cands = []
    for doc_id, d in facts.items():
        cands.append(brief.Candidate(
            doc_id, d["rank"], picked[d["rank"] - 1][1], sum(d["hits"].values()), d["_relevance"],
            d["passage"] is not None, brief.size(brief.survey_row("line", d)),
            brief.size(brief.survey_row("gist", d)), brief.size(brief.survey_row("passage", d))))
    kinds = brief.allocate(cands, passage_docs=passage_docs, gist_docs=gist_docs, budget=brief.output_budget(),
                           envelope=envelope)
    return [brief.survey_row(kinds[doc_id], facts[doc_id]) for doc_id, _, _ in picked]


def _expanded(domains, question, picked, meta, doc_units, passages, warnings, top_docs, legs) -> dict:
    """`--expand`: passage rows for the named documents under the same question."""
    from artmind.graph_query import _domain_output

    rows = []
    for rank, (doc_id, score, _) in enumerate(picked, 1):
        m = meta.get(doc_id) or {}
        units = doc_units.get(doc_id, [])[:passages]
        if not m:
            warnings.append(f"--expand: no document {doc_id} found")
        elif not units:
            warnings.append(f"--expand: no passage of {doc_id} matched this question")
        ref = brief.doc_ref(doc_id, m.get("title"), m.get("name"), m.get("domain"), m.get("date"), m.get("superseded"),
                        m.get("supersedes"))
        for u in units:
            rows.append(brief.passage_row(len(rows) + 1, u.best["id"], u.best["chunk_id"], u.best.get("text"),
                                          None if u.relevance is None else round(u.relevance, 4), ref))
    return {
        **_domain_output(domains), "query_type": "survey", "question": question,
        "parameters": {"topDocs": top_docs, "passages": passages, "pool": POOL, "legs": list(legs),
                       "shape": "brief", "expand": [d for d, _, _ in picked]},
        "warnings": warnings, "documents": [], "passages": rows,
    }
