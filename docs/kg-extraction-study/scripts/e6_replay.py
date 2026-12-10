"""Replay the closed-task validation on the raw answers logged in llm_calls.log, attributing every
fact (and occasion participant edge) to the stage that kept or dropped it. Reads the prompt for the
candidate list, the declared predicate pairs, the linkable classes and the chunk text; reads the
vocabulary for each candidate's forms (link check) and the schemas for class identity.
argv: vault vocab.json out.json. Counts only."""
import json, re, sys, collections
from pathlib import Path

sys.path.insert(0, "/Users/surjitdas/projects/artmind9/.claude/worktrees/kg-extraction-review")
import os
os.environ["ARTMIND_EXPERIMENT_CLOSED"] = sys.argv[2]
from artmind.experiments import closed_task as ct  # noqa: E402

vault, vocab_path, out_path = Path(sys.argv[1]).expanduser(), sys.argv[2], sys.argv[3]
V = ct._vocab(vocab_path)
ident = json.load(open(Path(__file__).with_name("ident.json")))
IDENT = ident.get(vault.name) or ident.get(vault.name[:-1] + "a")
log = (vault / ".artmind/logs/llm_calls.log").read_text(encoding="utf-8", errors="replace")
blocks = re.split(r"\n=+\n# \d{4}-\d\d-\d\dT[\d:.]+ +\|  TYPE: chat[^\n]*\n=+\n", log)

pairs = {}
for b in blocks:
    if "# === PROMPT ===\nYou link mentions" not in b:
        continue
    pr, _, resp = b.partition("# === RESPONSE ===\n")
    text = pr.split("TEXT:\n<<<\n", 1)[1].rsplit("\n>>>\n", 1)[0]
    pairs[text] = (pr, resp.strip())  # last answer per chunk text wins (re-runs)

