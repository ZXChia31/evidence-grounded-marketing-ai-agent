import json
import time
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from evidence import HERE, Repository, requests
from provider import authorize, Disabled, Gateway, Gemini
from agent import dispatch, run_case
from policy import Local, INTENT


class Policy(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((HERE / "config.example.json").read_text())
        self.cfg.update(
            enabled=True,
            independent_free_project_check=True,
            data_transfer_permitted=True,
            quota_checked=True,
            verified_until_utc=time.time() + 1800,
        )
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "ledger"

    def test_policy(self):
        for text, want in [
            ("benchmark peer engagement", "benchmark"),
            ("test experiment proposal design", "design"),
            ("review audit cohort failure", "quality"),
        ]:
            self.assertEqual(Local().infer(INTENT, text), want)
        r = requests()[0]
        with patch("http.client.HTTPSConnection", side_effect=AssertionError):
            trace = run_case(r, Repository())
        self.assertEqual(trace["steps"][-1]["tool"], "validate")
        self.assertTrue(all(c["model"].startswith("local") for c in trace["calls"]))

    def test_schema(self):
        for name, args in [
            ("shell", {}),
            ("measure", {"case_id": "other"}),
            ("measure", []),
            ("measure", {"sql": "bad"}),
        ]:
            with self.assertRaises(ValueError):
                dispatch(["measure"], name, args)

    def test_disabled(self):
        for key in [
            "enabled",
            "quota_checked",
            "data_transfer_permitted",
            "independent_free_project_check",
            "verified_until_utc",
        ]:
            with self.assertRaises(Disabled):
                authorize(dict(self.cfg, **{key: False}))
        with self.assertRaises(Disabled):
            authorize(dict(self.cfg, models={"other": {}}))

    def test_429(self):
        def mock(*a):
            return 429, "10", {}

        for _ in range(2):
            g = Gateway(self.path, self.cfg, mock)
            with self.assertRaises(Disabled):
                g.invoke({}, "sample")
            self.assertEqual(
                g.db.execute("select count(*) from calls").fetchone()[0], 1
            )
            g.db.close()

    def test_retry(self):
        clock = [time.time()]

        def pause(n):
            clock[0] += n

        def mock(*a):
            return (
                (503, "4", {})
                if clock[0] - start < 4
                else (
                    200,
                    None,
                    {"usageMetadata": dict(promptTokenCount=2, totalTokenCount=5)},
                )
            )

        start = clock[0]
        with patch("provider.time.time", side_effect=lambda: clock[0]):
            g = Gateway(self.path, self.cfg, mock, pause)
            _, usage = g.invoke({}, "development")
            self.assertEqual(usage["output_tokens"], 3)
            self.assertEqual(usage["retries"], 1)
            self.assertEqual(
                g.db.execute("select status from calls order by rowid").fetchall(),
                [(503,), (200,)],
            )
            g.db.close()

    def test_limits(self):
        cfg = self.cfg
        g = Gateway(self.path, cfg, lambda *a: None)
        model = next(iter(cfg["models"]))
        with self.assertRaises(Disabled):
            g.reserve(model, "scored", 50000, 0)
        for i in range(5):
            g.reserve(model, "development", 15, 0)
            g.db.execute("update calls set status=200")
            g.db.commit()
        with self.assertRaises(Disabled):
            g.reserve(model, "sample", 15, 0)
        g.db.close()

    def test_malformed_and_signatures(self):
        class Mock:
            replies = []

            def invoke(self, packet, phase):
                self.replies.append(json.dumps(packet))
                call = dict(
                    functionCall=dict(name="measure", args={}),
                    thoughtSignature="fixture",
                )
                return {
                    "candidates": [{"content": {"role": "model", "parts": [call]}}]
                }, dict(input_tokens=1, output_tokens=2)

        m = Mock()
        model = Gemini(m, "sample")
        model.select({"measure": "count"}, "question", "obs")
        with self.assertRaises(Disabled):
            model.select({"validate": "check"}, "question", "obs")
        self.assertIn("thoughtSignature", m.replies[-1])
        self.assertEqual(len(m.replies), 3)
