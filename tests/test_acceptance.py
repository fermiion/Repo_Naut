"""Offline acceptance tests. Only execute fixtures maintained in this project."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from reponaut import github, runner
from reponaut.cli import main
from reponaut.config import Settings
from reponaut.lifecycle import validate
from reponaut.repair import contract, examples, propose
from reponaut.store import encode

ROOT = Path(__file__).resolve().parents[1]


class Acceptance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.config = self.tmp / "operator.toml"

    def test_settings(self):
        self.config.write_text('timeout=35\nhome="fallback"\nmodel="small"')
        settings = Settings.load(self.config, {"REPONAUT_HOME": "override"})
        self.assertEqual(
            (settings.timeout, settings.home, settings.model), (35, "override", "small")
        )

    def test_invalid_settings(self):
        for value in (
            "timeout=true",
            "max_output=3000000",
            "provider='remote'",
            "model=0",
            "home=''",
        ):
            self.config.write_text(value)
            with self.assertRaises(ValueError):
                Settings.load(self.config, {})

    def test_transition_guards(self):
        for a, b in [
            (None, "PATCH_VERIFIED"),
            ("INDEXED", "SUITE"),
            ("BLOCKED", "BASELINE"),
            ("PATCH_GENERATED", "PATCH_VERIFIED"),
            ("PATCH_VERIFIED", "STARTED"),
        ]:
            with self.assertRaises(ValueError):
                validate(a, b)

    def test_traces_and_guidance(self):
        root = self.tmp / "repo"
        root.mkdir()
        (root / "CONTRIBUTING.md").write_text("Please add tests.\nOther text")
        (root / "maths.py").write_text("def a(): return b()")
        output, err = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(err):
            code = main(["--home", str(self.tmp / "state"), "--verbose", "analyze", str(root)])
        self.assertEqual(code, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["calls"]["maths.py"]["a:1"], ["b"])
        self.assertEqual(report["policies"][0]["review_lines"], ["Please add tests."])
        self.assertEqual(
            [json.loads(e)["stage"] for e in err.getvalue().splitlines()], ["STARTED", "INDEXED"]
        )

    def test_ambiguous_arithmetic(self):
        spec = contract(
            encode({"file": "a.py", "function": "f", "cases": [[1, 1], [2, 2], [3, 3]]})
        )
        report, changes = propose({"a.py": b"def f(x): return x * 0"}, spec)
        self.assertEqual(report["state"], "INCONCLUSIVE")
        self.assertIsNone(changes)

    def test_mixed_output_rejected(self):
        with self.assertRaises(ValueError):
            contract(
                encode({"file": "a.py", "function": "f", "cases": [[1, 1], [2, 2], [3, True]]})
            )

    def test_fee_fixture(self):
        files = {p.name: p.read_bytes() for p in (ROOT / "examples/fees").glob("*.py")}
        result, changes = propose(files, examples(files)[0]["spec"])
        self.assertEqual(result["candidate_mismatches"], {"+": 0, "*": 3})
        self.assertIn(b"return cost + 5", changes["fees.py"])

        def trusted(snapshot, pattern, image):
            with tempfile.TemporaryDirectory() as tmp:
                for name, content in snapshot.items():
                    Path(tmp, name).write_bytes(content)
                proc = subprocess.run(
                    [
                        sys.executable,
                        "-ISB",
                        "-c",
                        runner.BOOT.replace("'/tmp'", repr(tmp)),
                        pattern,
                    ],
                    cwd=tmp,
                    input=b"{}",
                    capture_output=True,
                    check=False,
                    timeout=10,
                )
                return {"code": proc.returncode, "log": proc.stderr.decode()}

        with patch.object(runner, "execute", trusted):
            runner.verify(files, changes, "fixture", result, lambda stage: None)
        self.assertEqual(result["state"], "PATCH_VERIFIED", result)

    def test_truncated_pagination(self):
        with patch.object(github, "api", return_value=[{}] * 100), self.assertRaises(ValueError):
            github.pages("demo/shop", "issues")

    def test_monitor_paging(self):
        pr = {"head": {"sha": "abc"}, "state": "open", "html_url": "example"}
        passed = {"name": "ok", "status": "completed", "conclusion": "success"}
        failed = {"name": "build", "status": "completed", "conclusion": "failure"}
        reviews = [{"user": {"login": "tester"}, "state": "CHANGES_REQUESTED"}]
        with patch.object(
            github,
            "api",
            side_effect=[pr, {"check_runs": [passed] * 100}, {"check_runs": [failed]}, reviews],
        ) as api:
            status = github.monitor("demo/shop", 1)
        self.assertIn("page=2", api.call_args_list[2].args[1])
        self.assertEqual(status["failed"], ["build"])
        self.assertEqual(status["changes_requested"], ["tester"])
        self.assertEqual(status["status"], "REVIEW_REQUIRED")

    def test_no_checks_is_waiting(self):
        pr = {"head": {"sha": "abc"}, "state": "open", "html_url": "example"}
        with patch.object(github, "api", side_effect=[pr, {"check_runs": []}, []]):
            self.assertEqual(github.monitor("demo/shop", 2)["status"], "WAITING")

    def test_provider_accounting_and_cache(self):
        from reponaut.advisor import PROVIDERS, review
        from reponaut.store import Store

        store = Store(self.tmp / "data")
        self.addCleanup(store.db.close)
        result = {"threshold": 42, "original": ">", "candidate": ">=", "cases": []}
        answer = {
            "choices": [{"message": {"content": '{"verdict":"agree","reason":"ok"}'}}],
            "usage": {"prompt_tokens": 140, "completion_tokens": 12},
        }
        for provider, (url, key) in PROVIDERS.items():
            if not key or not url:
                continue
            with (
                patch.dict(os.environ, {key: "fixture"}),
                patch("urllib.request.build_opener") as opener,
            ):
                opener.return_value.open.return_value = io.BytesIO(encode(answer))
                for _ in range(2):
                    review(result, provider, "test", store)
                opener.return_value.open.assert_called_once()
                self.assertEqual(opener.return_value.open.call_args.args[0].full_url, url)
        self.assertEqual(len(store.usage()), 5)
        self.assertTrue(
            all(row["input_tokens"] == 140 and row["responses"] == 1 for row in store.usage())
        )

    def test_paired_benchmark(self):
        from benchmarks.evaluate import evaluate

        report = evaluate(ROOT / "examples/manifest.json")
        self.assertEqual(report["exact_repairs"], 2)
        self.assertEqual(report["false_positive_rate"], 0)
        self.assertEqual(report["recall"], 1)

    def test_worker_rejects_large_output(self):
        limits = runner.LIMITS.set(Settings(max_output=1024))
        self.addCleanup(runner.LIMITS.reset, limits)
        with patch("shutil.which", return_value="docker"), patch("subprocess.Popen") as popen:
            read, write = os.pipe()
            with os.fdopen(write, "wb") as pipe:
                pipe.write(b"x" * 1025)
            popen.return_value.stdout = os.fdopen(read, "rb")
            with self.assertRaisesRegex(ValueError, "output budget"):
                runner.execute({}, "test*.py", "python@sha256:" + "a" * 64)
