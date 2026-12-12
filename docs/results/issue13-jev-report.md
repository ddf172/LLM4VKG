# Issue #13 — Jev matcher: evaluation & comparative tests

**Scope.** Replace the classic LLM matcher in `scripts/run_components.py` with the
TypeSafe **Jev** (System One) API, then evaluate it against the deterministic
heuristic. Deadline 14.12.

**Hard constraint.** Jev returns *typed answers, not generated text* (no free-text
generation). The **Namer cannot move to Jev** — naming subclasses/properties is a
generation task. Only the Matcher is in scope. This is a capability limit of the
model, not a design choice.

---

## 1. What was built

- `JevMatcher(Matcher)` — subclass overriding `invoke()`, preserving the authors'
  contract `{"source_concept", "target_concepts"} -> {"label", "target_concept"}`.
- One `POST /v1/systemone` per source concept: `state` = source + retrieved top-5
  candidates; two parallel `Choice` questions — `match_label` (3 labels, criteria
  lifted from the authors' `prompt::pair_prediction`) and `target_concept`
  (candidates + a `None` option). The authors' three worked examples are carried
  into the `match_label` instructions verbatim.
- Model pinned to **`jev-1.14.0`** (not the moving `jev-latest` alias) so tuned
  confidence thresholds don't break silently on a release.
- Reuses `Matcher._coerce_result` — identical hallucination/consistency validation
  as the `--llm` path (unknown label → mismatched; target not in candidates →
  mismatched; label/target consistency).
- **Deterministic fallback:** any API failure (429 / timeout / auth / network)
  degrades to the heuristic with `backend="jev-fallback"`. The pipeline never breaks.
- New `--jev` flag alongside `--llm`; key read from `TYPESAFE_API_KEY` env only.
- `scripts/jev_test.py` — golden smoke test + comparative run → CSV.

Stdlib only (`urllib`); no new dependency.

---

## 2. Golden smoke test — 8/8 pass

Authors' three prompt examples plus hand-picked cases across the repo's schemas,
and a fallback check:

| source | candidates | expected | Jev got | |
|---|---|---|---|---|
| Person | Student, Teacher | mismatched / None | mismatched / None | ✅ |
| Student | Person, Teacher | moderately / Person | moderately / Person | ✅ |
| People | Person, Employee | highly / Person | highly / Person | ✅ |
| table_person | Person, Document | highly / Person | highly / Person | ✅ |
| e_mails | Person, Conference | mismatched / None | mismatched / None | ✅ |
| invoice_line | Artist, Genre | mismatched / None | mismatched / None | ✅ |
| album | Album, Artist | highly / Album | highly / Album | ✅ |
| *(unreachable API)* | — | `jev-fallback` | `jev-fallback` | ✅ |

The `Student → Person` case initially returned **highly** instead of moderately;
carrying the authors' example into the instructions fixed it. Lesson: Jev follows
the prompt's worked examples closely — the examples are load-bearing.

---

## 3. Comparative run — deterministic heuristic vs Jev

12 sigkdd tables, retriever top-5 each. Full data: `issue13-jev-comparison.csv`.

- **Label agreement: 9/12 (75%)**
- **Target agreement: 11/12 (92%)**
- **Latency: p50 291 ms, p95 328 ms** (single HTTP call per concept)
- **Tokens: 6 994 in / 1 517 out** for the whole run
- **Cost: $0.000294** (output tokens free; ~$0.042/Mtok input)

### The 3 disagreements

| table | heuristic | Jev | nature |
|---|---|---|---|
| author_papers | moderately / Author_of_paper | **highly** / Author_of_paper | same target, confidence differs |
| deadline_abstract_submiss | moderately / Deadline_Abstract_Submission | **highly** / Deadline_Abstract_Submission | same target, confidence differs |
| speaker_document | mismatched / None | highly / Speaker | **target differs** |

Two distinct failure modes, both worth understanding:

**(a) Calibration drift (author_papers, deadline_abstract_submiss).** Jev picks the
*same target* but is more confident (highly vs moderately). This is not cosmetic —
the Namer branches on the label: `moderately` → name a new subclass under the
parent; `highly` → use the parent directly. So the calibration difference changes
downstream behaviour. For a join table like `author_papers` that *is* the
`Author_of_paper` relation, Jev's "use it directly" is arguably more correct than
the heuristic's conservative "make a subclass" — but this is a team judgment call.

**(b) Non-determinism on ambiguous concepts (speaker_document).** Repeated calls on
the same input flip the answer: over 5 runs, `Document` ×2 and `Speaker` ×3, and in
an earlier full-pipeline run it landed on `mismatched/None`. Jev is a *sampling*
decision model, so borderline concepts are not stable run-to-run. Clear-cut concepts
(authors→Author, papers→Paper, …) are stable; genuinely ambiguous ones are not. The
deterministic heuristic, by contrast, is stable but conservative (it reports
`mismatched` when no lexical score clears the threshold).

---

## 4. Assessment

**Strengths.** Fast (~0.3 s/concept), essentially free (sub-milli-cent per run),
no API-key parsing fragility (typed answers, no JSON extraction), matches the
heuristic on 9/12 labels and 11/12 targets, and the deterministic fallback makes it
safe to run in production. The authors' examples transfer cleanly into the question
instructions.

**Weaknesses / risks.**
- **Non-determinism** on ambiguous concepts — a repeat run can change the target.
  If reproducibility matters for the thesis, freeze results or add a `Noul` screen
  + majority vote over repeated calls.
- **Calibration** differs from the heuristic on the high/moderate boundary, which
  propagates to the Namer. Needs a team decision on which confidence is "right".
- **Namer stays on `--llm`/deterministic** — Jev cannot do it.

**Recommendation.** Jev is a viable, cheap, fast matcher for the clear-cut cases and
a reasonable drop-in *with the fallback in place*. Before adopting it as the default
for the thesis pipeline: (1) decide the high/moderate policy, (2) decide whether
non-determinism is acceptable or needs a stability wrapper, (3) confirm the Namer
stays out of scope. None of these are blockers for issue #13 as written — the swap
is done and tested.

---

## 5. Reproduce

```bash
# First export TYPESAFE_API_KEY in your environment (30-day key, never commit):
python3 scripts/run_components.py --jev     # full pipeline, Jev matcher
python3 scripts/jev_test.py                 # golden + comparative -> CSV
```