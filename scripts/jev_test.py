#!/usr/bin/env python3
"""jev_test.py - golden + comparative tests for the Jev matcher backend.

Issue #13 deliverable ("wykonac kilka testow"):

  Part 1  wiring check (offline). The both-flags composition (--jev
          --llm): the matcher is Jev - the LLM never reaches it - and
          the namer is LLM-driven. No network involved.

  Part 2  golden smoke test. The authors' three example pairs from
          prompt::pair_prediction are the spec, plus hand-picked pairs
          across the repo's schemas and a fallback-path check. Each case
          asserts the exact expected label/target.

  Part 3  comparative run. The sigkdd_renamed pipeline tables matched by
          both backends (deterministic heuristic vs Jev); agreement,
          latency and token usage go to
          docs/results/issue13-jev-comparison.csv.

For the full LLM-pipeline vs Jev-pipeline benchmark (accuracy + speed,
LLM-driven namer in both arms, real bge-m3 retriever) see
scripts/jev_benchmark.py.

Usage:
    # export TYPESAFE_API_KEY in your environment, then:
    python3 scripts/jev_test.py

Exit code 1 if any golden case fails (part 2 still runs).
"""
from __future__ import annotations

import csv
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import run_components as rc  # noqa: E402

JEV_COST_PER_MTOK_IN = rc.JEV_COST_PER_MTOK  # single source: run_components

# (source, candidates, expected_label, expected_target)
GOLDEN_CASES = [
    # the authors' verbatim examples from prompt::pair_prediction:
    # NOTE (audit finding 4): case 1 is a KNOWN PROMPT CONFLICT. LABEL_CRITERIA
    # defines "moderately matching" as "the target may be a sub-concept of the
    # source" - and Student IS a sub-concept of Person - yet the authors'
    # example expects "mismatched". Jev's instructions were tuned until these
    # cases passed (report section 2); the LLM prompt was not, so the LLM's
    # only golden miss follows the written criteria. Both arms agree on the
    # other six cases. See docs/results/issue13-benchmark-report.md.
    ("Person", ["Student", "Teacher"], "mismatched", None),
    ("Student", ["Person", "Teacher"], "moderately matching", "Person"),
    ("People", ["Person", "Employee"], "highly matching", "Person"),
    # hand-picked across the repo's schemas:
    ("table_person", ["Person", "Document"], "highly matching", "Person"),
    ("e_mails", ["Person", "Conference"], "mismatched", None),
    ("invoice_line", ["Artist", "Genre"], "mismatched", None),
    ("album", ["Album", "Artist"], "highly matching", "Album"),
]


def part0_wiring() -> int:
    """Offline check of the both-flags composition (--jev --llm):
    matcher on Jev, namer LLM-driven. No network involved."""
    print("[1/3] WIRING - both-flags composition (offline)")
    print("-" * 70)
    failures = 0
    seen = []

    def fake_llm(prompt):
        seen.append(prompt)
        return {"name": "LLM_NAMER_OK"}

    # exactly how main() wires --jev --llm, via the SAME build() main() uses
    # (audit finding 7: the old version re-built objects by hand and so could
    # not fail when main()'s wiring broke):
    _, matcher, namer = rc.build(jev=True, llm=fake_llm)

    ok = isinstance(matcher, rc.JevMatcher) and matcher._llm is None
    failures += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  matcher is Jev; no LLM wired into it")

    r = namer.invoke({"source_DB_concept": "student"})
    ok = r == {"name": "LLM_NAMER_OK"} and len(seen) == 1
    failures += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  namer is LLM-driven (got {r['name']!r})")

    # and the --llm-only wiring still gives an LLM matcher:
    _, m2, _ = rc.build(jev=False, llm=fake_llm)
    ok = m2._llm is fake_llm
    failures += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  --llm-only wiring keeps LLM matcher")
    return failures


