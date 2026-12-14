#!/usr/bin/env python3
"""
jev_test_v2.py — Matcher A/B (LLM vs Jev) on RODI qpair-derived gold.

WHY THIS TEST EXISTS
  The paper's benchmark is query-answer F1: run each .qpair's SQL on the
  source DB and its SPARQL through LogMap+Ontop over PostgreSQL, then compare
  answer sets. That pipeline (PostgreSQL + LogMap + Ontop) is NOT available in
  this environment, so query-answer F1 cannot be reproduced here. This is the
  feasible, matcher-level layer of the same benchmark: for every RODI qpair we
  derive a (source DB concept -> gold ontology concept) pair, feed BOTH matchers
  the *frozen* BGE-M3 candidate list (the "benchmark unchanged" part), and score
  each matcher against the qpair gold. The only variable is the matcher backend.

ARMS (identical inputs, identical candidate lists; only the matcher differs)
  A. rc.Matcher(llm=deepseek-ovh-main)  — the authors' LLM matcher (the "--llm"
     pipeline; PAIR_PREDICTION_PROMPT + JSON coercion), mirroring jev_benchmark.py
  B. rc.JevMatcher(jev-1.14.0)          — Jev System One matcher ("--jev" pipeline)

GOLD DERIVATION (conservative; anything ambiguous is EXCLUDED, not guessed)
  class*   : FROM <table>            -> gold = the rdf:type class object
  attrib*  : SELECT <col> FROM <tbl> -> gold = the property predicate (:prop ?v)
  link/*   : EXCLUDED. The SQL FK column name does not reliably equal the
             ontology relationship predicate (e.g. FK "Review.writtenBy" vs
             SPARQL ":writeReview" — an inverse), and a qpair can carry several
             relationship predicates, so mechanical pairing would inject wrong
             gold. Link qpairs are reported (count + list) for manual annotation.

SCORING
  candidate list = frozen top-K BGE-M3 IRIs for the source key, mapped to short
  names (the authors' matcher consumes short names, cf. ONTOLOGY_CLASSES).
  hit  = matcher target_concept == gold local name (case-insensitive).
  coverage = gold local name present in that source's frozen candidate list
             (a miss outside coverage is a RETRIEVER failure, not a matcher one;
             accuracy is therefore also reported conditioned on coverage).

ENV (defaults mirror jev_benchmark.py)
  LLM4VKG_API_BASE   default http://litellm:9999/v1   (grid LiteLLM gateway)
  LLM4VKG_MODEL      default deepseek-ovh-main
  LLM4VKG_API_KEY    optional; the grid gateway needs no key
  TYPESAFE_API_KEY   required for arm B (Jev)

USAGE
  python scripts/jev_test_v2.py --dry            # derive + validate, no API calls
  python scripts/jev_test_v2.py                  # both arms, full run
  python scripts/jev_test_v2.py --limit 6        # smoke subset
  python scripts/jev_test_v2.py --arms jev       # arm B only
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import run_components as rc  # noqa: E402

DATASET_DIRS = {
    "cmt_structured": ROOT / "datasets/rodi/cmt_structured",
    "sigkdd_renamed": ROOT / "datasets/rodi/sigkdd_renamed",
}
FROZEN_INPUTS = {
    "cmt_structured": ROOT / "experiments/ddf172/inputs/cmt_structured.json",
    "sigkdd_renamed": ROOT / "experiments/ddf172/inputs/sigkdd_renamed.json",
}
JEV_COST_PER_MTOK = rc.JEV_COST_PER_MTOK  # single source: run_components


# ----------------------------------------------------------------------------
# qpair parsing
# ----------------------------------------------------------------------------
def unescape_block(v: str) -> str:
    """qpair sql/sparql use ' \\n\\' line-continuations and \\n / \\t escapes."""
    v = re.sub(r"[ \t]*\\n\\[ \t]*\r?\n?", "\n", v)  # continuation marker -> newline
    v = v.replace("\\n", "\n").replace("\\t", "\t").replace("\\r", "\r")
    return v.strip()


def parse_qpair(path: Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    d = {}
    for m in re.finditer(r"^(name|orderNum|sql|sparql|categories)=(.*?)(?=^\w+=|\Z)",
                         text, re.S | re.M):
        d[m.group(1)] = m.group(2)
    for k in ("name", "orderNum", "categories"):
        d[k] = d.get(k, "").strip()
    for k in ("sql", "sparql"):
        d[k] = unescape_block(d.get(k, ""))
    d["qpair"] = path.stem
    return d


# ----------------------------------------------------------------------------
# gold + source derivation
# ----------------------------------------------------------------------------
def sparql_gold(sparql: str, category: str) -> list[str]:
    """Return gold local name(s) from a SPARQL query, per category."""
    # strip prefix declarations
    body = re.sub(r"prefix\s+\S+\s*<[^>]*>\s*;?", "", sparql, flags=re.I)
    if category.startswith("class"):
        # gold = object of rdf:type / a  ->  :ClassName
        objs = re.findall(r"(?:rdf:type|\ba)\s+:([A-Za-z_][\w-]*)", body)
        return sorted(set(objs))
    if category.startswith("attrib"):
        # gold = property predicate  :prop ?var   (not rdf:type, not a variable)
        preds = re.findall(r":([A-Za-z_][\w-]*)\s+\?", body)
        # exclude anything that is actually a type object already captured
        return sorted(set(preds))
    return []  # link/* excluded from auto-derivation


_ALIAS_STOP = {"WHERE","JOIN","ON","ORDER","GROUP","LIMIT","INNER","LEFT","RIGHT",
               "FULL","OUTER","SET","HAVING","UNION","VALUES","AND","OR","AS","USING",
               "NATURAL","CROSS","WITH","SELECT"}


def _resolve_alias(sql: str, table):
    """Map a SQL table alias to its real table name (FROM t a / JOIN t a)."""
    if not table:
        return table
    alias = {}
    for m in re.finditer(r'(?:\bFROM|\bJOIN)\s+"?([A-Za-z_]\w*)"?(?:\s+(?:AS\s+)?([A-Za-z_]\w*))?', sql, re.I):
        tbl, a = m.group(1), m.group(2)
        if a and a.upper() not in _ALIAS_STOP:
            alias[a.lower()] = tbl
    return alias.get(table.lower(), table)


def sql_source(sql: str, category: str):
    """Return (table, column_or_None) referenced by the query."""
    if category.startswith("class"):
        m = re.search(r'\bFROM\s+"?([A-Za-z_]\w*)"?', sql, re.I)
        return (m.group(1), None) if m else (None, None)
    if category.startswith("attrib"):
        # full selected column token, possibly qualified (tbl.col or "tbl"."col")
        ms = re.search(
            r'\bSELECT\s+(?:DISTINCT\s+)?((?:"[^"]+"|[A-Za-z_]\w*)'
            r'(?:\s*\.\s*(?:"[^"]+"|[A-Za-z_]\w*))?)', sql, re.I)
        if not ms:
            return (None, None)
        parts = [p.strip().strip('"').strip('`') for p in ms.group(1).split(".")]
        if len(parts) >= 2:
            table, col = parts[0], parts[1]
        else:
            col = parts[0]
            if col.upper() in {"COUNT", "SUM", "AVG", "MIN", "MAX"}:
                return (None, None)
            mt = re.search(r'\bFROM\s+"?([A-Za-z_]\w*)"?', sql, re.I)
            table = mt.group(1) if mt else None
        return (_resolve_alias(sql, table), col)
    return (None, None)


def _stem(name: str) -> str:
    """Normalise a column / class name for discriminator matching: strip a
    leading is_/has_ prefix (token-aware, so 'island' is not mangled) and drop
    case plus -/_ separators.  'is_Co-author' and 'Co-author' both -> 'coauthor'."""
    m = re.match(r'^(?:is|has)[_-](.+)$', name, re.I)
    if m:
        name = m.group(1)
    return name.lower().replace("-", "").replace("_", "")


def _where_columns(sql: str) -> list:
    """(table, column) references appearing in the WHERE clause."""
    m = re.search(r'\bWHERE\b(.*?)(?:\bORDER\b|\bGROUP\b|\bLIMIT\b|;|\Z)', sql, re.I | re.S)
    if not m:
        return []
    out = []
    for mm in re.finditer(r'"?([A-Za-z_]\w*)"?\s*\.\s*"?([A-Za-z_][A-Za-z0-9_-]*)"?', m.group(1)):
        out.append((mm.group(1), mm.group(2)))
    return out


def derive_pairs(qp: dict):
    """-> (pairs, exclusion_reason). pairs = list of dict(source_raw, column, gold)."""
    cats = [c.strip() for c in qp["categories"].split(",") if c.strip()]
    cat = cats[0] if cats else ""
    if cat.startswith("link"):
        return [], f"link/path excluded (FK naming != ontology predicate; inverse/ambiguity)"
    golds = sparql_gold(qp["sparql"], cat)
    table, col = sql_source(qp["sql"], cat)
    if not golds:
        return [], f"no gold derivable for category '{cat}'"
    if not table:
        return [], "no FROM table in SQL"
    if cat.startswith("attrib") and not col:
        return [], "attrib qpair with no selected column"
    # Class query: the table alone may not determine the gold — a WHERE clause on
    # a boolean/discriminator column (e.g. "Person"."is_Reviewer" = true) is what
    # actually separates sibling classes (Author / Co-author / Reviewer all live in
    # Person).  Frozen column-level rows (Person.is_Reviewer) carry PROPERTY
    # candidates, not classes, so the candidate list stays the table-level row;
    # the discriminator is instead carried in source_concept, which the matcher
    # sees.  Sibling queries then become distinct, answerable calls instead of
    # collapsing into one ambiguous "Person" call.  Value-only discriminators
    # (Paper.TYPE = 1 vs 2) are not name-encoded; those stay on the bare table
    # and the conflicting-gold filter in main() drops them.
    source_concept = source_raw = f"{table}.{col}" if (cat.startswith("attrib") and col) else table
    if cat.startswith("class") and golds:
        gold_stems = {_stem(g) for g in golds}
        for wt, wc in _where_columns(qp["sql"]):
            if _stem(wc) in gold_stems:
                source_concept = f"{wt}.{wc}"
                break
    return [{"source_raw": source_raw, "table": table, "column": col,
             "source_concept": source_concept,
             "gold": golds[0], "golds_all": golds, "category": cat}], ""


# ----------------------------------------------------------------------------
# frozen inputs + ontology
# ----------------------------------------------------------------------------
def load_frozen(dataset: str) -> dict:
    d = json.loads(FROZEN_INPUTS[dataset].read_text())
    # case-insensitive lookup of source concept -> frozen key
    lookup = {}
    for k in d["rows"]:
        lookup[k.lower()] = k
    return {"rows": d["rows"], "lookup": lookup, "iris": d.get("iris", [])}


def local_name(iri: str) -> str:
    s = str(iri)
    for sep in ("#", "/"):
        if sep in s:
            s = s.rsplit(sep, 1)[-1]
    return s


def candidates_for(frozen: dict, key: str, topk: int) -> list[str]:
    row = frozen["rows"].get(key, {})
    ranked = row.get("ranked", [])  # int indices into frozen["iris"] (top-50)
    iris = frozen.get("iris", [])
    out = []
    for idx in ranked[:topk]:
        if isinstance(idx, int) and 0 <= idx < len(iris):
            out.append(local_name(iris[idx]))
        elif isinstance(idx, str):
            out.append(local_name(idx))
    return out


def ontology_locals(dataset: str) -> set[str]:
    """Set of local names (classes + properties) appearing in the ontology."""
    ttl = DATASET_DIRS[dataset] / "ontology.ttl"
    try:
        from rdflib import Graph
        g = Graph(); g.parse(str(ttl), format="turtle")
        names = set()
        for s, p, o in g:
            for t in (s, p):
                names.add(local_name(t))
            # rdf:type objects (classes) too
            if str(p).endswith("#type") or str(p) == "http://www.w3.org/1999/02/22-rdf-syntax-ns#type":
                names.add(local_name(o))
        return names
    except Exception:
        # fallback: regex the ttl for :LocalName tokens
        txt = ttl.read_text(errors="replace")
        return set(re.findall(r":([A-Za-z_][\w-]*)", txt))


# ----------------------------------------------------------------------------
# matchers
# ----------------------------------------------------------------------------
class _StubRetriever:
    """No-op retriever: candidates are frozen, so the live retriever is never
    used for retrieval. Present only so that a matcher API failure degrades
    through the heuristic path (Matcher.invoke -> super().invoke, thresholds
    on similarity) to 'no match' instead of crashing; similarity() is always
    0.0 here, so the heuristic can never invent a hit."""
    def similarity(self, a, b):
        return 0.0


def build_llm(usage_out):
    base = os.environ.get("LLM4VKG_API_BASE", "http://litellm:9999/v1")
    model = os.environ.get("LLM4VKG_MODEL", "deepseek-ovh-main")
    key = os.environ.get("LLM4VKG_API_KEY") or "grid-no-key-needed"
    return rc.make_llm(base, key, model, usage_out=usage_out), model


# percentile helper: rc.pct (single formula across all scripts, audit
# finding 10 - jev_test.py and jev_benchmark.py had divergent copies)
pct = rc.pct


# ----------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry", action="store_true", help="derive + validate only; no API calls")
    ap.add_argument("--topk", type=int, default=50, help="candidate list size (default 50)")
    ap.add_argument("--limit", type=int, default=0, help="cap derived pairs (smoke)")
    ap.add_argument("--arms", default="llm,jev", help="comma list: llm,jev (default both)")
    ap.add_argument("--dataset", default="", help="restrict to one dataset")
    ap.add_argument("--out", default=str(ROOT / "docs/results/jev"), help="output dir")
    args = ap.parse_args()

    arms = [a.strip().lower() for a in args.arms.split(",") if a.strip()]
    datasets = [args.dataset] if args.dataset else list(DATASET_DIRS)

    # ---- derive + validate -------------------------------------------------
    derived = []          # rows: dataset,qpair,category,source_raw,gold,...
    excluded = []         # (dataset,qpair,category,reason)
    for ds in datasets:
        qdir = DATASET_DIRS[ds] / "queries"
        if not qdir.is_dir():
            print(f"[warn] no queries dir for {ds}: {qdir}", file=sys.stderr)
            continue
        frozen = load_frozen(ds)
        onto = ontology_locals(ds)
        for qp_path in sorted(qdir.glob("*.qpair")):
            qp = parse_qpair(qp_path)
            pairs, reason = derive_pairs(qp)
            if reason:
                excluded.append((ds, qp["qpair"], qp["categories"], reason))
                continue
            for pr in pairs:
                # map source -> frozen key
                key = frozen["lookup"].get(pr["source_raw"].lower())
                # gold validation
                gold = pr["gold"]
                derived.append({
                    "dataset": ds, "qpair": qp["qpair"], "category": pr["category"],
                    "source_raw": pr["source_raw"], "source_concept": pr["source_concept"],
                    "frozen_key": key or "",
                    "gold": gold, "golds_all": ",".join(pr["golds_all"]),
                    "gold_in_ontology": gold in onto,
                })

    # ---- drop conflicting-gold sources ------------------------------------
    # A source concept that maps to >1 distinct gold is not answerable from the
    # source name alone (e.g. Paper.TYPE = 1 vs 2 -> PaperFullVersion vs
    # PaperAbstract).  Both arms see the same ambiguous input, so excluding
    # keeps accuracy honest; the count is reported in the derivation summary.
    by_sc = defaultdict(set)
    for r in derived:
        if r["frozen_key"]:
            by_sc[(r["dataset"], str(r["source_concept"]).lower())].add(str(r["gold"]).lower())
    conflicting = {k for k, gs in by_sc.items() if len(gs) > 1}
    if conflicting:
        kept = []
        for r in derived:
            if (r["dataset"], str(r["source_concept"]).lower()) in conflicting:
                excluded.append((r["dataset"], r["qpair"], r["category"],
                                 f"conflicting golds for source '{r['source_concept']}'"))
            else:
                kept.append(r)
        derived = kept

    if args.limit:
        derived = derived[:args.limit]

    # ---- coverage + candidate lists ---------------------------------------
    for row in derived:
        ds, key = row["dataset"], row["frozen_key"]
        if not key:
            row["covered"] = False; row["candidates"] = []; row["n_cands"] = 0
            continue
        frozen = load_frozen(ds)
        cands = candidates_for(frozen, key, args.topk)
        row["candidates"] = cands
        row["n_cands"] = len(cands)
        row["covered"] = row["gold"] in cands

    # ---- report derivation (always) ---------------------------------------
    n = len(derived)
    mapped = sum(1 for r in derived if r["frozen_key"])
    onto_ok = sum(1 for r in derived if r["gold_in_ontology"])
    covered = sum(1 for r in derived if r.get("covered"))
    print("=" * 72)
    print("Jev total test — matcher A/B on qpair-derived gold")
    print("=" * 72)
    print(f"derived pairs        : {n}")
    print(f"  source mapped to a frozen key : {mapped}/{n}")
    print(f"  gold in ontology     : {onto_ok}/{n}")
    print(f"  gold covered by candidates (top-{args.topk}) : {covered}/{n}")
    by_cat = defaultdict(int)
    for r in derived:
        by_cat[r["category"]] += 1
    print("  by category:")
    for c, k in sorted(by_cat.items()):
        cov = sum(1 for r in derived if r["category"] == c and r.get("covered"))
        mp = sum(1 for r in derived if r["category"] == c and r["frozen_key"])
        print(f"    {c:24s} {k:3d} pairs  mapped {mp}/{k}  covered {cov}/{k}")
    if excluded:
        print(f"excluded qpairs      : {len(excluded)}")
        exc_cat = defaultdict(int)
        for _, _, c, _ in excluded:
            exc_cat[c] += 1
        for c, k in sorted(exc_cat.items()):
            print(f"    {c:24s} {k}")
    unmapped = [r for r in derived if not r["frozen_key"]]
    if unmapped:
        print(f"UNMAPPED sources ({len(unmapped)}): "
              + ", ".join(sorted({r['source_raw'] for r in unmapped})[:15]))
    no_gold = [r for r in derived if not r["gold_in_ontology"]]
    if no_gold:
        print(f"GOLD NOT IN ONTOLOGY ({len(no_gold)}): "
              + ", ".join(sorted({r['gold'] for r in no_gold})[:15]))

    if args.dry:
        print("\n[dry] stopping before API calls. Sample derived rows:")
        for r in derived[:12]:
            print(f"  {r['dataset']:16s} {r['qpair']:5s} {r['category']:16s} "
                  f"src={r['source_raw']:24s} sc={r['source_concept']:26s} "
                  f"gold={r['gold']:20s} cov={r.get('covered')}")
        return

    # ---- live arms ---------------------------------------------------------
    # llm_usage initialized unconditionally: the summary block below sums it
    # without the old `'llm_usage' in dir()` probe (audit cleanup)
    llm_usage = []
    if "llm" in arms:
        llm_fn, llm_model = build_llm(llm_usage)
        llm_matcher = rc.Matcher(retriever=_StubRetriever(), llm=llm_fn)
        print(f"\n[arm A] LLM matcher: model={llm_model} base={os.environ.get('LLM4VKG_API_BASE','http://litellm:9999/v1')}")
    if "jev" in arms:
        if not os.environ.get("TYPESAFE_API_KEY"):
            sys.exit("TYPESAFE_API_KEY is required for arm B (jev)")
        jev_matcher = rc.JevMatcher(retriever=_StubRetriever())
        print("[arm B] Jev matcher: jev-1.14.0")

    # dedupe: one call per unique (dataset, source_concept).  Candidates come
    # from the frozen table/column row (frozen_key); the matcher sees the qpair's
    # source_concept, which may carry a WHERE discriminator.
    uniq = {}
    for r in derived:
        if r["frozen_key"]:
            uniq.setdefault((r["dataset"], str(r["source_concept"]).lower()), r)
    print(f"unique matcher calls : {len(uniq)} (dataset,source_concept) pairs")

    results = {}  # (ds,source_concept) -> {arm: {target,label,latency,usage}}
    done = 0
    for (ds, sc), r in uniq.items():
        cands = r["candidates"]
        if not cands:
            continue
        payload = {"source_concept": r["source_concept"], "target_concepts": cands}
        done += 1
        if done % 10 == 0:
            print(f"  ... {done}/{len(uniq)}")
        results[(ds, sc)] = {}
        if "llm" in arms:
            t0 = time.perf_counter()
            try:
                out = llm_matcher.invoke(payload)
            except Exception as e:
                out = {"label": "error", "target_concept": None, "error": str(e)}
            results[(ds, sc)]["llm"] = {
                "target": out.get("target_concept"), "label": out.get("label"),
                "latency": time.perf_counter() - t0, "error": out.get("error", ""),
                "backend": out.get("backend", "llm"),
            }
        if "jev" in arms:
            t0 = time.perf_counter()
            try:
                out = jev_matcher.invoke(payload)
            except Exception as e:
                out = {"label": "error", "target_concept": None, "error": str(e)}
            results[(ds, sc)]["jev"] = {
                "target": out.get("target_concept"), "label": out.get("label"),
                "latency": time.perf_counter() - t0, "usage": out.get("usage", {}),
                "error": out.get("error", ""),
                # backend recorded per row so a degraded heuristic run can
                # never masquerade as a live Jev result (audit finding 1)
                "backend": out.get("backend", "jev"),
            }

    # ---- score -------------------------------------------------------------
    rows_out = []
    for r in derived:
        res = results.get((r["dataset"], str(r["source_concept"]).lower()), {})
        llm = res.get("llm", {}); jev = res.get("jev", {})
        llm_hit = (llm.get("target") or "").lower() == r["gold"].lower() if llm else None
        jev_hit = (jev.get("target") or "").lower() == r["gold"].lower() if jev else None
        agree = (llm.get("target") == jev.get("target")) if (llm and jev) else None
        rows_out.append({
            "dataset": r["dataset"], "qpair": r["qpair"], "category": r["category"],
            "source_raw": r["source_raw"], "source_concept": r["source_concept"],
            "frozen_key": r["frozen_key"],
            "gold": r["gold"], "covered": r.get("covered"),
            "llm_target": llm.get("target", ""), "llm_label": llm.get("label", ""),
            "llm_hit": "" if llm_hit is None else int(llm_hit),
            "llm_latency": f"{llm.get('latency', 0):.3f}" if llm else "",
            "llm_backend": llm.get("backend", "") if llm else "",
            "jev_target": jev.get("target", ""), "jev_label": jev.get("label", ""),
            "jev_hit": "" if jev_hit is None else int(jev_hit),
            "jev_latency": f"{jev.get('latency', 0):.3f}" if jev else "",
            # per-row backend + tokens: proves liveness by construction -
            # a fallback row carries jev-fallback and zero tokens (audit #1)
            "jev_backend": jev.get("backend", "") if jev else "",
            "jev_in_tokens": (jev.get("usage", {}).get("input_tokens", 0)
                              if jev else ""),
            "jev_out_tokens": (jev.get("usage", {}).get("output_tokens", 0)
                               if jev else ""),
            "agree": "" if agree is None else int(bool(agree)),
        })

    # ---- validity guard (audit finding 1) ----------------------------------
    # A degraded backend (heuristic fallback) or an errored call means the
    # run is NOT a live result: refuse to overwrite pairs.csv/summary.md.
    problems = []
    for (ds, sc), res in results.items():
        for arm, r in res.items():
            if r.get("backend") == "jev-fallback":
                problems.append(f"{ds} {sc} [{arm}]: Jev degraded to the "
                                f"heuristic fallback")
            if r.get("error") or r.get("label") == "error":
                problems.append(f"{ds} {sc} [{arm}]: "
                                f"{r.get('error') or r.get('label')}")
    if problems:
        print("\n" + "=" * 70)
        print(f"RUN INVALID - {len(problems)} problem(s); NO CSV WRITTEN:")
        for p in problems:
            print(f"  - {p}")
        return 1

    outdir = Path(args.out); outdir.mkdir(parents=True, exist_ok=True)
    csv_path = outdir / "pairs.csv"
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_out[0].keys()))
        w.writeheader(); w.writerows(rows_out)

    # summary metrics
    def acc(arm):
        scored = [r for r in rows_out if r[f"{arm}_hit"] != ""]
        hits = sum(int(r[f"{arm}_hit"]) for r in scored)
        cov = [r for r in scored if str(r["covered"]) == "True"]
        cov_hits = sum(int(r[f"{arm}_hit"]) for r in cov)
        return hits, len(scored), cov_hits, len(cov)
    lat = {a: [results[k][a]["latency"] for k in results if a in results[k]] for a in arms}
    agree_n = sum(1 for r in rows_out if r["agree"] == 1)
    agree_d = sum(1 for r in rows_out if r["agree"] != "")

    print("\n" + "=" * 72)
    print("RESULTS")
    print("=" * 72)
    for a in arms:
        h, tot, ch, ctot = acc(a)
        lats = lat.get(a, [])
        line = f"  {a.upper():4s} accuracy: {h}/{tot}"
        if ctot:
            line += f"   (covered: {ch}/{ctot} = {100*ch/ctot:.1f}%)"
        if lats:
            line += f"   latency p50={pct(lats,50):.2f}s p95={pct(lats,95):.2f}s mean={statistics.mean(lats):.2f}s"
        print(line)
    if agree_d:
        print(f"  target agreement (llm==jev): {agree_n}/{agree_d} = {100*agree_n/agree_d:.1f}%")
    if "jev" in arms:
        # TypeSafe returns usage as input_tokens/output_tokens — there is no
        # total_tokens field; summing it directly yielded 0 (bug, fixed 2026-12-13).
        def _jev_tok(u):
            return u.get("total_tokens") or u.get("input_tokens", 0) + u.get("output_tokens", 0)
        jt = sum(_jev_tok(results[k]["jev"].get("usage", {})) for k in results if "jev" in results[k])
        print(f"  Jev total tokens: {jt}  (~${jt/1e6*JEV_COST_PER_MTOK:.4f})")
    if "llm" in arms:
        # usage captured via llm_usage list (dicts with prompt/completion tokens)
        pt = sum(u.get("prompt_tokens", u.get("input_tokens", 0)) for u in llm_usage)
        ct = sum(u.get("completion_tokens", u.get("output_tokens", 0)) for u in llm_usage)
        if pt or ct:
            print(f"  LLM tokens: prompt={pt} completion={ct} total={pt+ct}")
    print(f"\nwrote {csv_path}")

    # summary.md
    md = ["# Jev total test — matcher A/B on RODI qpair-derived gold", "",
          f"- derived pairs: {n} (mapped {mapped}, gold-in-ontology {onto_ok}, covered {covered})",
          f"- excluded qpairs: {len(excluded)} (link/path — FK naming unreliable)", ""]
    for a in arms:
        h, tot, ch, ctot = acc(a)
        lats = lat.get(a, [])
        md.append(f"## {a.upper()}")
        md.append(f"- accuracy: {h}/{tot}" + (f" (covered {ch}/{ctot})" if ctot else ""))
        if lats:
            md.append(f"- latency: p50={pct(lats,50):.2f}s p95={pct(lats,95):.2f}s mean={statistics.mean(lats):.2f}s")
        md.append("")
    (outdir / "summary.md").write_text("\n".join(md))
    print(f"wrote {outdir/'summary.md'}")


if __name__ == "__main__":
    main()