C = collections.Counter()
per_pred_drop = collections.Counter()
entries = {(p["cls"], p["name"]): p for p in V["entries"] + ([V["narrator"]] if V.get("narrator") else [])}
for text, (pr, resp) in pairs.items():
    C["chunks"] += 1
    link_cls = re.findall(r"^  ([A-Z_]+): ", pr.split("ENTITY CLASSES")[1].split("KNOWN ENTITIES")[0], re.M)
    cands = []
    for line in pr.split("KNOWN ENTITIES (link to these by id):\n")[1].split("\n\nPREDICATES")[0].splitlines():
        m = re.match(r"  C(\d+) ([A-Z_]+) (.*?)(?:  also: |  type: |  relation to narrator: |  \[NARRATOR|$)", line)
        if m:
            cands.append(entries.get((m.group(2), m.group(3))) or {"cls": m.group(2), "name": m.group(3), "forms": {ct.norm(m.group(3))}})
    allowed = collections.defaultdict(list)
    for line in pr.split("PREDICATES (subject class -> object class: allowed predicates; use only these):\n")[1].split("\n\n")[0].splitlines():
        m = re.match(r"  (\S+) -> (\S+): (.*)", line)
        if m:
            allowed[(m.group(1), m.group(2))].extend(x.strip() for x in m.group(3).split(","))
    C["chunks_with_candidates"] += bool(cands)
    C["candidates"] += len(cands)
    try:
        raw = ct.__dict__["json"].loads(resp) if resp.startswith("{") else None
    except Exception:
        raw = None
    if raw is None:
        from artmind.extraction import parse_json_response
        try:
            raw = parse_json_response(resp)
        except Exception:
            raw = None
    if not isinstance(raw, dict):
        C["unparsed_answers"] += 1
        continue
    text_n = " " + ct.norm(text) + " "
    by_m, why_m = {}, {}
    for m in raw.get("mentions") or []:
        C["mentions_raw"] += 1
        span = str(m.get("text") or ""); sn = ct.norm(span)
        if not sn or f" {sn} " not in text_n:
            why_m[m.get("m")] = "span_not_in_text"; continue
        link = str(m.get("link") or "").strip()
        mm = re.fullmatch(r"C(\d+)", link); ent = None; cls = None
        if mm and 1 <= int(mm.group(1)) <= len(cands):
            p = cands[int(mm.group(1)) - 1]
            ok = (sn in p["forms"] or any(sn in f or f in sn for f in p["forms"])
                  or (p.get("src") == "narrator" and sn in ct.FIRST)
                  or (sn in V["kin_of"] and any(ct.norm(x) in V["kin_of"][sn] for x in [*p.get("rel", []), *p.get("aliases", []), p.get("type") or ""])))
            if ok:
                ent = {"cls": p["cls"], "how": "linked"}
            else:
                cls = p["cls"]; C["weak_link"] += 1
        elif link.upper() == "NEW":
            cls = str(m.get("class") or "").upper()
        else:
            why_m[m.get("m")] = "bad_link"; continue
        if ent is None:
            if IDENT.get(cls) is None:
                why_m[m.get("m")] = "new_class_not_in_schema"; continue
            if IDENT.get(cls) != "name" or cls not in link_cls:
                why_m[m.get("m")] = f"new_class_identity_{IDENT.get(cls)}"; continue
            if sn in ct.PRONOUNS:
                why_m[m.get("m")] = "pronoun"; continue
            if cls == "PERSON" and ct._role_only(span, V):
                why_m[m.get("m")] = "role_only"; continue
            ent = {"cls": cls, "how": "new"}
        by_m[m.get("m")] = ent
        C["mentions_kept_" + ent["how"]] += 1
    for w in why_m.values():
        C["mention_drop_" + w] += 1
    for f in raw.get("facts") or []:
        C["facts_raw"] += 1
        pred = str(f.get("pred") or "")
        a, b = by_m.get(f.get("subj")), by_m.get(f.get("obj"))
        if not a or not b:
            reasons = []
            for side in ("subj", "obj"):
                x = f.get(side)
                if not by_m.get(x):
                    reasons.append(why_m.get(x, "no_such_mention"))
            key = "fact_drop_endpoint:" + "+".join(sorted(set(reasons)))
            C[key] += 1; per_pred_drop[("endpoint", pred)] += 1
            continue
        if pred in allowed.get((a["cls"], b["cls"]), []) or pred in allowed.get((b["cls"], a["cls"]), []):
            C["facts_kept"] += 1
            C["facts_kept_reversed"] += pred not in allowed.get((a["cls"], b["cls"]), [])
        else:
            anywhere = any(pred in v for v in allowed.values())
            C["fact_drop_pred_" + ("declared_other_pair" if anywhere else "undeclared")] += 1
            per_pred_drop[("pred", pred)] += 1
    for o in raw.get("occasions") or []:
        C["occasions_raw"] += 1
        c = str(o.get("class") or "").upper(); t = ct.norm(o.get("type"))
        valid = re.search(rf"^  {c}: ", pr, re.M) and any(
            t == ct.norm(x) for x in (re.search(rf"^  {c}: .*\n    types = (.*)$", pr, re.M) or [None, ""])[1].split(", "))
        ends = [x for x in (o.get("who") or [])] + ([o.get("where")] if o.get("where") else [])
        C["occasion_endpoints_raw"] += len(ends)
        if not valid:
            C["occasion_drop"] += 1; C["occasion_edges_lost_with_occasion"] += len(ends); continue
        C["occasions_kept"] += 1
        for x in ends:
            p = by_m.get(x)
            if not p:
                C["occ_edge_drop_endpoint:" + why_m.get(x, "no_such_mention")] += 1; continue
            if allowed.get((p["cls"], c)) or allowed.get((c, p["cls"])):
                C["occ_edges_kept"] += 1
            else:
                C["occ_edge_drop_no_pred"] += 1
    C["labels_raw"] += len(raw.get("labels") or [])

res = {"counts": dict(sorted(C.items())), "top_dropped_preds": [(k[0], k[1], n) for k, n in per_pred_drop.most_common(30)]}
Path(out_path).write_text(json.dumps(res, indent=1))
for k, v in sorted(C.items()):
    print(f"{k:55s} {v}")
