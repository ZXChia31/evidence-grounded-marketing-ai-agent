from copy import deepcopy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from agent import run_case
from evidence import requests, Repository
from evaluation.audit import Audit
from batch import generate, parse, lock


class Batch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = Repository()
        cls.audit = Audit()
        cls.sample = requests(True)
        cls.trace = run_case(cls.sample[0], cls.repo)

    def test_interrupted(self):
        real = run_case
        rows = self.sample[:3]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with patch("batch.run_case", side_effect=[self.trace, KeyboardInterrupt()]):
                with self.assertRaises(KeyboardInterrupt):
                    generate(rows, root, "a", self.audit, self.repo)
            self.assertEqual(len(list(root.glob("*.json"))), 1)
            with patch("batch.run_case", wraps=real) as fn:
                t, text = generate(rows, root, "a", self.audit, self.repo)
                self.assertEqual(fn.call_count, 2)
            (root / (rows[0]["case_id"] + ".json")).write_text("{")
            with patch("batch.run_case", wraps=real) as fn:
                self.assertEqual(
                    generate(rows, root, "a", self.audit, self.repo)[1], text
                )
                self.assertEqual(fn.call_count, 1)
                self.assertEqual(
                    generate(rows, root, "b", self.audit, self.repo)[1], text
                )
                self.assertEqual(fn.call_count, 4)
            with self.assertRaises(ValueError):
                generate(rows * 2, root, "a", self.audit, self.repo)
            for invalid in [
                text.replace("case_id", "bad", 1),
                text.replace("case_02", "case_01"),
                text.replace("[", "[NaN,", 1),
            ]:
                with self.assertRaises(ValueError):
                    parse(invalid, [r["case_id"] for r in rows])
            with lock(root):
                with self.assertRaises(BlockingIOError):
                    with lock(root):
                        pass

    def test_mutations(self):
        def over(t):
            t["row"]["allocations_json"][0]["allocation_usd"] += 1
            t["row"]["unallocated_budget_usd"] -= 1
            next(z for z in t["steps"] if z["tool"] == "allocate")["result"][
                "left"
            ] -= 1

        def numeric(t):
            t["row"]["decision_metrics_json"][0]["secondary"]["value"] = 77

        def comparison(t):
            t["row"]["comparisons_json"][0]["arms"] = ["ghost"]

        def reference(t):
            t["row"]["evidence_refs_json"][1]["source_id"] = "ghost"

        def metric(t):
            t["row"]["decision_metrics_json"][0]["primary"]["value"] = 0.01

        def scope(t):
            t["row"]["allocations_json"][0]["scope"]["scope_id"] = "outside"

        def funding(t):
            t["row"]["unallocated_budget_usd"] = -1

        def asset(t):
            next(z for z in t["steps"] if z["tool"] == "inspect")["result"][0][
                "media"
            ] = ["forged"]

        for mutation in [
            over,
            numeric,
            comparison,
            reference,
            metric,
            scope,
            funding,
            asset,
        ]:
            with self.subTest(mutation=mutation.__name__):
                t = deepcopy(self.trace)
                mutation(t)
                with self.assertRaises(ValueError):
                    self.audit.check(self.sample[0], t)

    def test_priced_mutation(self):
        r = self.sample[-1]
        t = run_case(r, self.repo)
        t["row"]["comparisons_json"][-1]["fits_budget"] = True
        with self.assertRaises(ValueError):
            self.audit.check(r, t)

    def test_quote_mutations(self):
        r = next(
            r
            for r in requests()
            if "latest eligible enrollment roster" in r["question"]
        )
        t = run_case(r, self.repo)
        self.audit.check(r, t)
        design = t["row"]["comparisons_json"][-1]
        self.assertNotIn("setup_fee_usd", design)
        # Keep the arithmetic consistent but contradict the signed roster.
        design["available_per_arm"] += 1
        with self.assertRaisesRegex(ValueError, "enrollment"):
            self.audit.check(r, t)
        design["available_per_arm"] -= 1
        other = design["alternative"]
        other["estimated_cost_usd"] -= 1
        other["balance_after_test_usd"] += 1
        with self.assertRaisesRegex(ValueError, "slot price"):
            self.audit.check(r, t)
