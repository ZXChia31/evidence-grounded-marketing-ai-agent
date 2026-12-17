"""Change the meaning while keeping the underlying evidence valid."""

import unittest
from copy import deepcopy

from agent import run_case
from evidence import Repository, requests
from evaluation.audit import Audit


class Claims(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audit = Audit()
        cls.addClassCleanup(cls.audit.db.close)
        cls.repo = Repository()
        cls.addClassCleanup(cls.repo.db.close)
        cls.requests = {r["case_id"]: r for r in requests()}

    def fixture(self, number):
        r = self.requests[f"case_{number}"]
        t = run_case(r, self.repo)
        self.audit.check(r, t)
        return r, deepcopy(t)

    def reject(self, r, t):
        with self.assertRaises(ValueError):
            self.audit.check(r, t)

    def test_creative_replacement(self):
        r, t = self.fixture(100)
        t["row"]["creative_recommendations_json"][0]["proposed_change"] = (
            "Switch to selling bicycles for a guaranteed tenfold sales increase."
        )
        self.reject(r, t)

    def test_rationale_replacement(self):
        r, t = self.fixture(100)
        t["row"]["rationale"] = (
            "This purchase guarantees tenfold growth in fridge sales."
        )
        self.reject(r, t)

    def test_finding_extension(self):
        r, t = self.fixture(107)
        t["row"]["comparisons_json"][0]["finding"] += (
            " The treatment causes a tenfold improvement in every market."
        )
        self.reject(r, t)

    def test_parallel_edit(self):
        r, t = self.fixture(100)
        unrelated = "Feature an electric SUV on a forest road."
        t["row"]["creative_recommendations_json"][0]["proposed_change"] = unrelated
        for c in (
            t["row"]["comparisons_json"][0],
            next(s for s in t["steps"] if s["tool"] == "propose")["result"][0],
        ):
            c["varied"] = [unrelated]
            c["arms"][1] = unrelated
        self.reject(r, t)

    def test_supported_paraphrases(self):
        r, t = self.fixture(100)
        row = t["row"]
        row["rationale"] = (
            row["rationale"]
            .replace("Book ", "Allocate to ")
            .replace("Hold $0", "Leave $0 unallocated")
        )
        row["creative_recommendations_json"][0]["proposed_change"] = (
            "Show only the current flavor wrapper for one second at the start, then resume the same footage."
        )
        self.audit.check(r, t)
        r, t = self.fixture(107)
        c = t["row"]["comparisons_json"][0]
        c["finding"] = c["finding"].replace(
            "Transfer to other audiences remains uncertain.",
            "We cannot infer that the gain will repeat elsewhere.",
        )
        self.audit.check(r, t)

    def test_numerical_substitution(self):
        r, t = self.fixture(100)
        for before, after in [
            ("$95,", "$65,"),
            ("Hold $0", "Hold $20"),
            ("<= 10%", ">= 10%"),
            ("140 qualifying", "141 qualifying"),
        ]:
            with self.subTest(before=before):
                copy = deepcopy(t)
                self.assertIn(before, copy["row"]["rationale"])
                copy["row"]["rationale"] = copy["row"]["rationale"].replace(
                    before, after
                )
                self.reject(r, copy)

    def test_quantitative_overclaim(self):
        r, t = self.fixture(107)
        c = t["row"]["comparisons_json"][0]
        c["finding"] += " Expect a 42% revenue lift across all regions."
        next(s for s in t["steps"] if s["tool"] == "compare")["result"] = [deepcopy(c)]
        self.reject(r, t)

    def test_clearance_independent_of_trace(self):
        r, t = self.fixture(394)
        art = next(s["result"] for s in t["steps"] if s["tool"] == "inspect")
        next(x for x in art if "incompatible creative" in x["blocked"])[
            "blocked"
        ].clear()
        self.reject(r, t)

    def test_forged_frame(self):
        r, t = self.fixture(249)
        art = next(s["result"] for s in t["steps"] if s["tool"] == "inspect")
        item = next(x for x in art if "3.900s" in x["reference"])
        item["reference"] = "6.3s pickup-time selector / " + item["reference"]
        for rec in t["row"]["creative_recommendations_json"]:
            if rec["ad_variant_id"] == item["ad"]:
                rec["reference"] = item["reference"]
        self.reject(r, t)

    def test_arm_binding(self):
        r, t = self.fixture(107)
        for before, after in [
            ("80 qualifying", "168 qualifying"),
            ("48/552", "80/936"),
            ("+110.00%", "+88.00%"),
            ("8.55%", "9.22%"),
            ("(pass)", "(fail)"),
            ("delivery_574", "delivery_573"),
        ]:
            with self.subTest(before=before):
                copy = deepcopy(t)
                c = copy["row"]["comparisons_json"][0]
                self.assertIn(before, c["finding"])
                c["finding"] = c["finding"].replace(before, after)
                self.reject(r, copy)

    def test_assignment_integrity(self):
        r, t = self.fixture(107)
        a = Audit()
        self.addCleanup(a.db.close)
        a.sources["ab_tests"]["delivery_575"][0]["arm_id"] = "arm_01"
        with self.assertRaisesRegex(ValueError, "arm membership"):
            a.check(r, t)
        a = Audit()
        self.addCleanup(a.db.close)
        a.sources["ab_tests"]["delivery_575"][0]["assignment_method"] = (
            "Returning accounts on an unlinked roster."
        )
        with self.assertRaisesRegex(ValueError, "pooling"):
            a.check(r, t)

    def test_contaminated_cohort(self):
        r, t = self.fixture(52)
        c = t["row"]["comparisons_json"][0]
        c["finding"] = c["finding"].replace("57 qualifying", "75 qualifying")
        self.reject(r, t)
        r, t = self.fixture(52)
        t["row"]["comparisons_json"][0]["finding"] += " Pool the assigned deliveries."
        self.reject(r, t)

    def test_design_controls(self):
        r, t = self.fixture(100)
        for key in ("held_fixed", "direction", "condition", "randomization"):
            with self.subTest(key=key):
                copy = deepcopy(t)
                c = copy["row"]["comparisons_json"][0]
                if key == "held_fixed":
                    c[key].remove("offer")
                else:
                    c["decision_rule"] = c["decision_rule"].replace(
                        *{
                            "direction": ("lower cost", "higher cost"),
                            "condition": ("<= 10%", ">= 10%"),
                            "randomization": ("Randomly", "Selectively"),
                        }[key]
                    )
                self.reject(r, copy)

    def test_bundled_credit(self):
        r, t = self.fixture(641)
        t["row"]["comparisons_json"][0]["finding"] += (
            " Translation alone drove the gain."
        )
        self.reject(r, t)

    def test_late_test_cannot_run(self):
        r, t = self.fixture(426)
        plan = t["row"]["comparisons_json"][-1]
        self.assertFalse(plan["fits_deadline"])
        plan["decision_rule"] = (
            plan["decision_rule"].split(" Defer")[0] + " Proceed immediately."
        )
        self.reject(r, t)

    def test_peer_transfer(self):
        for n in (190, 193):
            r, t = self.fixture(n)
            c = t["row"]["creative_recommendations_json"][0]
            self.assertIn("single cup", c["proposed_change"])
            self.assertIn("floral", c["proposed_change"])
            self.assertTrue(t["steps"][-1]["result"]["peer_review"]["rejected"])
            edit = "Group the same tiramisu cups around a flower."
            c["proposed_change"] = edit
            plan = t["row"]["comparisons_json"][0]
            plan["arms"][1] = edit
            plan["varied"] = [edit]
            with self.assertRaisesRegex(ValueError, "quantity"):
                self.audit.check(r, t)

    def test_peer_preconditions(self):
        from ideas import peer_transfer

        cue = {"visual": "Two drinks among flowers"}
        single, rejected = peer_transfer(cue, {"reference": "One blue cup"})
        self.assertEqual(len(rejected), 1)
        self.assertIn("single cup", single)
        pair, rejected = peer_transfer(cue, {"reference": "Two vanilla cups"})
        self.assertFalse(rejected)
        self.assertIn("grouping", pair)
        self.assertIsNone(peer_transfer(cue, {"reference": "Chocolate wrapper"})[0])

    def test_unsupported_peer_benchmark(self):
        r, t = self.fixture(68)
        t["row"]["rationale"] += " Adopt the peer's conversion rate as our goal."
        self.reject(r, t)

    def test_visual_controls(self):
        for number in (246, 379, 391, 435):
            _, t = self.fixture(number)
            edit = t["row"]["comparisons_json"][-1]["arms"][1]
            self.assertIn("crop", edit)
            self.assertNotIn("subtitle", edit)
        for number in (388, 455):
            _, t = self.fixture(number)
            finding, test = t["row"]["comparisons_json"]
            self.assertIn("English audience setting", finding["finding"])
            phrase = test["arms"][1].split("“")[1].split("”")[0]
            self.assertIn(
                phrase, t["row"]["creative_recommendations_json"][-1]["reference"]
            )

    def test_media_change_credit(self):
        _, t = self.fixture(305)
        c = t["row"]["comparisons_json"][0]
        self.assertIn("packages", c["finding"])
        self.assertNotIn("isolates", c["finding"])

    def test_contradictions_after_valid_text(self):
        for n, field, change in [
            (100, "rationale", " Our recommendation leaves $79 unused."),
            (107, "finding", " The gain was 44%."),
            (107, "finding", " Treatment had 990 qualifying outcomes."),
            (
                107,
                "finding",
                " The challenger sold five times as many units in all countries.",
            ),
            (100, "proposed_change", " Feature a bicycle instead of the wrapper."),
            (100, "decision_rule", " Launch regardless of either metric."),
            (100, "decision_rule", " Otherwise switch automatically."),
            (100, "proposed_change", " This is guaranteed to raise orders."),
            (190, "proposed_change", " Switch from oolong to strawberries."),
        ]:
            with self.subTest(change=change):
                r, t = self.fixture(n)
                row = t["row"]
                if field == "rationale":
                    target = row
                elif field == "proposed_change":
                    target = row["creative_recommendations_json"][0]
                else:
                    target = row["comparisons_json"][0]
                target[field] += change
                self.reject(r, t)

    def test_valid_additional_context(self):
        r, t = self.fixture(107)
        c = t["row"]["comparisons_json"][0]
        c["finding"] += (
            " Treatment had 168 qualifying outcomes. The gain was 110%. We cannot promise higher sales in other markets."
        )
        self.audit.check(r, t)
        r, t = self.fixture(100)
        c = t["row"]["creative_recommendations_json"][0]
        c["proposed_change"] += (
            " Hold the CTA and placement constant. The edit may improve orders."
        )
        self.audit.check(r, t)

    def test_unmatched_benchmark_window(self):
        r, t = self.fixture(193)
        t["row"]["rationale"] = t["row"]["rationale"].replace(
            "Comparable historical CTR", "Matched outbound CTR"
        )
        with self.assertRaisesRegex(ValueError, "time window"):
            self.audit.check(r, t)

    def test_evidence_in_step_not_only_row(self):
        for tool in ("measure", "compare"):
            r, t = self.fixture(107)
            item = next(s for s in t["steps"] if s["tool"] == tool)
            item["result"] = deepcopy(item["result"])
            if tool == "measure":
                item["result"][0]["qualifying_outcomes"] = 901
            else:
                item["result"][0]["finding"] += " The treatment lifted sales by 800%."
            self.reject(r, t)

    def test_no_button_is_a_control(self):
        _, t = self.fixture(513)
        self.assertIn(
            "without a CTA button",
            t["row"]["creative_recommendations_json"][0]["proposed_change"],
        )
        r, t = self.fixture(190)
        controls = t["row"]["comparisons_json"][0]["held_fixed"]
        self.assertIn("no CTA button in either arm", controls)
        controls[controls.index("no CTA button in either arm")] = "CTA Buy Now"
        self.reject(r, t)
