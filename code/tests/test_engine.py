import unittest
import sqlite3
import itertools
from evidence import Repository, latest, requests
from planning import allocate, pool, metrics, cents, number, F


class Engine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = Repository()
        cls.rows = requests()

    def test_joins(self):
        self.assertEqual(len(self.repo.briefs), 30)
        with self.assertRaises(sqlite3.OperationalError):
            self.repo.db.execute("create table probe(x)")
        for r in self.rows:
            self.assertIn(r["campaign_id"], self.repo.briefs)
            for t in self.repo.retrieve(r):
                self.assertEqual(
                    t["case_id"], None if t["ad_source"] == "peer" else r["case_id"]
                )
                if t["eligible"]:
                    self.assertEqual(t["campaign_id"], r["campaign_id"])
                for k in ("out", "sec", "limit", "ab"):
                    if t[k]:
                        self.assertLessEqual(t[k]["reported_on"], r["as_of"])
                if t["limit"]:
                    self.assertLessEqual(t["limit"]["effective_on"], r["as_of"])
                if t["out"]:
                    self.assertEqual(t["out"]["event"], r["success_event"])

    def test_snapshot(self):
        rows = [
            dict(reported_on=a, effective_on=b)
            for a, b in [("01", "01"), ("02", "02"), ("03", "01"), ("01", "04")]
        ]
        self.assertEqual(latest(rows, "02", "effective_on"), rows[1])
        self.assertFalse(latest(rows, "00"))
        r = next(
            t
            for t in self.rows
            if "seven-day reconciliation" in t["question"]
            and t["as_of"] == "2026-01-29"
        )
        x = next(t for t in self.repo.retrieve(r) if len(t["history"]) > 1)
        self.assertEqual(x["out"]["count"], 23)

    def test_precision(self):
        self.assertEqual(number(F(65, 8)), 8.12)
        self.assertEqual(cents("0.29"), 29)
        with self.assertRaises(ValueError):
            cents("0.009")

    def test_missing(self):
        r = dict(requests(True)[0], secondary_operator=">=", secondary_limit_pct="94")
        x = self.repo.retrieve(r)[0]
        x.update(
            out={"count": 4}, sec={"numerator": 47, "denominator": 50}, spend_usd=25
        )
        m = metrics(r, [x])["metric"]
        self.assertEqual(m["primary"]["value"], 6.25)
        self.assertTrue(m["secondary"]["meets_limit"])
        x["out"]["count"] = 0
        x["sec"]["numerator"] = 0
        m = metrics(r, [x])["metric"]
        self.assertIsNone(m["primary"]["value"])
        self.assertEqual(m["secondary"]["value"], 0)
        self.assertFalse(m["secondary"]["meets_limit"])
        x["sec"] = {}
        self.assertIsNone(metrics(r, [x])["metric"]["secondary"]["meets_limit"])
        x["sec"] = dict(numerator=None, denominator=100, settles_on="2099-01-01")
        self.assertEqual(metrics(r, [x])["metric"]["secondary"]["status"], "pending")

    def test_marginal(self):
        for scores in itertools.permutations([1, 2, 3]):
            for budget in range(1, 10):
                opts = [
                    dict(
                        x=dict(scope_id=i // 2, ad_id=str(i)),
                        blocked=[],
                        ad_cap=a,
                        scope_cap=4,
                        score=s,
                        block=False,
                    )
                    for i, (a, s) in enumerate(zip([3, 2, 4], scores))
                ]
                chosen, remaining, _ = allocate(
                    dict(budget_usd=budget / 100, question=""), opts
                )
                expect = max(
                    sum(v * s for v, s in zip(vs, scores))
                    for vs in itertools.product(range(4), range(3), range(5))
                    if sum(vs) <= budget and sum(vs[:2]) <= 4
                )
                self.assertEqual(sum(p["score"] * v for p, v in chosen), expect)
                self.assertEqual(remaining, max(0, budget - 8))

    def test_shared(self):
        r = dict(
            budget_usd="20",
            as_of="2026-01-02",
            question="The shared cap covers ad_1 and ad_2 together. The shared cap published and effective on 2026-01-02 is $12.",
        )
        opts = [
            dict(
                x=dict(scope_id=i, ad_id=f"ad_{i}"),
                blocked=[],
                ad_cap=800,
                scope_cap=900,
                score=3 - i,
                block=False,
            )
            for i in (1, 2)
        ]
        self.assertEqual(allocate(r, opts)[1], 800)

    def test_bundle(self):
        for r in (r for r in self.rows if "bundle overlaps" in r["question"]):
            opts = [metrics(r, g) for g in pool(self.repo.retrieve(r))]
            plan, left, _ = allocate(r, opts)
            self.assertEqual(
                left, 2000 if "every funded market" in r["question"] else 0
            )
            self.assertEqual(
                sum(x["metric"]["forecast"]["qualifying_outcomes"] for x, v in plan),
                17 if left else 20,
            )

    def test_all(self):
        for r in self.rows:
            plan, left, _ = allocate(
                r, [metrics(r, g) for g in pool(self.repo.retrieve(r))]
            )
            self.assertEqual(sum(v for _, v in plan) + left, cents(r["budget_usd"]))
            self.assertTrue(all(not p["blocked"] for p, v in plan))
