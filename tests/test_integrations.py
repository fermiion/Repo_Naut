import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reponaut import github, runner
from reponaut.store import Store


class Integrations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name))
        self.addCleanup(self.store.db.close)
        self.result = {
            "state": "PATCH_VERIFIED",
            "base": "a",
            "run": "abc",
            "file": "demo.py",
            "function": "example",
            "threshold": 5,
            "explanation": "test",
            "patch": "hash",
            "diff": "patch",
            "source_hashes": {"demo.py": "1"},
            "patched_hashes": {"demo.py": "2", "test_reponaut_regression.py": "3"},
        }
        self.store.record("abc", "PATCH_VERIFIED", self.result)
        self.posted = []

    def api(self, repo, path, payload=None):
        if payload:
            self.posted.append(payload)
            return {"html_url": "example", "head": {"sha": "b"}}
        if path.startswith("git/trees"):
            hashes = self.result["source_hashes" if "/a?" in path else "patched_hashes"]
            return {
                "truncated": False,
                "tree": [{"path": k, "sha": v, "mode": "100644"} for k, v in hashes.items()],
            }
        return {
            "": {"id": 1, "default_branch": "main", "archived": False},
            "commits/main": {"sha": "a"},
            "commits/reponaut/test": {"sha": "b"},
            "compare/a...b": {
                "status": "ahead",
                "files": [
                    {"filename": "demo.py", "status": "modified"},
                    {"filename": "test_reponaut_regression.py", "status": "added"},
                ],
            },
            "pulls?state=open&per_page=100": [],
            "issues?state=open&per_page=100": [],
        }[path]

    def test_publish_single_use(self):
        with patch.object(github, "api", self.api):
            plan = github.prepare(self.store, self.result, "owner/repo", "reponaut/test")
            self.assertFalse(self.posted)
            self.assertTrue(github.publish(self.store, plan["approval"])["head_matches"])
            with self.assertRaises(sqlite3.IntegrityError):
                github.publish(self.store, plan["approval"])
            self.assertEqual(len(self.posted), 1)
            self.assertTrue(self.posted[0]["draft"])

    def test_expired(self):
        with patch.object(github, "api", self.api):
            with patch("time.time", return_value=1):
                plan = github.prepare(self.store, self.result, "owner/repo", "reponaut/test")
            with self.assertRaises(ValueError):
                github.publish(self.store, plan["approval"])
            self.assertFalse(self.posted)

    def test_runner_permissions(self):
        with (
            patch("shutil.which", return_value="/usr/bin/docker"),
            patch("subprocess.Popen") as popen,
        ):
            import os

            read, write = os.pipe()
            with os.fdopen(write, "wb") as output:
                output.write(b"token=private_value")
            popen.return_value.stdout = os.fdopen(read, "rb")
            popen.return_value.returncode = 0
            response = runner.execute({}, "test*.py", "python@sha256:" + "a" * 64)
            self.assertNotIn("private_value", response["log"])
            cmd = popen.call_args.args[0]
            for arg in (
                "--network=none",
                "--read-only",
                "--cap-drop=ALL",
                "--pull=never",
                "--user=65534:65534",
                "--memory=512m",
                "--pids-limit=64",
            ):
                self.assertIn(arg, cmd)
            self.assertNotIn("--privileged", cmd)
            self.assertNotIn("-v", cmd)

    def test_unpinned_image(self):
        with patch("shutil.which", return_value="docker"), patch("subprocess.Popen") as popen:
            with self.assertRaises(ValueError):
                runner.execute({}, "test*.py", "python:latest")
            popen.assert_not_called()

    def test_isolated_bootstrap_with_empty_payload(self):
        # Only the fixed bootstrap runs. No source from the inspected repository.
        with tempfile.TemporaryDirectory() as folder:
            script = runner.BOOT.replace("'/tmp'", repr(folder))
            result = subprocess.run(
                ["python3", "-ISB", "-c", script, "test*.py"],
                input=b"{}",
                capture_output=True,
                check=False,
                timeout=10,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"Ran 0 tests", result.stderr)

    def test_branch_approval(self):
        result = dict(
            self.result,
            artifacts={path: self.store.put(b"pass\n") for path in self.result["patched_hashes"]},
        )
        self.store.record("abc", "PATCH_VERIFIED", result)

        def fake(repo, path, payload=None):
            if payload:
                self.posted.append(path)
            return {
                "": {
                    "id": 1,
                    "default_branch": "main",
                    "archived": False,
                    "permissions": {"push": True},
                },
                "commits/main": {"sha": "a", "commit": {"tree": {"sha": "tree"}}},
                "git/trees/a?recursive=1": {
                    "truncated": False,
                    "tree": [{"path": "demo.py", "sha": "1", "mode": "100644"}],
                },
                "git/matching-refs/heads/reponaut/test": [],
                "git/trees": {"sha": "newtree"},
                "git/commits": {"sha": "newhead"},
                "git/refs": {"ref": "refs/heads/reponaut/test"},
            }[path]

        with patch.object(github, "api", fake):
            plan = github.stage(self.store, result, "owner/repo", "reponaut/test")
            self.assertFalse(self.posted)
            response = github.publish(self.store, plan["approval"])
            self.assertEqual(response["head"], "newhead")
            self.assertEqual(self.posted, ["git/trees", "git/commits", "git/refs"])

    def test_fork_bound_to_approval(self):
        meta = {
            "id": 2,
            "full_name": "user/repo",
            "parent": {"id": 1},
            "fork": True,
            "owner": {"login": "user"},
            "archived": False,
        }

        def fake(repo, path, payload=None):
            if repo == "user/repo" and not path:
                return meta
            return self.api(repo, path, payload)

        with patch.object(github, "api", fake):
            plan = github.prepare(
                self.store, self.result, "owner/repo", "reponaut/test", "user/repo"
            )
            self.assertEqual(plan["plan"]["request"]["head"], "user:reponaut/test")
            meta["parent"] = {"id": 3}
            with self.assertRaisesRegex(ValueError, "fork"):
                github.publish(self.store, plan["approval"])
            self.assertFalse(self.posted)
