import unittest

from reponaut.repair import propose
from reponaut.reviewer import inspect_patch


class ControlFlow(unittest.TestCase):
    def check(self, source, cases):
        files = {"cost.py": ("def cost(x):\n" + source + "\n").encode()}
        spec = {"function": "cost", "file": "cost.py", "cases": cases}
        report, changes = propose(files, spec)
        if changes:
            inspect_patch(files, changes, spec, report)
            repaired = {"cost.py": changes["cost.py"]}
            self.assertEqual(propose(repaired, spec)[0]["state"], "NO_MISMATCH")
            self.assertIn(
                b"assertIs(type(actual), type(expected))", changes["test_reponaut_regression.py"]
            )
        return report

    def test_three_equivalent_forms(self):
        for body in (
            " if x < 3:\n  return 0\n return 2*x",
            " if x < 3: return 0\n else: return 2*x",
            " return 0 if x < 3 else 2*x",
        ):
            with self.subTest(body=body):
                item = self.check(body, [[2, 0], [3, 0], [4, 8], [8, 16]])
                self.assertEqual(item["candidate"], "<=")
                witness = item["cases"][1]
                self.assertFalse(witness["trace"]["branch@2"])
                self.assertTrue(witness["corrected_trace"]["branch@2"])

    def test_boolean_ranges(self):
        for body in (" return 1 < x <= 4", " return x > 1 and x <= 4", " return x < 1 or x > 4"):
            cases = [[x, (x <= 1 or x > 4) if " or " in body else (1 <= x <= 4)] for x in range(6)]
            self.assertEqual(self.check(body, cases)["state"], "PATCH_GENERATED")

    def test_refuses_partial_evidence_and_unmodelled_paths(self):
        for body in (
            " return 0 if x < 3 else 2*x",
            " if x < 99: return 0\n return unknown(x)",
            " if x: return 0\n return 2*x",
            " if x < 1: y=2\n return x",
        ):
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.check(body, [[0, 0], [1, 0], [2, 0]])
        with self.assertRaisesRegex(ValueError, "type"):
            self.check(" return x < 2 if x < 3 else False", [[1, 1], [2, 0], [3, 0], [4, 0]])

    def test_untested_branch_is_insufficient(self):
        report = self.check(
            " limit=100\n if x < limit: return x-2\n return 0", [[1, 3], [2, 4], [3, 5]]
        )
        self.assertEqual(report["state"], "INCONCLUSIVE")
