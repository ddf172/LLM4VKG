#!/usr/bin/env python3
"""jev_benchmark.py - LLM pipeline vs Jev-matcher pipeline (issue #13).

Two full runs of the retriever -> matcher -> namer pipeline over the
sigkdd_renamed tables, with the matcher backend as the ONLY variable:

  Arm A "llm" : retriever + LLM matcher  + LLM namer   (--llm)
  Arm B "jev" : retriever + Jev matcher  + LLM namer   (--jev --llm)

The namer is LLM-driven in both arms (Jev is a System One decision model
- typed answers out, no generation - so it cannot name anything). The
candidate lists are computed ONCE before both arms and shared, so both
arms see identical candidates and the retriever sits outside both arm
timers. Both arms record matcher and namer tokens separately.

Measured per arm:
  speed    matcher/namer per-call latency (p50/p95), end-to-end wall time
  tokens   prompt/completion tokens (Jev: input/output from its usage)
  cost     Jev only ($0.042/Mtok input, output free); gateway pricing for
           the LLM arm is not tracked here
  accuracy golden set (authors' examples + hand-picked pairs, fixed
           candidate lists) through both matchers, plus per-table
           agreement of label / target / final name across arms

Env:
  TYPESAFE_API_KEY     required (arm B matcher)
  LLM4VKG_API_BASE     default http://litellm:9999/v1 (grid gateway)
  LLM4VKG_MODEL        default deepseek-ovh-main
  LLM4VKG_API_KEY      optional; the grid gateway needs no key
  JEV_BENCH_EMBED_URL  default http://honcho-embed:7070/embed (TEI)
  JEV_BENCH_RETRIEVER  default bge-m3 (bge-m3 | standin)

Outputs: docs/results/issue13-benchmark.csv (per table, both arms) and
         docs/results/issue13-benchmark-golden.csv (golden accuracy).

Usage:
    # export TYPESAFE_API_KEY in your environment, then:
    python3 scripts/jev_benchmark.py
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_components as rc  # noqa: E402
from jev_test import GOLDEN_CASES  # noqa: E402

JEV_COST_PER_MTOK_IN = rc.JEV_COST_PER_MTOK  # single source: run_components
RESULTS_DIR = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "docs", "results")


# ===========================================================================
# retriever: the authors' actual model (BAAI/bge-m3) via the grid's TEI
# endpoint. Same find_top_k contract; deterministic stand-in as fallback.
# ===========================================================================

class TEIRetriever(rc.Retriever):
    """bge-m3 embeddings over HTTP (stdlib only), cosine top-k.

    Falls back to the deterministic stand-in (with one stderr warning) if
    the TEI endpoint is unreachable, so the benchmark always runs.
    """

    def __init__(self, embed_url: str | None = None,
                 model_name: str = "BAAI/bge-m3") -> None:
        super().__init__(model_name)
        self._embed_url = (embed_url or os.environ.get(
            "JEV_BENCH_EMBED_URL", "http://honcho-embed:7070/embed")
        ).rstrip("/")
        self._fallback = rc.Retriever()
        self._vecs: dict = {}
        self._dead = False

    def _embed(self, texts):
        # this TEI deployment caps batches at 8 inputs per request
        out = []
        for i in range(0, len(texts), 8):
            chunk = texts[i:i + 8]
            req = urllib.request.Request(
                self._embed_url,
                data=json.dumps({"inputs": chunk, "truncate": True}).encode(),
                headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    out.extend(json.loads(resp.read().decode()))
            except urllib.error.HTTPError as e:
                raise RuntimeError(f"HTTP {e.code}: "
                                   f"{e.read().decode()[:200]}") from e
        return out

    @staticmethod
    def _cos(a, b):
        dot = sum(x * y for x, y in zip(a, b))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
        return 0.0 if na == 0.0 or nb == 0.0 else dot / (na * nb)

    def find_top_k(self, query, candidates, k=5, with_scores=True):
        k = max(0, k)
        texts = [query] + list(candidates)
        missing = [t for t in dict.fromkeys(texts) if t not in self._vecs]
        if missing and not self._dead:
            try:
                for t, v in zip(missing, self._embed(missing)):
                    self._vecs[t] = v
            except (urllib.error.URLError, OSError, ValueError,
                    RuntimeError) as e:
                # URLError/OSError: endpoint down; ValueError: bad JSON;
                # RuntimeError: HTTP error wrapped with its body
                self._dead = True
                print(f"  [retriever] TEI endpoint unreachable ({e}); "
                      f"falling back to deterministic stand-in",
                      file=sys.stderr)
        if self._dead or any(t not in self._vecs for t in texts):
            return self._fallback.find_top_k(query, candidates, k=k,
                                             with_scores=with_scores)
        qv = self._vecs[query]
        scored = [(c, self._cos(qv, self._vecs[c])) for c in candidates]
        scored.sort(key=lambda p: p[1], reverse=True)
        scored = scored[:k]
        return scored if with_scores else [n for n, _ in scored]


# ===========================================================================
# LLM client with per-call token accounting
# ===========================================================================

def build_llm():
    """(llm callable, usage sink, model label) for the LLM-driven parts."""
    base = os.environ.get("LLM4VKG_API_BASE", "http://litellm:9999/v1")
    model = os.environ.get("LLM4VKG_MODEL", "deepseek-ovh-main")
    # the grid gateway needs no key; a real endpoint's key goes in the env
    key = os.environ.get("LLM4VKG_API_KEY") or "grid-no-key-needed"
    usage = []
    return rc.make_llm(base, key, model, usage_out=usage), usage, model


def usage_delta(usage, before):
    entries = usage[before:]
    return (sum(e.get("prompt_tokens", 0) or 0 for e in entries),
            sum(e.get("completion_tokens", 0) or 0 for e in entries))


# ===========================================================================
# one full matcher -> namer pass (candidates precomputed and shared)
# ===========================================================================

def run_arm(matcher, namer, top5_map, usage_sink=None, tables=None,
            repeats=1):
    """Returns (rows, wall_seconds). Matcher/namer errors are recorded per
    row and never abort the run - main()'s validity guard decides whether
    the run is publishable. usage_sink: token sink for the LLM calls of
    THIS arm (both arms pass one now, so token totals are comparable).
    top5_map: shared precomputed candidate lists {table: [names]} - the
    same lists for both arms, and the retriever ran outside both timers.
    repeats: matcher calls per table; per-table matcher_ms is the median
    across repeats and label_dist shows the label distribution (Jev is
    non-deterministic on ambiguous concepts). The namer runs once per
    table, on the first representative label."""
    tables = tables or rc.TABLES
    rows = []
    t_start = time.perf_counter()
    for table in tables:
        top5 = top5_map[table]
        row = {"table": table, "candidates": "|".join(top5),
               "label": "", "target": "", "name": "", "error": "",
               "backend": "", "matcher_ms": "", "namer_ms": "",
               "in_tok": 0, "out_tok": 0,
               "namer_in_tok": 0, "namer_out_tok": 0,
               "label_dist": "", "repeats": repeats}
        ms_samples, labels = [], []
        in_tok = out_tok = 0
        for _ in range(max(1, repeats)):
            before = len(usage_sink) if usage_sink is not None else 0
            t0 = time.perf_counter()
            m = None
            try:
                m = matcher.invoke({"source_concept": table,
                                    "target_concepts": top5})
                row["label"] = m.get("label", "")
                row["target"] = m.get("target_concept") or ""
                row["backend"] = m.get("backend") or "llm"
                u = m.get("usage")  # Jev arm: usage rides on the result
                if isinstance(u, dict):
                    in_tok += u.get("input_tokens", 0) or 0
                    out_tok += u.get("output_tokens", 0) or 0
            except Exception as e:
                row["error"] = f"matcher: {type(e).__name__}: {e}"[:200]
            ms_samples.append((time.perf_counter() - t0) * 1000)
            if usage_sink is not None:
                it, ot = usage_delta(usage_sink, before)
                in_tok += it
                out_tok += ot
            labels.append(row["label"])
            if row["backend"] == "jev-fallback":
                row["backend"] = "jev-fallback"  # any fallback taints the row
        row["matcher_ms"] = round(rc.pct(ms_samples, 50), 1)
        if repeats > 1:
            dist = {}
            for lb in labels:
                dist[lb] = dist.get(lb, 0) + 1
            row["label_dist"] = ",".join(f"{k}:{v}" for k, v in dist.items())
        row["in_tok"], row["out_tok"] = in_tok, out_tok
        # namer: mirrors main() - moderately -> name under the parent,
        # mismatched -> new class, highly -> "-" (use the parent directly)
        if row["label"] in ("moderately matching", "mismatched"):
            payload = {"source_DB_concept": table}
            if row["label"] == "moderately matching":
                payload["target_Ontology_concept"] = row["target"]
            before_n = len(usage_sink) if usage_sink is not None else 0
            t0 = time.perf_counter()
            try:
                row["name"] = namer.invoke(payload).get("name", "")
            except Exception as e:
                row["error"] = (row["error"] + f" | namer: "
                              f"{type(e).__name__}: {e}")[:200]
            row["namer_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            if usage_sink is not None:
                it, ot = usage_delta(usage_sink, before_n)
                row["namer_in_tok"], row["namer_out_tok"] = it, ot
        rows.append(row)
    return rows, time.perf_counter() - t_start


def run_golden(matchers):
    """matchers: [(arm, matcher)]. Fixed candidate lists, so this isolates
    the matcher backend from the retriever."""
    rows = []
    for source, targets, exp_label, exp_target in GOLDEN_CASES:
        row = {"source": source, "candidates": "|".join(targets),
               "expected_label": exp_label,
               "expected_target": exp_target or ""}
        for arm, matcher in matchers:
            t0 = time.perf_counter()
            try:
                r = matcher.invoke({"source_concept": source,
                                    "target_concepts": list(targets)})
                lab = r.get("label", "")
                tgt = r.get("target_concept") or ""
                backend = r.get("backend") or arm
                # audit finding 1: a degraded fallback must never count as
                # a live result for that arm
                ok = (lab == exp_label and tgt == (exp_target or "")
                      and backend != "jev-fallback")
            except Exception as e:
                lab, tgt, ok = f"ERROR: {type(e).__name__}"[:80], "", False
                backend = "error"
            row[f"{arm}_label"] = lab
            row[f"{arm}_target"] = tgt
            row[f"{arm}_backend"] = backend
            row[f"{arm}_ms"] = round((time.perf_counter() - t0) * 1000, 1)
            row[f"{arm}_ok"] = ok
        rows.append(row)
    return rows


def merge_rows(rows_a, rows_b):
    merged = []
    for a, b in zip(rows_a, rows_b):
        merged.append({
            "table": a["table"], "candidates": a["candidates"],
            "llm_label": a["label"], "llm_target": a["target"],
            "llm_name": a["name"] or "-", "llm_backend": a["backend"],
            "llm_matcher_ms": a["matcher_ms"], "llm_namer_ms": a["namer_ms"],
            "llm_matcher_in_tokens": a["in_tok"],
            "llm_matcher_out_tokens": a["out_tok"],
            "llm_namer_in_tokens": a["namer_in_tok"],
            "llm_namer_out_tokens": a["namer_out_tok"],
            "jev_label": b["label"], "jev_target": b["target"],
            "jev_name": b["name"] or "-", "jev_backend": b["backend"],
            "jev_matcher_ms": b["matcher_ms"], "jev_namer_ms": b["namer_ms"],
            "jev_in_tokens": b["in_tok"], "jev_out_tokens": b["out_tok"],
            "jev_namer_in_tokens": b["namer_in_tok"],
            "jev_namer_out_tokens": b["namer_out_tok"],
            "jev_cost_usd": round(b["in_tok"] / 1e6 * JEV_COST_PER_MTOK_IN, 6),
            "label_agree": a["label"] == b["label"],
            "target_agree": a["target"] == b["target"],
            "name_agree": (a["name"] or "-") == (b["name"] or "-"),
            "errors": " | ".join(e for e in (a["error"], b["error"]) if e),
        })
    return merged


def arm_stats(rows, wall):
    ms = [r["matcher_ms"] for r in rows if r["matcher_ms"] != ""]
    nms = [r["namer_ms"] for r in rows if r["namer_ms"] != ""]
    return {
        "matcher_p50": rc.pct(ms, 50), "matcher_p95": rc.pct(ms, 95),
        # namer p95 dropped (audit finding 6): ~2 calls per arm is far too
        # few for a tail estimate; p50 only
        "namer_p50": rc.pct(nms, 50),
        "wall": wall,
        "in_tok": sum(r["in_tok"] for r in rows),
        "out_tok": sum(r["out_tok"] for r in rows),
        "namer_in_tok": sum(r["namer_in_tok"] for r in rows),
        "namer_out_tok": sum(r["namer_out_tok"] for r in rows),
        "errors": sum(1 for r in rows if r["error"]),
    }


def write_csv(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="LLM pipeline vs Jev-matcher pipeline benchmark")
    ap.add_argument("--retriever", choices=["bge-m3", "standin"],
                    default=os.environ.get("JEV_BENCH_RETRIEVER", "bge-m3"),
                    help="bge-m3: the authors' model via TEI (auto-falls "
                         "back to the stand-in); standin: deterministic "
                         "n-gram stand-in only")
    ap.add_argument("--repeats", type=int, default=1,
                    help="matcher calls per table per arm (default 1). "
                         "Per-table matcher_ms becomes the median across "
                         "repeats and label_dist records the label "
                         "distribution - Jev is non-deterministic on "
                         "ambiguous concepts, so one run is not enough "
                         "for a stable claim (audit finding 6)")
    args = ap.parse_args()

    if not os.environ.get("TYPESAFE_API_KEY"):
        sys.exit("TYPESAFE_API_KEY is required (arm B matcher)")

    retriever = (TEIRetriever() if args.retriever == "bge-m3"
                 else rc.Retriever())
    ret_mode = "bge-m3 (TEI)" if args.retriever == "bge-m3" else "standin"
    llm_a, usage_a, model_a = build_llm()
    llm_b, usage_b, _ = build_llm()   # arm B namer tokens ARE tracked
    base = os.environ.get("LLM4VKG_API_BASE", "http://litellm:9999/v1")

    print("benchmark: LLM pipeline vs Jev-matcher pipeline (issue #13)")
    print(f"  arm A     : LLM matcher + LLM namer  ({model_a} @ {base})")
    print(f"  arm B     : Jev matcher + LLM namer  ({model_a} @ {base})")
    print(f"  retriever : {ret_mode} (shared by both arms)")
    print(f"  tables    : {len(rc.TABLES)}   repeats/arm: {args.repeats}")

    # --- shared candidates, computed ONCE before both arms --------------
    # (audit finding 2: re-calling the retriever per arm let a mid-run TEI
    # failure hand arm B a different candidate universe, and put embedding
    # latency inside one arm's timer but not the other's)
    print("\nprecomputing shared top-5 candidate lists (outside arm timers)")
    top5_map = {}
    for table in rc.TABLES:
        scored = retriever.find_top_k(table, rc.ONTOLOGY_CLASSES, k=5)
        top5_map[table] = [name for name, _ in scored]

    # --- 1/3 golden accuracy: both matchers, fixed candidate lists ------
    print("\n[1/3] GOLDEN ACCURACY (both matchers, fixed candidates)")
    print("-" * 70)
    jev_matcher = rc.JevMatcher(retriever=retriever)
    llm_matcher = rc.Matcher(retriever=retriever, llm=llm_a)
    golden_rows = run_golden([("llm", llm_matcher), ("jev", jev_matcher)])
    for row in golden_rows:
        print(f"  {row['source']:<16} vs {row['candidates']}")
        print(f"        expected: {row['expected_label']!r}"
              f" / {row['expected_target']!r}")
        print(f"        llm     : {row['llm_label']!r}"
              f" / {row['llm_target']!r}"
              f"  [{'OK' if row['llm_ok'] else 'FAIL'},"
              f" {row['llm_ms']:.0f} ms]")
        print(f"        jev     : {row['jev_label']!r}"
              f" / {row['jev_target']!r}"
              f"  [{'OK' if row['jev_ok'] else 'FAIL'},"
              f" {row['jev_ms']:.0f} ms]")
    llm_gold = sum(r["llm_ok"] for r in golden_rows)
    jev_gold = sum(r["jev_ok"] for r in golden_rows)
    print(f"\n  golden: llm {llm_gold}/{len(golden_rows)}"
          f"   jev {jev_gold}/{len(golden_rows)}")

    # --- 2/3 + 3/3 full pipeline runs ------------------------------------
    print("\n[2/3] ARM A - LLM matcher + LLM namer")
    print("-" * 70)
    rows_a, wall_a = run_arm(llm_matcher, rc.Namer(llm=llm_a), top5_map,
                             usage_sink=usage_a, repeats=args.repeats)
    for r in rows_a:
        print(f"  {r['table']:<28} {r['label']:<20}"
              f"/{str(r['target'] or '-'):<28} -> {r['name'] or '-':<16}"
              f"  {r['matcher_ms']:>8.0f} ms")

    print("\n[3/3] ARM B - Jev matcher + LLM namer")
    print("-" * 70)
    rows_b, wall_b = run_arm(jev_matcher, rc.Namer(llm=llm_b), top5_map,
                             usage_sink=usage_b, repeats=args.repeats)
    for r in rows_b:
        print(f"  {r['table']:<28} {r['label']:<20}"
              f"/{str(r['target'] or '-'):<28} -> {r['name'] or '-':<16}"
              f"  {r['matcher_ms']:>8.0f} ms")

    if args.retriever == "bge-m3" and getattr(retriever, "_dead", False):
        ret_mode += " -> FELL BACK to stand-in (TEI unreachable)"

    # --- validity guard (audit findings 1 + 12) --------------------------
    # A degraded backend (Jev heuristic fallback) or a per-row error means
    # the numbers are NOT live results: refuse to overwrite the committed
    # CSVs and exit non-zero. This also covers a missing/private network -
    # connection failures land as row errors and abort the write here.
    problems = []
    for row in golden_rows:
        for arm in ("llm", "jev"):
            if row.get(f"{arm}_backend") == "jev-fallback":
                problems.append(f"golden {row['source']}: {arm} ran on the "
                                f"heuristic fallback")
            if str(row.get(f"{arm}_label", "")).startswith("ERROR"):
                problems.append(f"golden {row['source']}: {arm} errored")
    for tag, rows in (("arm A", rows_a), ("arm B", rows_b)):
        for r in rows:
            if r["error"]:
                problems.append(f"{tag} {r['table']}: {r['error']}")
            if r["backend"] == "jev-fallback":
                problems.append(f"{tag} {r['table']}: Jev degraded to the "
                                f"heuristic fallback")
    if problems:
        print("\n" + "=" * 70)
        print(f"RUN INVALID - {len(problems)} problem(s); NO CSV WRITTEN:")
        for p in problems:
            print(f"  - {p}")
        return 1

    write_csv(os.path.join(RESULTS_DIR, "issue13-benchmark-golden.csv"),
              golden_rows)

    # --- summary ----------------------------------------------------------
    n = len(rows_a)
    la = sum(1 for a, b in zip(rows_a, rows_b) if a["label"] == b["label"])
    ta = sum(1 for a, b in zip(rows_a, rows_b) if a["target"] == b["target"])
    na = sum(1 for a, b in zip(rows_a, rows_b)
             if (a["name"] or "-") == (b["name"] or "-"))
    sa, sb = arm_stats(rows_a, wall_a), arm_stats(rows_b, wall_b)

    write_csv(os.path.join(RESULTS_DIR, "issue13-benchmark.csv"),
              merge_rows(rows_a, rows_b))

    print("\n" + "=" * 70)
    print("SUMMARY")
    print("=" * 70)
    print(f"  retriever       : {ret_mode}")
    print(f"  golden accuracy : llm {llm_gold}/{len(golden_rows)}"
          f"   jev {jev_gold}/{len(golden_rows)}")
    print(f"  agreement ({n} tables) : label {la}/{n}"
          f"   target {ta}/{n}   name {na}/{n}")
    print(f"  matcher speed   : llm p50 {sa['matcher_p50']:.0f} ms"
          f" / p95 {sa['matcher_p95']:.0f} ms"
          f"   jev p50 {sb['matcher_p50']:.0f} ms"
          f" / p95 {sb['matcher_p95']:.0f} ms")
    # namer p95 dropped (audit finding 6): ~2 calls per arm is far too few
    # for a tail estimate
    print(f"  namer speed     : llm p50 {sa['namer_p50']:.0f} ms"
          f"   jev p50 {sb['namer_p50']:.0f} ms")
    print(f"  end-to-end      : llm {wall_a:.1f} s   jev {wall_b:.1f} s")
    # tokens per component (audit finding 3): matcher and namer counted
    # SEPARATELY for both arms - never compare one arm's matcher tokens
    # against the other arm's matcher+namer total
    print(f"  matcher tokens  : llm {sa['in_tok']} in / {sa['out_tok']} out"
          f"   jev {sb['in_tok']} in / {sb['out_tok']} out")
    print(f"  namer tokens    : llm {sa['namer_in_tok']} in / {sa['namer_out_tok']} out"
          f"   jev {sb['namer_in_tok']} in / {sb['namer_out_tok']} out")
    print(f"  cost            : jev ${sb['in_tok'] / 1e6 * JEV_COST_PER_MTOK_IN:.6f}"
          f" (output tokens free);"
          f" llm n/a (gateway pricing not tracked)")
    if args.repeats > 1:
        print(f"  repeats         : {args.repeats} matcher calls per table"
              f" per arm; per-table matcher_ms is the median;"
              f" label stability in the CSV's label_dist column")
    diverged = [(a, b) for a, b in zip(rows_a, rows_b)
                if a["label"] != b["label"] or a["target"] != b["target"]]
    if diverged:
        print(f"\n  divergences ({len(diverged)}):")
        for a, b in diverged:
            print(f"    {a['table']:<28} llm: {a['label']}"
                  f"/{a['target'] or '-'}   jev: {b['label']}/{b['target'] or '-'}")
    errs = [(a["table"], a["error"]) for a in rows_a if a["error"]]
    errs += [(b["table"], b["error"]) for b in rows_b if b["error"]]
    if errs:
        print(f"\n  errors ({len(errs)}):")
        for t, e in errs:
            print(f"    {t}: {e}")
    print(f"\n  csv             : {RESULTS_DIR}/issue13-benchmark.csv")
    print(f"  csv             : {RESULTS_DIR}/issue13-benchmark-golden.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())