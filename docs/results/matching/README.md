# Matcher experiments

## 1. Do value examples and profiles improve schema matching?

We ranked properties for the same 16 RODI column correspondences in CMT and SIGKDD. The schema baseline uses column and table names, ontology domains, and a SQL date-type signal. The other arms add value-format hints, coarse types from column profiles, or both. The candidate pool and tie-breaking are shared.

| Variant | CMT | SIGKDD | Total correct at rank 1 |
| --- | ---: | ---: | ---: |
| Column name only | 7/7 | 8/9 | 15/16 |
| Schema baseline | 7/7 | 9/9 | 16/16 |
| Schema + examples | 7/7 | 9/9 | 16/16 |
| Schema + profile type | 7/7 | 9/9 | 16/16 |
| Schema + both | 7/7 | 9/9 | 16/16 |

**Conclusion.** The schema baseline already recovered SIGKDD's e_mails.value → E-mail. The additions yielded zero additional correct matches on this subset. The sample contains only simple positive matches and the profile arm tests coarse types, leaving the effect of richer statistics and harder cases open.

## 2. Which schema signal accounts for the gain?

We added table-name context, ontology domain similarity and the SQL date-type signal separately to column-name similarity. Table context alone scored **16/16**. Domain similarity and the date-type signal each scored **15/16**.

**Conclusion.** Table context accounts for the baseline gain on this set. It recovered SIGKDD's `e_mails.value → E-mail` using schema metadata. [Scores](scores.csv)

## 3. How sensitive is the ranking to the number of examples?

We drew up to 1, 3 or 10 values per column from the existing exports, without replacement, using ten fixed seeds and nested samples. Every size scored **160/160** across the 16 columns and ten draws per column. The schema-only baseline also ranked all 16 correctly.

**Conclusion.** Changing sample size or selection produced no rank-one changes in this run. The repeated draws cover the same columns and draw from the exported values, so they give no estimate of the benefit on harder columns or with fresh database samples. [Scores](scores.csv) · [Per-seed predictions](predictions.csv)

## 4. Can a score margin prevent incorrect matches?

We scored each column with the full candidate list and again with its reference property withheld. The ranker abstained when the gap between its first and second scores fell below a fixed threshold. Withholding one candidate is a synthetic stress test of candidate availability.

| Input and minimum gap | Correct matches accepted with target available | Cases rejected with target withheld |
| --- | ---: | ---: |
| Schema, 0.00 | 16/16 | 0/16 |
| Schema, 0.05 | 16/16 | 9/16 |
| Schema, 0.10 | 15/16 | 10/16 |
| Schema + examples, 0.10 | 16/16 | 10/16 |
| Schema + profile type, 0.10 | 15/16 | 10/16 |
| Schema + both, 0.10 | 16/16 | 10/16 |

**What happened.** The schema-only variant ranked `E-mail` first for `e_mails.value`. It abstained because the lead over the second candidate was 0.082 and acceptance required at least 0.10. Adding example email addresses widened the lead enough to accept the same correct property.

**Conclusion.** Examples helped accept one correct match. In the separate test where we removed the correct property, the schema-only and examples variants each accepted a wrong substitute in 6 of 16 cases at the same threshold. The examples therefore left the error count unchanged in that simulated missing-target test. [Per-case decisions at all three thresholds](rejection.csv)

## 5. What can we generate from an empty ontology?

The deterministic namer and PK/FK-based construction produced four Turtle graphs. All passed round-trip parsing and FK target checks. Exact generated class labels matched 4/7 CMT references and 8/14 SIGKDD references.

| Database and SQL table | Generated output | Semantic observation |
| --- | --- | --- |
| CMT · `Paper` | `Paper` with `title` and a `hasAuthor` link to `Person` | The title and author link fit the meaning of a paper. |
| SIGKDD · `author_papers` | `AuthorPaper` with an `id` link to `Author` | The label suggests an author–paper association. The generated class only links to an author. |
| Northwind · `order_details` | `OrderDetail` links to `Order` and `Product` and carries quantity, unit price, and discount | The attributes support modeling an order line as its own class. |
| Chinook · `playlist_track` | `PlaylistTrack` links to `Playlist` and `Track` and has no literal attributes | A direct playlist-to-track relationship could express the same membership. |

**Conclusion.** The generator creates structurally readable graphs. These examples show where the table-to-class rule fits the domain and where a generated label or modeling choice needs review. [Full review for all four databases](empty_review.md)

## 6. Do the additions improve the original LLM4VKG query F1?

**Status: pending original pipeline runs.** Xiao et al. align generated vocabularies with LogMap and compare SQL answer sets against SPARQL answers from Ontop. The local experiments above measure component behavior. [LLM4VKG, Sections 5–6](https://ijcai.org/proceedings/2025/0525.pdf)

Run the original implementation on CMT and SIGKDD with four arms: unchanged baseline, examples only, profiles only, and both. Keep the upstream revision, model versions, retriever, prompt instructions, mapping patterns, dataset, and LogMap/Ontop settings fixed. Record them with the outputs. Change only the context supplied to the matcher and carry its decisions through mapping generation. Run the same full query suite against each aligned VKG. Compare paired per-query F1 and scenario mean F1 against the rerun baseline. Compare to the published values only after checking scenario and scoring parity.

The checkout has local stand-ins and preprocessed inputs. The upstream baseline and modified Ontop runs still require the original runtime, model access and generated mappings. No query-F1 improvement has been measured.

### Reproduce

- Local results can be regenerated with `uv run python scripts/evaluate_matching.py`. See [scores](scores.csv), [predictions](predictions.csv), [rejection decisions](rejection.csv), and [empty-start checks](empty.csv).
- Query scoring: run `uv run python scripts/score_rodi.py cmt_structured <answer-dir>` and repeat for `sigkdd_renamed`. Supply full dumps of query answers in `sql.json`, `baseline.json`, `examples.json`, `profiles.json`, and `both.json`. Each object maps every qpair stem to projected rows in query order, e.g. `{"Q01":[["774"]]}`. Normalize equivalent SQL/SPARQL literals consistently before export. An empty array means a successful query with zero rows. Resolve execution failures before scoring. The scorer removes duplicate rows, assigns F1 = 1 to two empty answer sets, and writes per-query F1 and paired deltas. Verify these conventions against the original evaluator before comparing absolute values to the publication.
