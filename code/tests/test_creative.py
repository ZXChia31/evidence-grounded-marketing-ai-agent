import unittest
import hashlib
from creative import asset, clearance, DATA, OBS
from experiments import analyze, pricing
from evidence import Repository, requests
from planning import allocate, metrics, pool


class Creative(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = Repository()
        cls.rows = requests()

    def pick(self, phrase, second=False):
        r = [r for r in self.rows if phrase in r["question"]][int(second)]
        opts = [metrics(r, g) for g in pool(self.repo.retrieve(r))]
        for p in opts:
            clearance(r, p)
        ch, left, _ = allocate(r, opts)
        return r, opts, ch, left

    def test_assets(self):
        for f in (DATA / "media").rglob("*"):
            if f.is_file():
                self.assertIn(hashlib.sha256(f.read_bytes()).hexdigest(), OBS)
        with self.assertRaises(ValueError):
            asset("../outside.jpg")

    def test_requested_design_precedence(self):
        from agent import run_case

        examples = [r for r in self.rows if "rollout-ready" in r["question"]]
        self.assertEqual(len(examples), 30)
        for r in examples:
            t = run_case(r, self.repo)
            self.assertEqual(
                [x["status"] for x in t["row"]["comparisons_json"]],
                ["analyzed", "proposed"],
            )
            self.assertTrue(any(c.get("catalog") == "visual" for c in t["calls"]))

    def test_window(self):
        for k in (False, True):
            _, opts, ch, _ = self.pick("delivered Starbucks cuts", k)
            self.assertEqual(len(ch), 1)
            short = next(p for p in opts if p["art"]["window"].endswith("3.900s"))
            self.assertNotIn("selector", short["art"]["visual"])
            winner = ch[0][0]
            self.assertEqual("4-second" in winner["clearance"], winner == short)

    def test_locked(self):
        self.assertFalse(self.pick("production is locked")[2])
        self.assertTrue(self.pick("ship a signed placement crop")[2])
        self.assertFalse(self.pick("inventory-approved product card")[2])

    def test_deadlines(self):
        for pattern, expected in [
            ("London video experiment", True),
            ("review is on December", False),
        ]:
            r, opts, ch, left = self.pick(pattern)
            price = pricing(r, opts, left)
            self.assertEqual(price["fits_deadline"], expected)
            self.assertEqual(price["estimated_cost_usd"], 46)
        r, opts, ch, left = self.pick("latest eligible enrollment")
        price = pricing(r, opts, left)
        self.assertFalse(price["fits_inventory"])
        self.assertEqual(price["alternative"]["result_date"], "2026-02-26")

    def test_multibatch(self):
        r, o, _, _ = self.pick("Northeast GitHub exercise")
        test = analyze(r, o)[0]
        self.assertIn("120 qualifying", test["finding"])
        self.assertIn("55/525", test["finding"])
        r, o, _, _ = self.pick("Nashik receipt pilot")
        self.assertIn("do not pool", analyze(r, o)[0]["finding"])

    def test_translation(self):
        r, o, ch, left = self.pick("Telugu version", True)
        test = analyze(r, o)[0]
        self.assertTrue(any("CTA" in a for a in test["varied"]))
        self.assertIn("te-IN", str(test))

    def test_absent_button(self):
        from agent import run_case

        found = False
        for r in self.rows:
            if "account team credits a single creative edit" not in r["question"]:
                continue
            tests = run_case(r, self.repo)["row"]["comparisons_json"]
            self.assertNotIn("CTA None", str(tests))
            if "CTA no button to" in str(tests):
                found = True
                self.assertIn("no CTA button in either arm", tests[-1]["arms"][1])
        self.assertTrue(found)
