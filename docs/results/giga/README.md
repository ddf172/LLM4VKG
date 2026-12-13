# Giga test: full matcher pipeline on qpair-derived gold

Can a cheap decision model (Jev) replace the LLM in the LLM4VKG matcher? We compared two matcher backends on **46 pairs** automatically derived from [.qpair](../../../datasets/rodi/cmt_structured/queries/) (SQL + SPARQL) files in the CMT and SIGKDD datasets. The first backend is the **LLM** (`deepseek-ovh-main` via LiteLLM), the second is **[Jev](https://docs.typesafe.ai/)** (`jev-1.14.0`, TypeSafe System One typed decision model). Both arms received **the same lists of up to 50 BGE-M3 candidates**, frozen in [ddf172 experiment inputs](../../../experiments/ddf172/inputs/) — the retriever was not tested, only inherited.

Run (live calls, requires `TYPESAFE_API_KEY` and reachable LiteLLM):

```sh
python3 scripts/giga_test.py --arms llm,jev --topk 50
```

Unlike [ddf172 experiments](../../../experiments/ddf172/results/README.md), which replayed saved GPT responses, this test calls both models live — **results are non-deterministic and each run can shift a hit by a pair**.

## Scoring rules

The gold standard for each pair comes from its SPARQL: for class queries ([`class`](../../../scripts/giga_test.py#L104)) it is the `rdf:type` object (e.g., `:Author` → `Author`), for attribute queries it is the property predicate (e.g., `:name` → `name`). The source for the matcher is the table or column from SQL, extended by the discriminator column from the WHERE clause — so `Person` with `is_Author` and `Person` with `is_Reviewer` are two separate sources ([`derive_pairs`](../../../scripts/giga_test.py#L183)).

**The model gets 1 point when it points to exactly the gold name, and 0 points in every other case** — [case-insensitive comparison](../../../scripts/giga_test.py#L481-L482). (In [ddf172 test](../../../experiments/ddf172/results/README.md) the comparison was case-sensitive, so results of both tests are not directly comparable.)

If the gold answer was not among the 50 candidates, the pair is **uncovered** — the matcher had no way to pick it, and both arms lose it for the same reason.

## 1. Is the retriever the real ceiling?

**43/46 pairs (93.5%) had the gold answer among the candidates.** Three were uncovered, and these are the same three the retriever missed in ddf172 test:

| Query | Source | Gold | What LLM answered | What Jev answered |
| --- | --- | --- | --- | --- |
| [CMT Q28](../../../datasets/rodi/cmt_structured/queries/Q28.qpair) | `ProgramCommittee.label` | `label` | `name` | `name` |
| [CMT Q38](../../../datasets/rodi/cmt_structured/queries/Q38.qpair) | `Review.comment` | `comment` | `review` | `review` |
| [SIGKDD Q28](../../../datasets/rodi/sigkdd_renamed/queries/Q28.qpair) | `program_committees.label` | `label` | `Name` | rejected the pair |

Gold `label` and `comment` are `rdfs:label` / `rdfs:comment` annotations that BGE-M3 does not place on candidate lists. [Section 2 of ddf172 experiment](../../../experiments/ddf172/results/README.md#2-rozszerzenie-listy-o-rdfslabel-i-rdfscomment) showed that adding both annotations to lists raises the score from 140/143 to 143/143 — here the same three pairs fail at the same stage.

**12 pairs were excluded before the test**: 10 from the `link/path-*` category, where FK column names do not match SPARQL predicate names (e.g., `Review.writtenBy` vs `:writeReview`), and 2 (`Paper.TYPE` = 1 vs 2) with conflicting gold answers — one column distinguishes two different classes, and its name does not carry that information.

**Conclusion.** The bottleneck is the retriever, not the matcher. Three pairs lost their chance before the matcher started working, and both arms performed the same on them. The solution is known: extend candidate lists with RDFS annotations.

## 2. Can Jev replace the LLM matcher?

**LLM — 43/46; on covered 43/43.** GPT correctly solved every pair for which the correct answer was available at all.

**Jev — 42/46; on covered 42/43 (97.7%).** The single loss on a covered pair:

- **[CMT Q03](../../../datasets/rodi/cmt_structured/queries/Q03.qpair)** — source `Person.is_Co-author`, gold class `Co-author`. Jev [answered with property `hasCo-author` labeled "highly matching"](pairs.csv#L4). The column name suggests a property, so Jev chose the property instead of the class.

| Backend | Hits | All pairs | Only covered | p50 | p95 | Mean |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| **LLM** (`deepseek-ovh-main`) | **43/46** | 93.5% | **43/43** | 1.04 s | 7.24 s | 2.17 s |
| **Jev** (`jev-1.14.0`) | 42/46 | 91.3% | 42/43 | **0.33 s** | **0.39 s** | **0.33 s** |

**Response agreement of both arms: 44/46 (95.7%).** Three uncovered pairs lose both arms (section 1) plus Q03, where Jev confused class with property, and LLM did not.

Performance per category: **classes 25/25 (LLM) vs 24/25 (Jev), attributes 18/21 vs 18/21** — on attributes both arms are identical, the only difference is Q03.

**Conclusion.** Jev achieves 97.7% effectiveness on covered pairs with 3× shorter median and p95 ~18× shorter than LLM. One loss is a systematic, identifiable error (class vs property), not noise.

Jev's cost: ~25–45k tokens per run, i.e., **~$0.001–0.002** at the $0.042/MTOK price from [issue #13 report](../../../docs/results/issue13-jev-report.md). Note: the published run predates the [token counting fix](../../../scripts/giga_test.py#L532-L534) (TypeSafe returns `input_tokens`/`output_tokens`, not `total_tokens`), so the token count is an estimate, not a measurement. LLM consumed 45,182 tokens on the same test.

## Test limitations

- **46 pairs, single run, no repetitions.** The 1-pair difference between arms is within the variability of both models — [ddf172 used the same single-run caveat in section 5](../../../experiments/ddf172/results/README.md#5-statystyki-po-ukryciu-nazw-kolumn).
- **Gold does not always exist in the ontology** (`label` in Q28) — some qpairs point to answers outside matching targets, which is a qpair defect, not a matcher defect.
- **No PostgreSQL and no full pipeline.** The test covers only the matcher on frozen candidates; scaling to large tables and complex FKs remains unexamined.
- **Jev is typed** — it answers exclusively by choosing from a list, so it cannot invent a match outside the candidates and cannot explain its decision in words. This is a hard capability limit, not a bug.

## General conclusion

**On this test Jev is accurate enough (97.7% vs 100% on covered pairs), three times faster, and ~20× cheaper than the LLM, and the single loss is systematic and fixable** — adding RDFS annotations to candidate lists would simultaneously remove the 3 uncovered pairs from section 1.

**But 46 pairs is too few to swap the backend in production.** Before a decision, a test on the full 143-pair reference (like [ddf172 reference.csv](../../../experiments/ddf172/reference.csv)) and repetitions are needed to separate systematic differences from model variability. Without this, the LLM remains the default backend; Jev is suitable for scenarios where latency and cost weigh more than the difference of one pair.

---

[Each pair with both arms' answers](pairs.csv) · [Automatic summary](summary.md) · [Test script](../../../scripts/giga_test.py) · [ddf172 baseline experiment](../../../experiments/ddf172/results/README.md)