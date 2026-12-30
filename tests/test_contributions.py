import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reponaut import cli, github
from reponaut.store import Store


class Permissions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.addCleanup(self.store.db.close)
        self.result = {
            "run": "run1",
            "state": "PATCH_VERIFIED",
            "patch": "test",
            "diff": "diff",
            "base": "trusted",
            "source_hashes": {"x.py": "old"},
        }
        self.store.record("run1", "PATCH_VERIFIED", self.result)
        self.meta = {
            "name": "demo",
            "id": 4,
            "private": False,
            "default_branch": "main",
            "archived": False,
            "license": {"spdx_id": "MIT"},
        }
        self.writes = []
        self.login = patch(
            "subprocess.run", return_value=subprocess.CompletedProcess([], 0, "person\n", "")
        )
        self.login.start()
        self.addCleanup(self.login.stop)
        api = patch.object(github, "api", self.api)
        api.start()
        self.addCleanup(api.stop)

    def api(self, repo, key, payload=None):
        if payload:
            self.writes.append((repo, key, payload))
        return {
            "": self.meta,
            "commits/main": {"sha": "trusted"},
            "git/trees/trusted?recursive=1": {
                "truncated": False,
                "tree": [{"path": "x.py", "sha": "old"}],
            },
            "forks": {"full_name": "person/demo", "html_url": "new"},
        }[key]

    def call(self, *cmd):
        return cli.dispatch(cli.parser().parse_args(["--home", str(self.store.home), *cmd]))

    def plan(self):
        return self.call("fork", "run1", "--github", "source/demo", "--destination", "person/demo")

    def test_fork_requires_exact_plan(self):
        info = self.plan()
        self.assertEqual(info["plan"]["license"], "MIT")
        self.assertEqual(self.writes, [])
        self.meta["id"] = 5
        with self.assertRaisesRegex(ValueError, "Changed"):
            self.call("publish", "--approve", info["approval"])
        self.assertEqual(self.writes, [])

    def test_consumption(self):
        token = self.plan()["approval"]
        self.assertEqual(self.call("publish", "--approve", token)["state"], "FORK_REQUESTED")
        with self.assertRaises(sqlite3.IntegrityError):
            self.call("publish", "--approve", token)
        self.assertEqual(
            self.writes, [("source/demo", "forks", {"name": "demo", "default_branch_only": True})]
        )

    def test_revoke(self):
        token = self.plan()["approval"]
        self.assertEqual(self.call("revoke", token)["state"], "REVOKED")
        with self.assertRaises(sqlite3.IntegrityError):
            self.call("publish", "--approve", token)
        self.assertEqual(self.writes, [])

    def test_restrictions(self):
        with self.assertRaisesRegex(ValueError, "destination"):
            github.fork_plan(self.result, "source/demo", "other/demo")
        self.meta["private"] = True
        with self.assertRaisesRegex(ValueError, "public"):
            self.plan()

    def test_details(self):
        results = [
            {"state": "open", "head": {"sha": "tip"}, "html_url": "test"},
            {
                "check_runs": [
                    {"id": 12, "name": "CI", "status": "completed", "conclusion": "failure"}
                ]
            },
            [],
            [{"user": {"login": "user"}, "body": "Please stop automation."}],
            [],
            [{"message": "AssertionError in tests/test_math.py", "start_line": 12}],
        ]
        with patch.object(github, "api", side_effect=results):
            report = self.call("monitor", "source/demo", "2", "--details", "--polls", "3")
        self.assertEqual(report["status"], "STOP_REQUESTED")
        self.assertEqual(report["annotations"][0]["classification"], "TEST")
        self.assertEqual(github.classify("Network outage"), "INFRASTRUCTURE")
        self.assertEqual(github.classify("unrelated"), "UNCLASSIFIED")

    def test_local_contribution(self):
        sample = Path(__file__).resolve().parents[1] / "examples/fees"
        with patch("reponaut.runner.execute", side_effect=ValueError("no worker")):
            self.assertEqual(self.call("contribute", str(sample))["state"], "BLOCKED")
        with patch.object(cli, "workflow", return_value=self.result):
            self.assertIn("next_action", self.call("contribute", str(sample)))
            with patch.object(github, "stage", return_value={"approval": "required"}) as stage:
                self.call(
                    "contribute",
                    str(sample),
                    "--github",
                    "source/demo",
                    "--branch",
                    "reponaut/test",
                )
                stage.assert_called_once()
        self.assertFalse(self.writes)

    def test_passing_job_can_have_deprecation_warning(self):
        check = {
            "id": 21,
            "name": "unit",
            "status": "completed",
            "conclusion": "success",
            "output": {"annotations_count": 1},
        }
        warning = {
            "annotation_level": "warning",
            "message": "Node.js 20 is deprecated.",
            "path": ".github",
        }
        responses = [
            {"state": "open", "head": {"sha": "tip"}, "html_url": "link"},
            {"check_runs": [check]},
            [],
            [],
            [],
            [warning],
        ]
        with patch.object(github, "api", side_effect=responses) as requests:
            report = github.monitor("source/demo", 1, details=True)
        self.assertEqual(requests.call_args.args[1], "check-runs/21/annotations?per_page=20")
        self.assertEqual(report["status"], "CHECKS_COMPLETE")
        self.assertEqual(report["annotations"][0]["level"], "warning")
        self.assertEqual(report["annotations"][0]["classification"], "DEPRECATION")
        self.assertFalse(report["annotations_truncated"])

    def test_annotation_budget_keeps_failed_jobs_first(self):
        checks = [
            {"id": i, "name": "lint", "conclusion": "success", "output": {"annotations_count": 32}}
            for i in range(7)
        ]
        checks.append({"id": 100, "name": "build", "conclusion": "failure"})
        with patch.object(
            github, "api", side_effect=[[], [], [{"message": "Test failure"}], [], [], [], []]
        ) as api:
            report = github.feedback("source/demo", 1, checks, [])
        self.assertEqual(api.call_count, 7)
        self.assertEqual(report["annotations"][0]["check"], "build")
        self.assertTrue(report["annotations_truncated"])
