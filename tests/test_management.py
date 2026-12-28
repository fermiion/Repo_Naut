import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from reponaut import cli, runner
from reponaut.management import shorthand
from reponaut.store import Store, encode


class Controls(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name) / "state"
        self.target = Path(__file__).resolve().parents[1] / "examples/shop"
        self.argv = ["--home", str(self.state)]
        self.parser = cli.parser()

    def call(self, *args):
        return cli.dispatch(self.parser.parse_args([*self.argv, *map(str, args)]))

    def test_init_does_not_overwrite(self):
        path = Path(self.call("init")["example"])
        path.write_text("custom")
        self.call("init")
        self.assertEqual(path.read_text(), "custom")
        self.assertEqual(self.call("doctor")["audit_head"], "")
        self.assertEqual(self.call("config")["home"], str(self.state.resolve()))

    def test_defects(self):
        with self.assertRaisesRegex(ValueError, "discover"):
            self.call("defects", "list")
        d = self.call("discover", self.target)
        item = self.call("defects", "list")["defects"][0]
        self.assertEqual(item["status"], "SUSPECTED")
        full = self.call("defects", "inspect", item["id"], "--run", d["run"])
        self.assertEqual(full["defect"]["spec"]["function"], "qualifies")
        with self.assertRaisesRegex(ValueError, "Unknown defect"):
            self.call("defects", "inspect", "invalid")
        with self.assertRaisesRegex(ValueError, "completed discovery"):
            self.call("defects", "list", "--run", self.call("analyze", self.target)["run"])

    def test_cache_and_status(self):
        run = self.call("repair", self.target)["run"]
        original = self.call("patch", run)
        self.assertGreater(self.call("cache", "clear")["cleared"], 0)
        self.assertEqual(self.call("patch", run), original)
        self.assertEqual(
            self.call("status", run)["timeline"], ["STARTED", "INDEXED", "PATCH_GENERATED"]
        )
        with self.assertRaisesRegex(ValueError, "No pending"):
            self.call("cancel", run)

    def test_cancel_from_second_connection(self):
        def stopped(*args):
            store = Store(self.state)
            try:
                first = store.audit()["events"][0]["run"]
                reply = self.call("cancel", first)
                self.assertTrue(self.call("status", first)["cancel_requested"])
                self.assertEqual(reply["state"], "CANCELLATION_REQUESTED")
            finally:
                store.db.close()
            return {"code": 0, "log": "Ran 2 tests in 0s\nOK"}

        with patch.object(runner, "execute", side_effect=stopped) as mock:
            result = self.call("run", self.target, "--image", "fixture")
        self.assertEqual(mock.call_count, 1)
        self.assertEqual(result["state"], "CANCELLED")
        self.assertEqual(self.call("status", result["run"])["checkpoint"], "CANCELLED")

    def test_verify_rescans(self):
        run = self.call("repair", self.target)["run"]
        with patch.object(runner, "execute", side_effect=ValueError("unavailable")):
            child = self.call("verify", run, "--image", "fixture")
        self.assertEqual(child["state"], "BLOCKED")
        self.assertEqual(child["parent"], run)
        self.assertEqual(child["reason"], "unavailable")
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(ValueError, "image"):
            self.call("verify", run)

    def test_models_no_secret_or_cache(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "private-value"}):
            models = self.call("models", "list")
            self.assertNotIn("private-value", str(models))
            self.assertEqual(len(models["models"]), 6)
        body = encode({"message": {"content": '{"verdict":"agree","reason":"ok"}'}})
        with patch("urllib.request.build_opener") as client:
            client.return_value.open.side_effect = [io.BytesIO(body), io.BytesIO(body)]
            for _ in range(2):
                self.assertEqual(
                    self.call("models", "test", "--model", "sample")["response"]["verdict"], "agree"
                )
            self.assertEqual(client.return_value.open.call_count, 2)

    def test_shorthand(self):
        self.assertEqual(
            shorthand(["--config", "/a/b", "--json", "./pkg"]),
            ["--config", "/a/b", "--json", "run", "./pkg"],
        )
        with (
            patch.object(runner, "execute", side_effect=ValueError("unavailable")),
            redirect_stdout(io.StringIO()) as stream,
        ):
            self.assertEqual(
                cli.main([*self.argv, "--json", str(self.target), "--image", "fixture"]), 1
            )
        self.assertEqual(json.loads(stream.getvalue())["operation"], "run")
        with patch.object(cli, "probe", return_value={"state": "checked"}):
            self.assertEqual(self.call("sandbox", "check", "--image", "x")["state"], "checked")

    def test_report(self):
        result = self.call("repair", self.target)
        report = self.call("report", result["run"], "--markdown")
        self.assertIn("| 100 | True | False | True |", report)
        self.assertIn(result["patch"], report)
        self.assertEqual(report, self.call("report", result["run"], "--markdown"))
        scan = self.call("discover", self.target)
        self.assertIn("Repair candidates 1", self.call("report", scan["run"], "--markdown"))

    def test_policy_precedes_source_loading(self):
        from reponaut.policy import PREFLIGHT

        compile(PREFLIGHT + runner.BOOT, "worker", "exec")
        self.assertIn("WorkerPolicy('test_limits').test_limits()", PREFLIGHT)
        with patch("shutil.which", return_value="docker"), patch("subprocess.Popen") as child:
            with self.assertRaisesRegex(ValueError, "pinned"):
                runner.execute({}, "test*.py", "-bad@sha256:" + "a" * 64)
            child.assert_not_called()

    def test_metrics(self):
        self.assertIsNone(self.call("metrics")["verification_rate"])
        self.call("repair", self.target)
        with patch.object(
            runner, "execute", return_value={"code": 0, "log": "Ran 1 test in 0s\nOK"}
        ):
            item = self.call("run", self.target, "--image", "fixture")
        metrics = self.call("metrics")
        self.assertEqual(metrics["workflows"], 2)
        self.assertEqual(metrics["verification_attempts"], 1)
        self.assertEqual(metrics["reproduction_rate"], 0)
        self.assertIn("Worker exit codes", self.call("report", item["run"], "--markdown"))
