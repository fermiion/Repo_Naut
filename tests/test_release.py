import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reponaut import github
from reponaut.advisor import panel, review
from reponaut.cli import dispatch, parser
from reponaut.config import Settings
from reponaut.index import inspect_source
from reponaut.isolation import PROBE, probe
from reponaut.repair import examples, propose
from reponaut.reviewer import inspect_patch
from reponaut.store import Store, encode


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config = root / "settings.toml"
        config.write_text('daily_requests=1\ncause_model="cause"\ntests_model="tests"\n')
        self.store = Store(root / "state", settings=Settings.load(config, {}))
        self.addCleanup(self.store.db.close)
        self.facts = {"threshold": 5, "original": ">", "candidate": ">=", "cases": []}
        cart = Path(__file__).resolve().parents[1] / "examples/cart"
        self.files = {p.name: p.read_bytes() for p in cart.glob("*.py")}
        self.spec = examples(self.files)[0]["spec"]

    def test_cart_trace(self):
        result, changes = propose(self.files, self.spec)
        self.assertEqual(result["cases"][0]["trace"]["total"], 4)
        self.assertEqual(result["cases"][0]["corrected_trace"]["total"], 10)
        self.assertIn(b"subtotal + 3", changes["checkout.py"])
        inspect_patch(self.files, changes, self.spec, result)
        self.assertEqual(
            propose({"checkout.py": changes["checkout.py"]}, self.spec)[0]["state"], "NO_MISMATCH"
        )

    def test_unsupported_expressions(self):
        for expr in ("print(x)", "x ** 100", "x // 0", "x * 99999999999999999", "x[0]"):
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                propose({"checkout.py": f"def due(x): return {expr}".encode()}, self.spec)

    def test_remainder(self):
        spec = dict(self.spec, cases=[[-1, 3], [6, 2], [10, 2]])
        result, changes = propose({"checkout.py": b"def due(x): return x // 4"}, spec)
        self.assertEqual(result["candidate"], "%")
        self.assertEqual(changes["checkout.py"], b"def due(x): return x % 4")

    def test_ambiguity(self):
        spec = dict(self.spec, cases=[[1, 1], [2, 2], [3, 3]])
        result, changes = propose({"checkout.py": b"def due(x): return x + 1 + 1"}, spec)
        self.assertIsNone(changes)
        self.assertEqual(result["state"], "INCONCLUSIVE")

    def test_routes(self):
        with patch("reponaut.advisor.review", return_value={"verdict": "agree"}) as vote:
            result = panel(self.facts, "ollama", "default", self.store)
        self.assertEqual([c.args[2] for c in vote.call_args_list], ["cause", "default", "tests"])
        self.assertEqual(result["models"]["tests"], "tests")

    def test_cached_requests_are_free(self):
        body = encode({"message": {"content": '{"verdict":"agree","reason":"ok"}'}})
        with patch("urllib.request.build_opener") as op:
            op.return_value.open.return_value = io.BytesIO(body)
            for _ in range(2):
                review(self.facts, "ollama", "a", self.store)
            with self.assertRaisesRegex(ValueError, "limit"):
                review(self.facts, "ollama", "b", self.store)
            op.return_value.open.assert_called_once()

    def test_failed_requests_count(self):
        with patch("urllib.request.build_opener") as op:
            op.return_value.open.side_effect = OSError("offline")
            with self.assertRaises(OSError):
                review(self.facts, "ollama", "a", self.store)
            with self.assertRaises(ValueError):
                self.store.reserve_request()

    def test_probe_command(self):
        compile(PROBE, "test_worker_policy.py", "exec")
        with patch(
            "reponaut.isolation.execute",
            return_value={"code": 0, "log": "Ran 1 test in 0s\nOK\nWORKER_POLICY_OK"},
        ) as worker:
            report = dispatch(parser().parse_args(["check-sandbox", "--image", "fixture"]))
            self.assertEqual(report["state"], "POLICY_CHECKED")
            worker.assert_called_once_with(
                {"test_worker_policy.py": PROBE}, "test_worker_policy.py", "fixture"
            )

    def test_missing_evidence(self):
        for log in ("OK", "WORKER_POLICY_OK", "Ran 1 test in 0s"):
            with (
                patch("reponaut.isolation.execute", return_value={"code": 0, "log": log}),
                self.assertRaises(ValueError),
            ):
                probe("fixture")

    def test_polling_stops_on_changed_head(self):
        args = parser().parse_args(
            ["--home", str(self.store.home), "monitor", "owner/repo", "1", "--polls", "3"]
        )
        states = [{"status": "WAITING", "head": sha} for sha in ("a", "b")]
        with patch.object(github, "monitor", side_effect=states), patch("time.sleep") as delay:
            status = dispatch(args)
        delay.assert_called_once_with(30)
        self.assertEqual(status["status"], "HEAD_CHANGED")
        self.assertEqual(len(self.store.audit(status["run"])["events"]), 2)

    def test_wraparound(self):
        findings = inspect_source(b"for k, x in enumerate(values):\n if values[k-1] == x: break")[
            "issues"
        ]
        self.assertEqual([(f["rule"], f["status"]) for f in findings], [("RN005", "SUSPECTED")])
        for source in [
            "for k, x in enumerate(values, 1):\n if values[k-1] == x: break",
            "for k, x in enumerate(values):\n if k and values[k-1] == x: break",
            "for k, x in enumerate(values):\n if other[k-1] == x: break",
            "for k, x in enumerate(values):\n if values[k+1] == x: break",
        ]:
            self.assertEqual(inspect_source(source.encode())["issues"], [])
