"""Failure handling at repository, model and CLI boundaries."""

import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from reponaut import advisor, github
from reponaut.cli import main
from reponaut.index import revision
from reponaut.store import Store, encode


class QualityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.store = Store(self.root / "data")
        self.addCleanup(self.store.db.close)
        self.result = {
            "threshold": 5,
            "original": "<",
            "candidate": "<=",
            "cases": [{"input": 5, "before": False, "after": True, "expected": True}],
        }

    def test_loose_and_packed_refs(self):
        git = self.root / ".git"
        branch = git / "refs/heads/main"
        branch.parent.mkdir(parents=True)
        head = git / "HEAD"
        self.assertIsNone(revision(self.root))
        head.write_text("ref: refs/heads/main\n")
        self.assertIsNone(revision(self.root))
        packed = git / "packed-refs"
        packed.write_text("junk refs/heads/main\n")
        self.assertIsNone(revision(self.root))
        packed.write_text("# comment\n" + "b" * 40 + " refs/heads/main\n")
        self.assertEqual(revision(self.root), "b" * 40)
        branch.write_text("a" * 40)
        self.assertEqual(revision(self.root), "a" * 40)
        head.write_text("c" * 64)
        self.assertEqual(revision(self.root), "c" * 64)
        head.write_text("ref: refs/heads/../../outside")
        self.assertIsNone(revision(self.root))

    def test_model_rejects_invalid_data(self):
        for body in (b"x" * 32769, b"{}", encode({"message": {"content": "{}"}})):
            with patch("urllib.request.build_opener") as opener, self.assertRaises(ValueError):
                opener.return_value.open.return_value = io.BytesIO(body)
                advisor.review(self.result, "ollama", "demo", self.store)
        self.assertEqual(self.store.usage(), [])

    def test_rate_limit_and_blind_review(self):
        answer = {"message": {"content": json.dumps({"verdict": "agree", "reason": "ok"})}}
        with patch("urllib.request.build_opener") as opener, patch("time.sleep") as sleep:
            client = opener.return_value
            client.open.side_effect = [
                HTTPError("local", 429, "limit", {}, None),
                io.BytesIO(encode(answer)),
            ]
            result = advisor.review(self.result, "ollama", "demo", self.store, role="cause")
            self.assertEqual(result["verdict"], "agree")
            sleep.assert_called_once()
            self.assertNotIn(b"candidate", client.open.call_args.args[0].data)
            self.assertNotIn(b"after", client.open.call_args.args[0].data)

    def test_provider_validation(self):
        with (
            patch.dict("os.environ", {}, clear=True),
            patch("urllib.request.build_opener") as opener,
        ):
            for provider, model in [("unknown", "demo"), ("openai", "demo"), ("ollama", "")]:
                with self.assertRaises(ValueError):
                    advisor.review(self.result, provider, model, self.store)
            self.result["cases"] *= 500
            with self.assertRaisesRegex(ValueError, "budget"):
                advisor.review(self.result, "ollama", "demo", self.store)
            opener.assert_not_called()

    def test_gh_request(self):
        with patch("subprocess.run") as run:
            with self.assertRaises(ValueError):
                github.api("../foo", "pulls")
            run.assert_not_called()
            run.return_value = subprocess.CompletedProcess([], 0, b'{"number":2}')
            result = github.api("owner/repo", "pulls", {"draft": True})
            self.assertEqual(result["number"], 2)
            self.assertEqual(json.loads(run.call_args.kwargs["input"]), {"draft": True})
            self.assertIn("POST", run.call_args.args[0])
            run.return_value = subprocess.CompletedProcess([], 1, b"")
            with self.assertRaisesRegex(ValueError, "GitHub request failed"):
                github.api("owner/repo", "pulls")

    def test_cli_output_and_error(self):
        output, error = io.StringIO(), io.StringIO()
        opts = ["--home", str(self.root / "home"), "--json"]
        with redirect_stderr(error), redirect_stdout(output):
            self.assertEqual(main([*opts, "usage"]), 0)
            self.assertEqual(main([*opts, "report", "missing"]), 2)
        self.assertEqual(json.loads(output.getvalue()), {"usage": []})
        self.assertIn("Unknown run", json.loads(error.getvalue())["error"])
