# Jev total test: full matcher pipeline on qpair-derived gold

Can a cheap decision model (Jev) replace the LLM in the LLM4VKG matcher? We compared two matcher backends on **46 pairs** automatically derived from [.qpair](../../../datasets/rodi/cmt_structured/queries/) (SQL + SPARQL) files in the CMT and SIGKDD datasets. The first backend is the **LLM** (test used `DeepSeek-v4.1-Flash-1017` on OVH Cloud inference endpoint via local LiteLLM gateway), the second is **[Jev](https://docs.typesafe.ai/)** (`jev-1.14.0`, TypeSafe System One typed decision model). Both arms received **the same lists of up to 50 BGE-M3 candidates**, frozen in [ddf172 experiment inputs](../../../experiments/ddf172/inputs/) — the retriever was not tested, only inherited.

Run (live calls, requires `TYPESAFE_API_KEY` and a reachable LiteLLM gateway):

```sh
python3 scripts/jev_test_v2.py --arms llm,jev --topk 50
```

Unlike [ddf172 experiments](../../../experiments/ddf172/results/README.md), which replayed saved GPT responses, this test calls both models live — **results are non-deterministic and each run can shift a hit by a pair** (this happened, see section 2).

## Scoring rules

The gold standard for each pair comes from its SPARQL: for class queries ([`class`](../../../scripts/jev_test_v2.py#L104)) it is the `rdf:type` object (e.g., `:Author` → `Author`), for attribute queries it is the property predicate (e.g., `:name` → `name`). The source for the matcher is the table or column from SQL, extended by the discriminator column from the WHERE clause — so `Person` with `is_Author` and `Person` with `is_Reviewer` are two separate sources ([`derive_pairs`](../../../scripts/jev_test_v2.py#L183)).

**The model gets 1 point when it points to exactly the gold name, and 0 points in every other case** — [case-insensitive comparison](../../../scripts/jev_test_v2.py#L481-L482). (In [ddf172 test](../../../experiments/ddf172/results/README.md) the comparison was case-sensitive, so results of both tests are not directly comparable.)

If the gold answer was not among the 50 candidates, the pair is **uncovered** — the matcher had no way to pick it, and both arms lose it for the same reason.

## 1. Is the retriever the real ceiling?

**43/46 pairs (93.5%) had the gold answer among the candidates.** Three were uncovered, and these are the same three the retriever missed in ddf172 test:

| Query | Source | Gold | What LLM answered | What Jev answered |
| --- | --- | --- | --- | --- |
| [CMT Q28](../../../datasets/rodi/cmt_structured/queries/Q28.qpair) | `ProgramCommittee.label` | `label` | `name` | rejected the pair |
| [CMT Q38](../../../datasets/rodi/cmt_structured/queries/Q38.qpair) | `Review.comment` | `comment` | `review` | `review` |
| [SIGKDD Q28](../../../datasets/rodi/sigkdd_renamed/queries/Q28.qpair) | `program_committees.label` | `label` | `Name` | rejected the pair |

Gold `label` and `comment` are `rdfs:label` / `rdfs:comment` annotations that BGE-M3 does not place on candidate lists. [Section 2 of ddf172 experiment](../../../experiments/ddf172/results/README.md#2-rozszerzenie-listy-o-rdfslabel-i-rdfscomment) showed that adding both annotations to lists raises the score from 140/143 to 143/143 — here the same three pairs fail at the same stage.

**12 pairs were excluded before the test**: 10 from the `link/path-*` category, where FK column names do not match SPARQL predicate names (e.g., `Review.writtenBy` vs `:writeReview`), and 2 (`Paper.TYPE` = 1 vs 2) with conflicting gold answers — one column distinguishes two different classes, and its name does not carry that information.

**Conclusion.** The bottleneck is the retriever, not the matcher. Three pairs lost their chance before the matcher started working — Jev rejected two of the three outright, and on the third both arms picked `review`. The solution is known: extend candidate lists with RDFS annotations.

## 2. Can Jev replace the LLM matcher?

**Both backends scored 42/46 (91.3%); on covered pairs 42/43 (97.7%) each.** The single loss on a covered pair is shared by both arms:

- **[CMT Q03](../../../datasets/rodi/cmt_structured/queries/Q03.qpair)** — source `Person.is_Co-author`, gold class `Co-author`. Both arms answered with property `hasCo-author` labeled "highly matching" ([pairs.csv#L4](pairs.csv#L4)). The column name suggests a property, so both confused the class with the property. In the previous run only Jev made this mistake (the LLM answered `Co-author`) — the error is systematic, but the LLM's hit on this pair was not stable across runs.

| Backend | Hits | All pairs | Only covered | p50 | p95 | Mean |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **LLM** (`DeepSeek-v4.1-Flash-1017-v4.1-Flash-1017`) | 42/46 | 91.3% | 42/43 (97.7%) | 0.91 s | 6.94 s | 1.75 s |
| **Jev** (`jev-1.14.0`) | 42/46 | 91.3% | 42/43 (97.7%) | **0.30 s** | **0.35 s** | **0.30 s** |

**Response agreement of both arms: 44/46 on target (95.7%), 42/46 on target and label.** The differences: the two Q28 pairs, where the LLM picked `name`/`Name` and Jev rejected — both lose either way, since the gold was not among the candidates — and CMT Q38, where both arms picked `review` but labeled the confidence differently (moderately vs highly).

Performance per category: **classes 24/25 vs 24/25, attributes 18/21 vs 18/21** — identical. The 46 pairs reduce to **43 unique matcher decisions** (three pairs share their source); at decision level both arms scored **39/43 (39/40 covered)** — again identical.

**Conclusion.** On this run the two backends are equal in accuracy — same hits, same misses — while Jev is ~3× faster on median latency (0.30 s vs 0.91 s) with ~20× lower p95. The single covered-pair loss is shared and identifiable (class vs property), not a Jev-specific defect.

Jev's cost, measured on this run: the 43 matcher calls consumed **58,099 tokens in total** (40,948 input + 17,151 output) — the input-side cost is ≈ **$0.0017** at the $0.042/MTOK price from the [issue #13 report](../../../docs/results/issue13-jev-report.md); output tokens are free. The LLM consumed 37,252 tokens (20,602 prompt + 16,650 completion) on the same test; the gateway pricing is not tracked in the repo, so no cost ratio is claimed. Every row of [pairs.csv](pairs.csv) carries its backend (`llm`/`jev`) and Jev token counts, so liveness is verifiable per pair — no fallback answers are mixed in. Note that the three duplicate qpairs share their matcher call, so summing the per-row token columns (43,341 in / 18,023 out) slightly overcounts relative to the per-call totals.

## Test limitations

- **46 pairs, one run per arm, no repetitions.** Two runs were performed and one hit moved between them (Q03 above) — within the variability both models show; [ddf172 used the same single-run caveat in section 5](../../../experiments/ddf172/results/README.md#5-statystyki-po-ukryciu-nazw-kolumn).
- **Gold does not always exist in the ontology** (`label` in Q28) — some qpairs point to answers outside matching targets, which is a qpair defect, not a matcher defect.
- **No PostgreSQL and no full pipeline.** The test covers only the matcher on frozen candidates; scaling to large tables and complex FKs remains unexamined.
- **Jev is typed** — it answers exclusively by choosing from a list, so it cannot invent a match outside the candidates and cannot explain its decision in words. This is a hard capability limit, not a bug.

## General conclusion

**On this test Jev matches the LLM exactly (42/46, identical misses), is ~3× faster on median latency, and costs fractions of a cent per run** — and extending candidate lists with RDFS annotations would remove the three uncovered pairs of section 1 for both arms at once.

**But 46 pairs is too few to swap the backend in production.** Before a decision, a test on the full 143-pair reference (like [ddf172 reference.csv](../../../experiments/ddf172/reference.csv)) and repetitions are needed to separate systematic differences from model variability. Without this, the LLM remains the default backend; Jev is suitable for scenarios where latency and cost weigh more than the difference of one pair.

---

[Each pair with both arms' answers](pairs.csv) · [Automatic summary](summary.md) · [Test script](../../../scripts/jev_test_v2.py) · [ddf172 baseline experiment](../../../experiments/ddf172/results/README.md)