def part1_golden(jev: rc.JevMatcher) -> int:
    print("[2/3] GOLDEN SMOKE TEST (authors' examples + hand-picked)")
    print("-" * 70)
    failures = 0
    for source, targets, exp_label, exp_target in GOLDEN_CASES:
        t0 = time.perf_counter()
        r = jev.invoke({"source_concept": source,
                        "target_concepts": list(targets)})
        ms = (time.perf_counter() - t0) * 1000
        ok = (r.get("backend") == "jev"          # audit finding 1: a degraded
              and r["label"] == exp_label        # fallback must never score
              and (r["target_concept"] or None) == (exp_target or None))
        failures += 0 if ok else 1
        print(f"  {'PASS' if ok else 'FAIL'}  {source:<16} vs {targets}")
        print(f"        expected: {exp_label!r} / {exp_target!r}")
        print(f"        got     : {r['label']!r} / {r['target_concept']!r}"
              f"  [{r.get('backend')}, {ms:.0f} ms]")
    # fallback path: unreachable endpoint must degrade, never break
    bad = rc.JevMatcher(api_url="http://127.0.0.1:9/systemone", timeout=2.0)
    r = bad.invoke({"source_concept": "authors",
                    "target_concepts": ["Author", "Paper"]})
    ok = r["backend"] == "jev-fallback" and r["label"] == "highly matching"
    failures += 0 if ok else 1
    print(f"  {'PASS' if ok else 'FAIL'}  fallback on unreachable API")
    print(f"        got: backend={r['backend']!r}, label={r['label']!r}")
    print(f"\n  golden: {len(GOLDEN_CASES) + 1 - failures}/"
          f"{len(GOLDEN_CASES) + 1} passed")
    return failures


def part2_compare(retriever: rc.Retriever, jev: rc.JevMatcher,
                  det: rc.Matcher, out_csv: str) -> None:
    print("\n[3/3] COMPARATIVE RUN - deterministic heuristic vs Jev")
    print("-" * 70)
    rows = []
    latencies = []
    for table in rc.TABLES:
        scored = retriever.find_top_k(table, rc.ONTOLOGY_CLASSES, k=5)
        top5 = [name for name, _ in scored]  # find_top_k -> (name, score) pairs
        payload = {"source_concept": table, "target_concepts": top5}
        d = det.invoke(dict(payload))
        t0 = time.perf_counter()
        j = jev.invoke(dict(payload))
        ms = (time.perf_counter() - t0) * 1000
        latencies.append(ms)
        usage = j.get("usage", {})
        in_tok = usage.get("input_tokens", 0)
        out_tok = usage.get("output_tokens", 0)
        cost = in_tok / 1e6 * JEV_COST_PER_MTOK_IN
        label_agree = d["label"] == j["label"]
        target_agree = (d["target_concept"] or None) == (j["target_concept"] or None)
        rows.append({
            "table": table,
            "candidates": "|".join(top5),
            "det_label": d["label"], "det_target": d["target_concept"] or "",
            "jev_label": j["label"], "jev_target": j["target_concept"] or "",
            "label_agree": label_agree, "target_agree": target_agree,
            "jev_backend": j.get("backend", ""),
            "jev_in_tokens": in_tok, "jev_out_tokens": out_tok,
            "jev_ms": round(ms, 1), "jev_cost_usd": round(cost, 6),
        })
        print(f"  {table:<28} det: {d['label']:<20}/{str(d['target_concept']):<28}"
              f" jev: {j['label']:<20}/{str(j['target_concept']):<28}"
              f" {'==' if label_agree and target_agree else '!='}"
              f"  {ms:6.0f} ms")

    os.makedirs(os.path.dirname(out_csv), exist_ok=True)
    with open(out_csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    n = len(rows)
    p50 = rc.pct(latencies, 50)   # ONE percentile formula (run_components)
    p95 = rc.pct(latencies, 95)
    tot_in = sum(r["jev_in_tokens"] for r in rows)
    tot_out = sum(r["jev_out_tokens"] for r in rows)
    agree = sum(r["label_agree"] for r in rows)
    print(f"\n  label agreement : {agree}/{n}")
    print(f"  latency         : p50 {p50:.0f} ms, p95 {p95:.0f} ms")
    print(f"  tokens          : {tot_in} in / {tot_out} out")
    print(f"  cost            : ${tot_in / 1e6 * JEV_COST_PER_MTOK_IN:.6f}"
          f"  ({tot_out} output tokens are free)")
    print(f"  csv             : {out_csv}")


def main() -> int:
    # part 0 is offline (audit finding 7): run it before the key check so a
    # missing key never hides a wiring regression
    failures = part0_wiring()
    if not os.environ.get("TYPESAFE_API_KEY"):
        sys.exit("TYPESAFE_API_KEY is required for parts 2-3")
    retriever = rc.Retriever()
    jev = rc.JevMatcher(retriever=retriever)
    det = rc.Matcher(retriever=retriever)
    failures += part1_golden(jev)
    out_csv = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "docs", "results",
        "issue13-jev-comparison.csv")
    part2_compare(retriever, jev, det, out_csv)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())