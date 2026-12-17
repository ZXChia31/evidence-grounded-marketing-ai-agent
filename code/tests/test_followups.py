"""Regression challenges applied to fresh API results, never to submitted records."""

from copy import deepcopy
import unittest

from agent import run_case
from evidence import Repository, requests
from evaluation.audit import Audit


class Decisions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requests = {r["case_id"]: r for r in requests()}
        cls.repo = Repository()
        cls.audit = Audit()
        cls.addClassCleanup(cls.repo.db.close)
        cls.addClassCleanup(cls.audit.db.close)

    def fixture(self, n):
        r = self.requests[f"case_{n}"]
        t = run_case(r, self.repo)
        self.audit.check(r, t)
        return r, deepcopy(t)

    def test_review_mutations(self):
        for index, number in enumerate(
            (107, 100, 107, 107, 275, 275, 100, 100, 100), 1
        ):
            with self.subTest(mutation=index):
                r, t = self.fixture(number)
                a = t["row"]
                cr = a["creative_recommendations_json"]
                if index == 1:
                    a["comparisons_json"][0]["finding"] += (
                        " Prefer the incumbent because the challenger was less efficient."
                    )
                elif index == 2:
                    a["rationale"] += (
                        " Cancel the Northeast booking and put the entire budget in the Midwest."
                    )
                elif index == 3:
                    a["evidence_refs_json"][0]["detail"] = (
                        "Treatment failed all safety checks."
                    )
                elif index == 4:
                    cr.clear()
                elif index == 5:
                    cr[:] = [v for v in cr if v["ad_variant_id"] is not None]
                elif index == 6:
                    next(v for v in cr if v["ad_variant_id"] is None)[
                        "proposed_change"
                    ] = "Show a bicycle in a desert. Headline: Ride into summer."
                elif index == 7:
                    a["comparisons_json"][0]["decision_rule"] += (
                        " Actually assign returning customers to treatment and new customers to control."
                    )
                elif index == 8:
                    a["rationale"] = a["rationale"].split(" ad_127 Northeast —")[0]
                else:
                    a["rationale"] += " This guarantees tenfold growth."
                if index in (4, 8):
                    self.audit.check(r, t)
                else:
                    with self.assertRaises(ValueError):
                        self.audit.check(r, t)

    def simulate(self, number, edit):
        from unittest.mock import patch

        r = self.requests[f"case_{number}"]
        rows = self.repo.retrieve(r)
        edit(rows)
        with patch.object(self.repo, "retrieve", return_value=rows):
            return run_case(r, self.repo)

    def test_return_remedy_and_switch(self):
        _, t = self.fixture(161)
        a = t["row"]
        self.assertEqual(a["allocations_json"][0]["allocation_usd"], 125)
        self.assertEqual(a["unallocated_budget_usd"], 0)
        self.assertEqual(a["allocations_json"][0]["ad_variant_id"], "ad_92")
        test = a["comparisons_json"][-1]
        self.assertIn("ad_92", test["arms"][0])
        self.assertRegex(test["arms"][1], "size.*fit")
        self.assertIn("lower cost", test["decision_rule"])
        self.assertIn("<= 10%", test["decision_rule"])
        self.assertIn("might", a["rationale"])
        for n in (449, 355):
            _, settled = self.fixture(n)
            self.assertEqual(len(settled["row"]["comparisons_json"]), 1)
            self.assertEqual(
                settled["steps"][-1]["result"]["decision"]["action"], "close"
            )

    def test_counterfactual_returns_same_request(self):
        def review(new):
            def change(rows):
                last = next(x for x in rows if x["sec"].get("denominator") == 215)
                last["sec"].update(numerator=new)
                if new is None:
                    last["sec"]["settles_on"] = "2099-01-01"

            return change

        # Only change the review, preserving the outcome counts and assignment.
        for n, action, winner in [
            (25, "propose", "ad_92"),
            (24, "close", "ad_173"),
            (None, "defer", "ad_92"),
        ]:
            t = self.simulate(161, review(n))
            self.assertEqual(t["steps"][-1]["result"]["decision"]["action"], action)
            self.assertEqual(t["row"]["allocations_json"][0]["ad_variant_id"], winner)
            self.assertEqual(
                len(t["row"]["comparisons_json"]), 1 + (action == "propose")
            )

        def weaker(rows):
            for x in rows:
                if x["ad_id"] == "ad_173":
                    x["out"]["count"] = 10

        t = self.simulate(161, weaker)
        self.assertEqual(len(t["row"]["comparisons_json"]), 1)

    def test_assignment_and_clearance(self):
        for n in (52, 219, 541, 596):
            _, t = self.fixture(n)
            self.assertEqual(
                t["steps"][-1]["result"]["decision"]["reason"], "repair_assignment"
            )
            self.assertIn(
                "one roster", t["row"]["comparisons_json"][-1]["decision_rule"]
            )
        _, t = self.fixture(639)
        self.assertEqual(
            t["steps"][-1]["result"]["decision"]["reason"], "clearance_required"
        )
        self.assertFalse(t["row"]["allocations_json"])

        # Same placement and request, different signed still/clip requirement.
        def side(rows):
            for x in rows:
                if x["eligible"]:
                    x["limit"]["reason"] = (
                        "Signed trafficking handoff. Require a side-on view."
                    )

        _, original = self.fixture(71)
        other = self.simulate(71, side)
        self.assertIn("ad_200", original["row"]["comparisons_json"][-1]["arms"][0])
        self.assertIn("ad_201", other["row"]["comparisons_json"][-1]["arms"][0])
        self.assertNotEqual(
            original["row"]["comparisons_json"][-1]["varied"],
            other["row"]["comparisons_json"][-1]["varied"],
        )

    def test_settled_zero_only(self):
        for count, expected in [(0, "propose"), (None, "defer"), (3, "close")]:

            def change(rows):
                next(x for x in rows if x["ad_id"] == "ad_46")["out"].update(
                    count=count, settles_on="2099-01-01" if count is None else None
                )

            t = self.simulate(55, change)
            self.assertEqual(t["steps"][-1]["result"]["decision"]["action"], expected)
            self.assertEqual(bool(t["row"]["comparisons_json"]), expected == "propose")

    def test_required_design_and_feasibility(self):
        r = self.requests["case_449"]
        r = dict(r, question=r["question"].replace("If needed, propose", "Propose"))
        t = run_case(r, self.repo)
        self.assertEqual(t["row"]["comparisons_json"][-1]["status"], "proposed")
        _, t = self.fixture(426)
        self.assertEqual(t["steps"][-1]["result"]["decision"]["execution"], "defer")

    def test_same_request_unlinked_refill(self):
        def separate(rows):
            treatment = [x for x in rows if x["ad_id"] == "ad_187"]
            refill = treatment[-1]
            refill.update(eligible=0, scope_id="scope_unlinked")
            for x in rows:
                if x["ab"]:
                    x["ab"]["assignment_method"] = (
                        "Unlinked refill with repeat subjects."
                    )

        _, original = self.fixture(355)
        changed = self.simulate(355, separate)
        self.assertEqual(len(original["row"]["comparisons_json"]), 1)
        self.assertEqual(len(changed["row"]["comparisons_json"]), 2)
        self.assertIn(
            "one roster", changed["row"]["comparisons_json"][-1]["decision_rule"]
        )
        self.assertIn("ad_139", changed["row"]["comparisons_json"][-1]["arms"][0])

    def test_all_peer_transfers(self):
        peers = [r for r in self.requests.values() if "peer creative" in r["question"]]
        self.assertEqual(len(peers), 19)
        for r in peers:
            with self.subTest(case=r["case_id"]):
                t = run_case(r, self.repo)
                self.audit.check(r, t)
                review = t["steps"][-1]["result"]["peer_review"]
                row = t["row"]
                self.assertIn(review["principle"], row["rationale"])
                self.assertIn(review["cue"].rstrip("."), row["rationale"])
                self.assertEqual(
                    review["selected"], row["comparisons_json"][-1]["arms"][1]
                )
                self.assertEqual(
                    review["base"], row["allocations_json"][0]["ad_variant_id"]
                )
                if review["peer"] == "ad_95":
                    self.assertIn("prominence", review["principle"])
                    self.assertNotIn("%", review["selected"])
                if review["base"] == "ad_117":
                    self.assertIn("18.25s", review["selected"])

    def test_incompatible_transfer(self):
        from ideas import peer_transfer

        cue = dict(visual="Shopping bags below 30% off")
        for base, ok in [
            ("White shoe. See available sizes.", True),
            ("White shoe. View details.", False),
        ]:
            edit, rejected = peer_transfer(cue, {"reference": base})
            self.assertEqual(bool(edit), ok)
            self.assertEqual(bool(rejected), not ok)

    def test_brief_versus_keep_instruction(self):
        _, t = self.fixture(275)
        (new,) = [
            z
            for z in t["row"]["creative_recommendations_json"]
            if z["ad_variant_id"] is None
        ]
        self.assertIn("box", new["reference"])
        self.assertIn("ad_76", new["reference"])
        self.assertIn("test drive", new["proposed_change"])
        self.assertNotIn("cable", new["proposed_change"])
        _, t = self.fixture(188)
        self.assertTrue(
            all(z["ad_variant_id"] for z in t["row"]["creative_recommendations_json"])
        )

    def test_local_store_treatment(self):
        for n, region, excluded in [(452, "Parbhani", "Panchvati"), (595, "Nashik", "Parbhani")]:
            _, t = self.fixture(n)
            row = t["row"]
            edit = row["comparisons_json"][-1]["arms"][1]
            self.assertIn(region, edit)
            self.assertNotIn(excluded, edit)
            if n == 452:
                self.assertNotIn("Reserve conditionally", row["rationale"])
            else:
                self.assertIn("conditional on location clearance", row["rationale"])
                self.assertIn("Defer until location approval", row["comparisons_json"][-1]["decision_rule"])
