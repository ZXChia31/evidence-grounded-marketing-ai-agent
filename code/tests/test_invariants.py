"""Small changes in evidence, wording and ordering, without database writes."""

from copy import deepcopy
from unittest import TestCase

from agent import run_case
from evaluation.audit import Audit
from evidence import Repository, latest, requests
from planning import allocate, metrics, pool


class Invariants(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = Repository()
        cls.addClassCleanup(cls.repo.db.close)
        cls.audit = Audit()
        cls.addClassCleanup(cls.audit.db.close)
        cls.rs = {r["case_id"]: r for r in requests()}

    def solve(self, r, repo=None):
        trace = run_case(r, repo or self.repo)
        self.audit.check(r, trace)
        return trace["row"]

    def test_equivalent_conditions(self):
        for n, before, after in [
            (82, "shared cap", "joint ceiling"),
            (121, "of media per arm", "in media for each arm"),
            (639, "production is locked", "production cannot change"),
            (
                83,
                "only if the current cohort has a settled count of zero",
                "only when the current cohort has zero confirmed outcomes",
            ),
            (
                55,
                "only if the current cohort has a settled count of zero",
                "only when the current cohort has zero confirmed outcomes",
            ),
            (382, "zero live-mode", "no live-mode"),
        ]:
            with self.subTest(n=n):
                r = self.rs[f"case_{n}"]
                self.assertIn(before, r["question"])
                a = self.solve(r)
                b = self.solve(dict(r, question=r["question"].replace(before, after)))
                for field in (
                    "allocations_json",
                    "unallocated_budget_usd",
                    "comparisons_json",
                    "decision_metrics_json",
                ):
                    self.assertEqual(a[field], b[field])

    def test_threshold_before_rounding(self):
        # A displayed 10.00% or 95.00% can be on the wrong side of the limit.
        r = self.rs["case_100"]
        x = next(z for z in self.repo.retrieve(r) if z["eligible"])
        for op, limit, delta in [("<=", 10, 1), (">=", 95, -1)]:
            req = dict(r, secondary_operator=op, secondary_limit_pct=str(limit))
            for change in (0, delta):
                x["sec"] = dict(numerator=limit * 1000 + change, denominator=100000)
                p = metrics(req, [x])
                self.assertEqual(p["metric"]["secondary"]["value"], limit)
                self.assertEqual(bool(allocate(req, [p])[0]), change == 0)

    def test_budget_intersections(self):
        for budget, spent in [("40", 40), ("110", 110), ("111", 110), ("140", 110)]:
            r = dict(self.rs["case_82"], budget_usd=budget)
            row = self.solve(r)
            self.assertEqual(
                sum(d["allocation_usd"] for d in row["allocations_json"]), spent
            )
            self.assertEqual(row["unallocated_budget_usd"], int(budget) - spent)

    def test_revision_and_missing_reports(self):
        r = self.rs["case_100"]
        x = next(z for z in self.repo.retrieve(r) if z["eligible"])
        history = [
            dict(reported_on="2026-01-01", count=0),
            dict(reported_on="2026-01-03", count=5),
        ]
        for cutoff, expected in [
            ("2025-12-31", None),
            ("2026-01-01", 0),
            ("2026-01-02", 0),
            ("2026-01-03", 5),
        ]:
            for records in (history, history[::-1]):
                x["out"] = latest(records, cutoff)
                self.assertEqual(
                    metrics(r, [x])["metric"]["qualifying_outcomes"], expected
                )
        for field in ("out", "sec"):
            p = metrics(r, [dict(x, **{field: {}})])
            self.assertFalse(allocate(r, [p])[0])

    def test_pending_zero(self):
        r = self.rs["case_100"]
        x = next(z for z in self.repo.retrieve(r) if z["eligible"])
        for unsettled, amount in [(True, None), (False, 0)]:
            x["out"] = dict(count=0, settles_on="2099-01-01" if unsettled else None)
            m = metrics(r, [x])["metric"]
            self.assertEqual(m["qualifying_outcomes"], amount)
            self.assertIsNone(m["primary"]["value"])
        self.assertFalse(self.solve(self.rs["case_83"])["comparisons_json"])
        self.assertEqual(
            self.solve(self.rs["case_55"])["comparisons_json"][0]["status"], "proposed"
        )

    def test_reordered_records(self):
        repo = self.repo

        class Reversed:
            briefs = repo.briefs

            def retrieve(self, r):
                return repo.retrieve(r)[::-1]

        for n in (107, 52, 82, 190, 394, 55):
            with self.subTest(n=n):
                r = self.rs[f"case_{n}"]
                a, b = self.solve(r), self.solve(r, Reversed())
                self.assertEqual(a["allocations_json"], b["allocations_json"])
                self.assertEqual(a["comparisons_json"], b["comparisons_json"])

    def test_reject_cross_arm_and_duplicate(self):
        rows = [
            x
            for x in self.repo.retrieve(self.rs["case_107"])
            if x["ab"].get("arm_id") == "arm_02"
        ]
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(list(pool(rows))), 1)
        for field, value in [
            ("comparison_id", "independent"),
            ("arm_id", "other"),
            (
                "assignment_method",
                "Refill with unresolved overlap despite disjoint subjects in the first list",
            ),
        ]:
            bad = deepcopy(rows)
            bad[1]["ab"][field] = value
            with self.assertRaises(ValueError):
                list(pool(bad))
        with self.assertRaises(ValueError):
            list(pool([rows[0], rows[0]]))

    def test_cross_linked_sources(self):
        r = self.rs["case_100"]
        trace = run_case(r, self.repo)
        entries = next(x["result"] for x in trace["steps"] if x["tool"] == "retrieve")
        entries[0]["outcome"] = entries[1]["outcome"]
        with self.assertRaisesRegex(ValueError, "snapshot"):
            self.audit.check(r, trace)

    def test_minimum_rule(self):
        r = self.rs["case_43"]
        a = r["question"].replace("at least 9", "at least 21")
        b = a.replace("at least 21 confirmed", "a minimum of 21 settled")
        for question in (a, b):
            row = self.solve(dict(r, question=question))
            self.assertFalse(row["allocations_json"])

    def test_ledger(self):
        from evaluation.main import ledger

        r = self.rs["case_190"]
        t = run_case(r, self.repo)
        counts = ledger(t)
        self.assertEqual(counts["reconsidered"], 1)
        self.assertEqual(counts["executions"], counts["mandatory"] + counts["tool"])
        self.assertEqual(counts["calls"], 1 + counts["tool"])
        self.assertEqual(counts["tool"], 1)
        t["steps"][0]["selection"] = "local_rank"
        with self.assertRaisesRegex(ValueError, "forced selection"):
            ledger(t)
