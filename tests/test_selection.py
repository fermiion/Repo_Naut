"""Choosing a repair cannot silently switch to a different snapshot."""

import tempfile
import unittest
from pathlib import Path

from reponaut.cli import dispatch, parser
from reponaut.repair import propose


class SelectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "repo"
        self.root.mkdir()
        for name, op in [("a", "=="), ("b", "!=")]:
            values = [True, False, True] if op == "==" else [False, True, False]
            doc = "\n".join(f">>> f({i})\n{v}" for i, v in enumerate(values))
            (self.root / f"{name}.py").write_text(
                f'def f(x):\n    """{doc}"""\n    return x {op} 1\n'
            )

    def invoke(self, command, *options):
        return dispatch(
            parser().parse_args(
                ["--home", str(self.root.parent / "state"), command, str(self.root), *options]
            )
        )

    def test_explicit_selection(self):
        found = self.invoke("discover")["contract_candidates"]
        self.assertEqual(len(found), 2)
        self.assertEqual(self.invoke("repair")["state"], "BLOCKED")
        for item in found:
            result = self.invoke("repair", "--candidate", item["id"])
            self.assertEqual(result["family"], "equality")
            self.assertEqual(result["file"], item["spec"]["file"])
            self.assertEqual(result["state"], "PATCH_GENERATED")
            self.assertTrue(all(c["expected"] == c["after"] for c in result["cases"]))

    def test_stale(self):
        first = self.invoke("discover")["contract_candidates"][0]
        (self.root / "other.py").write_text("value = 1")
        result = self.invoke("repair", "--candidate", first["id"])
        self.assertEqual(result["state"], "BLOCKED")
        self.assertNotIn("diff", result)

    def test_no_fit(self):
        spec = {"file": "x.py", "function": "f", "cases": [[1, False], [2, True], [3, True]]}
        report, changes = propose({"x.py": b"def f(x): return x == 2"}, spec)
        self.assertEqual(report["state"], "INCONCLUSIVE")
        self.assertIsNone(changes)
