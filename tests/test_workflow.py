import io
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from reponaut import __version__, github, runner
from reponaut.advisor import review
from reponaut.cli import dispatch, main, parser
from reponaut.repair import contract, propose
from reponaut.store import Store, encode

BASE = Path(__file__).resolve().parents[1]
SPEC = BASE / "examples/contract.json"


class Workflow(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.root = self.tmp / "shop"
        self.home = self.tmp / "state"
        shutil.copytree(BASE / "examples/shop", self.root)
        self.store = Store(self.home)
        self.addCleanup(self.store.db.close)
        self.spec = contract(SPEC.read_bytes())

    def call(self, *args):
        return dispatch(parser().parse_args(["--home", str(self.home), *map(str, args)]))

    def repair(self, action="repair"):
        return self.call(action, self.root, "--contract", SPEC)

    def test_help_version(self):
        for args in ([], ["version"]):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(args), 0)
            self.assertIn("RepoNaut", out.getvalue())
        for arg, code in [("--version", 0), ("--help", 0), ("invalid", 2)]:
            result = subprocess.run(
                [sys.executable, "-m", "reponaut", arg], capture_output=True, check=False
            )
            self.assertEqual(result.returncode, code)
            if arg == "--version":
                self.assertIn(__version__.encode(), result.stdout)

    def test_scan_and_cache(self):
        first = self.call("analyze", self.root)
        self.assertEqual(first["cache_hits"], 0)
        self.assertEqual(first["graph"]["test_pricing.py"], ["pricing.py"])
        self.assertEqual(self.call("analyze", self.root)["cache_hits"], 2)
        self.assertEqual(len(self.call("search", self.root, "qualifies")["matches"]), 1)
        (self.root / "pricing.py").write_text("def changed(): pass")
        self.assertEqual(self.call("analyze", self.root)["cache_hits"], 1)
        self.assertFalse(self.call("search", self.root, "qualifies")["matches"])

    def test_ignore_and_no_execution(self):
        (self.root / ".gitignore").write_text("hidden.py\n")
        (self.root / "hidden.py").touch()
        (self.root / "link.py").symlink_to(SPEC)
        (self.root / "bad.py").write_text("if")
        (self.root / "danger.py").write_text(f"open({str(self.tmp / 'touched')!r},'w')")
        result = self.call("analyze", self.root)
        self.assertEqual(result["python_files"], 4)
        self.assertFalse((self.tmp / "touched").exists())
        self.assertIn("bad.py", result["parse_errors"])

    def test_findings(self):
        (self.root / "extra.py").write_text("def f(a=[]):\n assert (1, 2)\n return {1:0, 1:2/0}")
        items = self.call("discover", self.root)["findings"]
        self.assertEqual({x["rule"] for x in items}, {"RN001", "RN002", "RN003", "RN004"})
        self.assertTrue(all(x["status"] == "SUSPECTED" for x in items))
        self.assertEqual(items[0]["rule"], "RN002")

    def test_inside_home_denied(self):
        with self.assertRaises(ValueError):
            Store(self.root / "data", self.root)

    def test_bad_contracts(self):
        for spec in [
            [],
            {},
            dict(self.spec, file="../file.py"),
            dict(self.spec, function="a()"),
            dict(self.spec, cases=[[1, True]] * 3),
            dict(self.spec, cases=[[1, 0]] * 3),
        ]:
            with self.assertRaises(ValueError):
                contract(encode(spec))

    def test_repair_preserves_files(self):
        before = {p: p.read_bytes() for p in self.root.iterdir() if p.is_file()}
        result = self.repair()
        self.assertEqual(result["state"], "PATCH_GENERATED")
        self.assertEqual(self.call("report", result["run"]), result)
        self.assertIn("+    return total >= 100", self.call("patch", result["run"]))
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.iterdir() if p.is_file()})

    def test_correct_and_unsatisfiable(self):
        files = {"pricing.py": b"def qualifies(total): return total >= 100"}
        self.assertEqual(propose(files, self.spec)[0]["state"], "NO_MISMATCH")
        spec = dict(self.spec, cases=[[99, True], [100, True], [101, False]])
        self.assertEqual(propose(files, spec)[0]["state"], "INCONCLUSIVE")

    def test_all_operators(self):
        for op, expected in [
            ("<", [True, True, False]),
            ("<=", [True, False, False]),
            (">", [False, True, True]),
            (">=", [False, False, True]),
        ]:
            spec = dict(self.spec, cases=list(zip([99, 100, 101], expected)))
            report, changes = propose(
                {"pricing.py": f"def qualifies(x): return x {op} 100".encode()}, spec
            )
            self.assertEqual(report["state"], "PATCH_GENERATED")
            self.assertIn("test_reponaut_regression.py", changes)

    def test_audit(self):
        result = self.repair()
        self.assertTrue(self.call("audit")["events"])
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.db.execute("DELETE FROM events")
        self.store.db.rollback()
        (self.home / result["patch"]).write_text("corrupt")
        with self.assertRaises(ValueError):
            self.call("audit")

    def test_fail_closed(self):
        with patch("reponaut.runner.shutil.which", return_value=None):
            result = self.repair("run")
        self.assertEqual(result["state"], "BLOCKED")
        self.assertIn("Docker", result["reason"])
        with self.assertRaises(ValueError):
            github.preview(result, "owner/repo", "reponaut/test")

    def test_resume_rejects_changes(self):
        result = self.repair()
        (self.root / "extra.py").touch()
        resumed = self.call("resume", result["run"], "--image", "x")
        self.assertEqual(resumed["state"], "BLOCKED")
        self.assertIn("Changed snapshot", resumed["reason"])

    def test_false_success_rejected(self):
        with patch.object(
            runner, "execute", return_value={"code": 0, "log": "Ran 1 test in 0s\nOK"}
        ):
            result = self.repair("run")
        self.assertEqual(result["state"], "INCONCLUSIVE")
        self.assertIn("reproduction", result["reason"])

    def test_trusted_example_only(self):
        # Execute only the bundled, authored fixture. Never a CLI-selected repository.
        def trusted(files, pattern, image):
            with tempfile.TemporaryDirectory() as folder:
                for name, data in files.items():
                    Path(folder, name).write_bytes(data)
                proc = subprocess.run(
                    [sys.executable, "-B", "-m", "unittest", "discover", "-v", "-p", pattern],
                    cwd=folder,
                    capture_output=True,
                    check=False,
                    text=True,
                    timeout=10,
                )
                return {"code": proc.returncode, "log": proc.stderr}

        with patch.object(runner, "execute", trusted):
            result = self.repair("run")
        self.assertEqual(result["state"], "PATCH_VERIFIED", result)
        self.assertEqual([x["code"] for x in result["checks"].values()], [0, 1, 0, 0])

    def test_advisor_cache(self):
        data = {"verdict": "agree", "reason": "cases agree"}
        response = encode({"message": {"content": json.dumps(data)}})
        result = self.repair()
        with patch("urllib.request.build_opener") as client:
            client.return_value.open.return_value = io.BytesIO(response)
            for _ in range(2):
                self.assertEqual(review(result, "ollama", "example", self.store), data)
            self.assertEqual(client.return_value.open.call_count, 1)

    def test_changed_approval(self):
        result = self.repair()
        plan = {
            "action": "create-draft-pr",
            "repository": "owner/repo",
            "request": {"head": "reponaut/test"},
        }
        with patch.object(github, "preview", return_value=plan):
            approval = github.prepare(self.store, result, "owner/repo", "reponaut/test")["approval"]
        with (
            patch.object(github, "preview", return_value=dict(plan, head_sha="changed")),
            patch.object(github, "api") as api,
        ):
            with self.assertRaises(ValueError):
                github.publish(self.store, approval)
            api.assert_not_called()

    def test_autonomous_discovery(self):
        result = self.call("discover", self.root)
        self.assertEqual(result["contract_candidates"][0]["spec"], self.spec)
        self.assertEqual(self.call("repair", self.root)["patch"], self.repair()["patch"])

    def test_reject_arbitrary_doctest(self):
        (self.root / "pricing.py").write_text(
            'def qualifies(x):\n    """\n    >>> print(1)\n    True\n    """\n    return x > 0'
        )
        self.assertEqual(self.call("repair", self.root)["state"], "NO_SUPPORTED_FINDINGS")
