# Issue #13 — LLM pipeline vs Jev-matcher pipeline: benchmark report

Date: 2026-12-12. Runner: `scripts/jev_benchmark.py` (this branch).
Data: `docs/results/issue13-benchmark.csv`, `docs/results/issue13-benchmark-golden.csv`.

## Setup

Two full passes of the retriever → matcher → namer pipeline over the 12
sigkdd_renamed tables, with the matcher backend as the only variable:

| arm | matcher | namer |
|---|---|---|
| A `llm` | LLM (`deepseek-ovh-main` via the grid's OpenAI-compatible gateway) | LLM |
| B `jev` | Jev `jev-1.14.0` (TypeSafe System One, pinned) | LLM |

Retriever: the authors' actual model, BAAI/bge-m3, served by the grid's
TEI endpoint — one shared instance, so both arms see identical candidates.
(If TEI is unreachable the runner falls back to the deterministic n-gram
stand-in and says so; this run used real bge-m3.)

### Why the namer is not on Jev

Jev is a System One decision model: typed answers (Choice/Score/Noul/Box)
out, no free-text generation. It structurally cannot produce variable
names, so the namer stays LLM-driven in both arms. The `--jev --llm`
composition (Jev matcher + LLM namer) is verified offline by
`scripts/jev_test.py` part 0 (wiring check).

The retriever is likewise not an LLM component in the authors' design —
it is embedding cosine similarity (bge-m3). It is shared across arms, so
it cannot confound the comparison.

## Results

### Golden accuracy (fixed candidate lists; isolates the matcher)

Authors' three spec examples from `prompt::pair_prediction` plus
hand-picked pairs across the repo schemas:

- **Jev: 7/7** — exact label and target on every case.
- **LLM: 6/7** — misses the authors' own spec example
  `Person` vs `[Student, Teacher]` (expected `mismatched`/None, LLM
  answered `moderately matching`/`Student`). This case is a known
  conflict in the authors' prompt, not a clean error: the prompt
  carries both a worked example (`Person`/`Student` → `mismatched`)
  and a label definition under which "moderately matching" explicitly
  allows the target to be a sub-concept of the source (`Student` ⊂
  `Person`). The LLM followed the written definition; Jev followed
  the worked example, which is carried verbatim into its instructions
  ([Jev report §1–2](issue13-jev-report.md)). Both arms agree on the
  other six cases.

### Full pipeline (12 tables, shared bge-m3 retriever)

| metric | arm A (LLM matcher) | arm B (Jev matcher) |
|---|---|---|
| agreement across arms: label / target / name | 11/12 / 11/12 / 12/12 | (same) |
| matcher latency p50 / p95 | 2081 / 4046 ms | 275 / 306 ms |
| namer latency p50 / p95 | 873 / 1640 ms | 429 / 3332 ms |
| end-to-end | 37.5 s | 7.1 s |
| tokens in / out | 4650 / 7654 | 6984 / 1510 |
| cost | n/a (gateway pricing not tracked) | $0.000293 per run |

- The single divergence: `speaker_document` — LLM: `moderately
  matching`/`Document`, Jev: `mismatched`/None. Both arms still named it
  `SpeakerDocument` via the namer. Jev has been non-deterministic on
  this concept across runs (earlier runs: `highly matching`/`Speaker`).
- Namer latency differs between arms only by gateway variance — the
  namer is the same LLM in both.
- The LLM arm's output tokens are dominated by reasoning tokens
  (deepseek-ovh-main is a reasoning model); one `e_mails` matcher call
  took 13.3 s. This is honest measurement, not a defect.
- Jev input tokens exceed the LLM arm's (6984 vs 4650) — Jev's state
  carries the full label definitions and choice instructions with
  every call (candidate descriptions are sent as `None`, see `_ask` in
  `scripts/run_components.py`); at $0.042/Mtok input with free output
  this is still fractions of a cent per full run. The two totals are
  not strictly comparable: at the time of this run arm B's count
  covered the Jev matcher only, while arm A's included the namer
  calls — the harness now accounts tokens symmetrically.

**Speed: Jev is ~7.6× faster per matcher call (p50) and the whole
pipeline finishes 5.3× faster end-to-end.**

## Limitations

- The repo has no external gold mapping (the `*.qpair` files belong to a
  different task). The accuracy ceiling is therefore the golden set plus
  cross-arm agreement; every divergence is listed above and in the CSVs.
- Single run per arm. The LLM arm uses `deepseek-ovh-main`, not the
  authors' `gpt_4o`; re-point with `LLM4VKG_API_BASE` / `LLM4VKG_MODEL` /
  `LLM4VKG_API_KEY` env vars to reproduce the paper's setup.
- This TEI deployment caps embed batches at 8 inputs per request; the
  runner chunks accordingly.

## Reproduce

```bash
export TYPESAFE_API_KEY=...            # required
# optional overrides:
# export LLM4VKG_API_BASE=http://litellm:9999/v1
# export LLM4VKG_MODEL=deepseek-ovh-main
python3 scripts/jev_benchmark.py
```