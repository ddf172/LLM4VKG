"""Offline regression tests for candidate lists, cached answers and scoring."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from rdflib import Graph, Namespace, RDFS

if __package__:
    from . import benchmark_matcher as bench, codex_plus, paper_matchers as papers
    from .prepare_matcher import OUT, RESULTS, SOURCES, paths
else:
    import benchmark_matcher as bench
    import codex_plus
    import paper_matchers as papers
    from prepare_matcher import OUT, RESULTS, SOURCES, paths
from evaluate_matching import references


class MatcherTest(unittest.TestCase):
    def test_rodi_reference_matches_query_files(self):
        for dataset in bench.RODI:
            ttl = paths(dataset)[1]
            graph = Graph().parse(ttl)
            pairs = references(ttl.parent, Namespace(dict(graph.namespaces())[""]))
            expected = {(t + "." + c if c else t, iri, "|".join(ids))
                        for (_, t, c, iri), ids in pairs.items()}
            _, refs = bench.inputs(dataset)
            self.assertEqual(expected, {(k, r["target_iri"], r["evidence"]) for k, r in refs.items()})

    def test_frozen_sources_and_coverage(self):
        with (RESULTS / "postgres_parity.csv").open() as stream:
            parity = {r["dataset"]: r for r in csv.DictReader(stream)}
        for dataset in SOURCES:
            frozen = json.loads((OUT / "inputs" / f"{dataset}.json").read_text())
            self.assertEqual(len(frozen["rows"]), int(parity[dataset]["identical_matcher_inputs"]))
            cases, refs = bench.inputs(dataset)
            extra, _ = bench.inputs(dataset, "annotations")
            for key, (_, ranked) in cases.items():
                self.assertLessEqual(len(ranked), 50)
                self.assertEqual(extra[key][1][:len(ranked)], ranked)
                self.assertIn(refs[key]["target_iri"], extra[key][1])
                self.assertNotIn(str(RDFS.label), ranked)
                self.assertNotIn(str(RDFS.comment), ranked)

    def test_masking_removes_order_and_column_name_but_preserves_type(self):
        cases, _ = bench.inputs("cmt_structured", "masked")
        text = cases["Conference.date"][0]
        self.assertIn("[date]", text)
        self.assertEqual(text.count("[date]"), 1)
        self.assertEqual(len({tuple(iris) for _, iris in cases.values()}), 1)
        self.assertNotIn("Person.email", bench.batch("cmt_structured", cases, "masked_both")[0])

    def test_stats_control_uses_same_pool_and_keeps_profiles_aligned(self):
        for dataset in SOURCES:
            ordinary, _ = bench.inputs(dataset, "masked")
            shuffled, _ = bench.inputs(dataset, "masked_shuffled")
            with_stats, _ = bench.inputs(dataset, "masked_shuffled_stats")
            self.assertNotEqual(list(ordinary), list(shuffled))
            self.assertEqual(list(shuffled.items()), list(with_stats.items()))
            pool = sorted(bench.property_pool(dataset) | {str(RDFS.label), str(RDFS.comment)})
            self.assertTrue(all(iris == pool for _, iris in shuffled.values()))
            stats = bench.masked_hints(dataset, shuffled, "masked_shuffled_stats")
            payload = json.loads(paths(dataset)[0].read_text())
            for i, key in enumerate(shuffled, start=1):
                table, col = key.split(".")
                profile = payload["profiles"][table]["columns"][col]
                self.assertEqual(stats[f"q{i}"], {k: v for k, v in profile.items()
                                                   if k not in ("examples", "top_values")})

    def test_strict_predictions_and_same_name_collision(self):
        cases = {"T": ("T", ["a#Review", "b#Review"])}
        answers = {"q1": {"target_concept": "Review", "label": "highly matching"}}
        self.assertEqual(bench.decode(answers, cases)["T"][0], "b#Review")
        answers["q1"]["target_concept"] = "OutOfPool"
        with self.assertRaises(ValueError):
            bench.decode(answers, cases)
        with self.assertRaises(ValueError):
            bench.reverse_decode({"Review": ["s2"]}, cases)

    def test_vote_and_missing_candidates(self):
        self.assertEqual(papers.majority(["yes", "no", "unknown"]), "unknown")
        self.assertEqual(papers.majority(["no", "yes", "yes"]), "yes")
        metrics = papers.measure("sample", "test", {("a","A")}, {("a","A"), ("b","B")})
        self.assertEqual((metrics["precision"], metrics["recall"], metrics["f1"]), (1, .5, .6667))

    def test_cache_and_quota_fail_closed(self):
        with TemporaryDirectory() as folder, patch.object(codex_plus, "classify", return_value=({}, {})) as call:
            path = Path(folder) / "batch.json"
            self.assertIsNone(codex_plus.cached(path, "p", {}))
            codex_plus.cached(path, "p", {}, True)
            codex_plus.cached(path, "p", {}, True)
            call.assert_called_once()
            with self.assertRaises(ValueError):
                codex_plus.cached(path, "different", {}, True)
        for credits, used in ((True, 1), (False, 95), (None, 5)):
            with self.assertRaises(RuntimeError):
                codex_plus.check_limit(dict(planType="plus", limitId="codex", credits={"hasCredits": credits},
                                            primary={"usedPercent": used}, secondary={"usedPercent": used}))

    @patch.object(codex_plus, "classify", side_effect=AssertionError("unexpected online call"))
    def test_saved_results_replay(self, _):
        for dataset in SOURCES:
            for method in bench.METHODS + bench.MASKED:
                cases, refs = bench.inputs(dataset, method)
                result = bench.predict(dataset, cases, method)
                self.assertEqual(set(result), set(refs))
            src, targets, iris, gold = papers.matrix(dataset)
            folder = papers.OUT / dataset
            votes = {}
            if dataset in bench.RODI:
                votes = papers.parciak(src, targets, folder, False)
                self.assertEqual(len(votes), len(src)*len(targets))
            methods = papers.proposals(dataset)
            checked = papers.verify_pairs(dataset, src, targets, methods["union"], folder, False)
            self.assertEqual(set(checked), methods["union"])
            profiled = papers.verify_pairs(dataset, src, targets, methods["union"], folder, False, True)
            self.assertEqual(set(profiled), set(checked))
            _, rows = papers.report(dataset, src, iris, gold, methods, votes, checked, profiled)
            self.assertEqual(sum(r["expected"] for r in rows), len(gold))


if __name__ == "__main__":
    unittest.main()
