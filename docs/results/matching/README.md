# Offline matcher experiments

## Summary

- **Value examples improved one of 16 column matches.** Across CMT and SIGKDD, column names alone ranked the correct ontology property first in 15/16 cases. Adding the coarse type from the column profile gave the same score. Adding example values raised it to 16/16 because the email addresses in SIGKDD’s `e_mails.value` identified the property `E-mail`.
- **Names were enough to retrieve all 21 reference classes.** Both the trigram baseline and the name retriever ranked the correct class first for every evaluated table. The deterministic matcher chose direct reuse for 20/21 and proposed a subclass for `author_paper_students`.
- **Starting from an empty ontology produced a readable Turtle graph for all four databases.** Generated class labels exactly matched 4/7 reference names in CMT and 8/14 in SIGKDD. For Northwind and Chinook, only structural checks were possible because the project has no reference ontology for either database.

These results cover simple, positive RODI correspondences and local deterministic methods. The Jev versus LLM comparison remains open.

## Reproducing the run

Run `uv run python scripts/evaluate_matching.py` from the repository root with the four exports in `out/preprocessed/`. The script writes the predictions, score counts, empty-start statistics and four Turtle ontologies into this directory. The recorded run used RDFLib 7.6.0.

## Reference cases and metrics

The evaluation extracts unconditional single-table counts paired with a single RDF type, and single-column projections paired with a single literal predicate, from the two RODI scenarios. It deduplicates identical source–target pairs and retains query IDs in `predictions.csv`. The reference covers 21 tables and 16 columns. It excludes joins and filtered queries and contains only positive correspondences. Scores measure accuracy on this subset. They do not measure false positives on unmatched elements or end-to-end SPARQL answer equivalence.

## Matching against the supplied ontology

| Correct first choice | CMT | SIGKDD |
| --- | ---: | ---: |
| Class, name retriever | 7/7 | 14/14 |
| Class, deterministic matcher accepting highly matching decisions | 7/7 | 13/14 |
| Property, trigram baseline | 7/7 | 8/9 |
| Property, name retriever | 7/7 | 8/9 |
| Property, name + value examples | 7/7 | 9/9 |
| Property, name + profile type | 7/7 | 8/9 |
| Property, name + both | 7/7 | 9/9 |

The trigram baseline adapts the character n-gram comparison investigated by Parciak et al. to a top-one ranking using Jaccard similarity between sets of lowercase character trigrams. The local matcher uses the project's deterministic adaptation of Xiao et al.'s retrieve-then-match pipeline. Its score counts only direct reuse of the reference class. For SIGKDD's `author_paper_students` it selected the moderate-match branch. [Parciak et al.](https://www.vldb.org/workshops/2024/proceedings/TaDA/TaDA.8.pdf) · [Xiao et al.](https://doi.org/10.24963/ijcai.2025/525)

The property experiment ranks all named datatype properties plus the standard label and comment properties. The baseline uses only the column name. The examples variant detects consistent email, URL, date or number formats across the available nonempty examples. The profile variant reads the type-specific statistics block for columns with observed values and infers text, number or date. Each matching hint adds 0.25 to the lexical similarity score. Candidate hints come from property names and RDF ranges. The combined variant uses the union of hints. Ties are resolved by ascending IRI. Profile tags are a coarse summary of type information. The experiment does not test the independent value of cardinalities, frequency distributions or adding SQL types to the baseline.

One column explains the entire difference. For SIGKDD Q23, the name `value` in `e_mails` was ranked against the candidate properties without using the table name. Its examples identify email addresses and move `E-mail` to first place. A string profile alone leaves `City_of_conference` first. The format rules are hand-coded and the sample is small, so this is a demonstration of the mechanism, not a held-out estimate of improvement.

## Empty ontology

The script starts each graph empty, asks the deterministic namer for one class label per table, creates a datatype property for each non-FK column and creates an object property pointing to the referenced table for each FK column. Source-based IRIs keep entities distinct. The graph is serialized and parsed back, and the script checks triple equality and FK targets. This is a structural baseline for ontology bootstrapping. Join tables become classes. There is no instance mapping or semantic consistency reasoning.

| Dataset | Classes | Object properties | Datatype properties | Duplicate class labels | Exact reference class labels |
| --- | ---: | ---: | ---: | ---: | ---: |
| CMT | 32 | 52 | 33 | 0 | 4/7 |
| SIGKDD | 58 | 64 | 29 | 0 | 8/14 |
| Northwind | 14 | 13 | 79 | 0 | — |
| Chinook | 11 | 11 | 53 | 0 | — |

Exact-label agreement compares generated labels with the local names of the RODI reference classes only after generation. It is sensitive to capitalization and underscores. Northwind and Chinook have no reference ontology in the checkout.

## Scope of the run

All predictions are deterministic local results. No Jev or hosted LLM was invoked. Comparing those models requires an accessible model endpoint and a fixed model version for each arm. The published models and their full evaluation protocols were not reproduced.
