import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reponaut import runner
from reponaut.oracle import observations
from reponaut.repair import examples, propose
from reponaut.reviewer import REGRESSION, inspect_patch


class OracleTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / "examples/parcel"
        self.files = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*.py")}
        self.found = examples(self.files)[0]
        self.spec = self.found["spec"]
        self.report, self.changes = propose(self.files, self.spec)
        self.report["contract_source"] = self.found["sources"]
        self.report["failing_sources"] = self.found["failing_sources"]

    def test_nested_alias(self):
        self.assertEqual(self.spec["file"], "shipping/rules.py")
        self.assertEqual(self.spec["cases"], [[499, False], [500, True], [501, True]])
        review = inspect_patch(self.files, self.changes, self.spec, self.report)
        self.assertEqual(review["assertions"], 3)

    def test_conflict(self):
        self.files["test_other.py"] = (
            b"from shipping.rules import free_delivery\ndef test_other(): assert free_delivery(500) == False"
        )
        self.assertEqual(examples(self.files), [])

    def test_indirect_values_and_shadowing(self):
        for line in [
            "assert f(1) == other()",
            "assert f(do()) == True",
            "f = lambda x: x; assert f(5) is True",
        ]:
            files = {"a.py": b"", "test_a.py": f"from a import f\ndef test_a(): {line}".encode()}
            self.assertFalse(list(observations(files)))

    def test_review_rejects_weakened_test(self):
        self.changes[REGRESSION] = self.changes[REGRESSION].replace(
            b"predicate(value)", b"expected"
        )
        with self.assertRaisesRegex(ValueError, "deviates"):
            inspect_patch(self.files, self.changes, self.spec, self.report)

    def test_review_rejects_extra_source(self):
        self.changes[self.spec["file"]] += b"\nextra = 1"
        with self.assertRaisesRegex(ValueError, "outside operator"):
            inspect_patch(self.files, self.changes, self.spec, self.report)

    def test_unrelated_failure(self):
        check = {
            "code": 1,
            "log": 'File "/tmp/test_other.py", line 1, in test_other\nAssertionError: x\n'
            "Ran 3 tests in 0s\nFAILED (failures=1)",
        }
        with patch.object(runner, "execute", return_value=check):
            runner.verify(self.files, self.changes, "fixture", self.report, lambda stage: None)
        self.assertEqual(self.report["state"], "INCONCLUSIVE")

    def test_bundled_failing_baseline(self):
        def trusted(snapshot, pattern, image):
            with tempfile.TemporaryDirectory() as tmp:
                for name, data in snapshot.items():
                    path = Path(tmp, name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                boot = runner.BOOT.replace("'/tmp'", repr(tmp))
                proc = subprocess.run(
                    [sys.executable, "-ISB", "-c", boot, pattern],
                    input=b"{}",
                    cwd=tmp,
                    capture_output=True,
                    check=False,
                    timeout=10,
                )
                return {
                    "code": proc.returncode,
                    "log": proc.stderr.decode()
                    .replace(str(Path(tmp).resolve()), "/tmp")
                    .replace(tmp, "/tmp"),
                }

        with patch.object(runner, "execute", trusted):
            runner.verify(self.files, self.changes, "fixture", self.report, lambda stage: None)
        self.assertEqual(self.report["state"], "PATCH_VERIFIED", self.report)
        self.assertEqual([c["code"] for c in self.report["checks"].values()], [1, 1, 0, 0])

    def test_panel_disagreement(self):
        from reponaut.advisor import panel

        votes = [{"verdict": v, "reason": "fixture"} for v in ("agree", "agree", "unsure")]
        with patch("reponaut.advisor.review", side_effect=votes) as model:
            decision = panel(self.report, "ollama", "fixture", None)
        self.assertEqual(decision["verdict"], "unsure")
        self.assertEqual(
            [c.kwargs["role"] for c in model.call_args_list], ["cause", "repair", "tests"]
        )

    def test_disagreement_cannot_be_resumed(self):
        from reponaut.cli import dispatch, parser

        root = Path(__file__).resolve().parents[1] / "examples/parcel"
        with tempfile.TemporaryDirectory() as state:

            def run(*args):
                return dispatch(parser().parse_args(["--home", state, *args]))

            with (
                patch("reponaut.cli.panel", return_value={"verdict": "unsure"}),
                patch("reponaut.cli.verify") as verify,
            ):
                result = run(
                    "run", str(root), "--provider", "ollama", "--model", "fixture", "--panel"
                )
                self.assertEqual(result["state"], "INCONCLUSIVE")
                with self.assertRaises(ValueError):
                    run("resume", result["run"], "--image", "fixture")
                verify.assert_not_called()

    def test_guidance_enforced(self):
        from reponaut.github import check_guidance
        from reponaut.index import scan
        from reponaut.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "repo"
            root.mkdir()
            (root / "CONTRIBUTING.md").write_text("We do not accept AI-generated pull requests.")
            store = Store(Path(tmp) / "state")
            try:
                report, _ = scan(root, store)
            finally:
                store.db.close()
            policy = report["policies"][0]
            tree = {"truncated": False, "tree": [{"path": policy["path"], "sha": policy["blob"]}]}
            with self.assertRaisesRegex(ValueError, "restricts"):
                check_guidance(report, tree)
            tree["tree"][0]["sha"] = "changed"
            with self.assertRaisesRegex(ValueError, "changed"):
                check_guidance(report, tree)

    def test_anchor(self):
        from reponaut.cli import dispatch, parser

        with tempfile.TemporaryDirectory() as tmp:

            def run(*args):
                return dispatch(parser().parse_args(["--home", tmp, *args]))

            root = str(Path(__file__).resolve().parents[1] / "examples/parcel")
            run("analyze", root)
            head = run("audit")["head"]
            run("analyze", root)
            self.assertNotEqual(run("audit", "--anchor", head)["head"], head)
            with self.assertRaises(ValueError):
                run("audit", "--anchor", "f" * 64)
