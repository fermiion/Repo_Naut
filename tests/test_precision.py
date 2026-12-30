import ast
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks import precision

from reponaut.numeric_loops import MAX_INPUT, model, operation
from reponaut.repair import contract, examples, propose
from reponaut.reviewer import inspect_patch
from reponaut.store import digest, encode

SAMPLE = b'''def count_suffix(value):
    """Count trailing zeros in a positive decimal integer.

    >>> count_suffix(52)
    0
    >>> count_suffix(8300)
    2
    >>> count_suffix(70000)
    4
    """
    digits = 0
    while value > 0:
        if value % 10 != 0:
            break
        digits += 1
        value /= 10
    return digits
'''


class PrecisionTests(unittest.TestCase):
    def test_inferred_contract(self):
        for old, new in (
            (b"value /= 10", b"value //= 10"),
            (b"value = value / 10", b"value = value // 10"),
        ):
            raw = SAMPLE.replace(b"value /= 10", old)
            files = {"digits.py": raw}
            (item,) = examples(files)
            self.assertEqual(item["failing_sources"], ["derived:decimal-suffix"])
            self.assertIn(10**24, item["derived_inputs"])
            report, changes = propose(files, item["spec"])
            self.assertEqual(report["state"], "PATCH_GENERATED")
            self.assertEqual(changes["digits.py"], raw.replace(old, new))
            inspect_patch(files, changes, item["spec"], report)
            self.assertEqual(examples({"digits.py": changes["digits.py"]}), [])
            self.assertEqual(next(c for c in report["cases"] if c["input"] == 10**24)["before"], 1)
            self.assertIn(str(10**24).encode(), changes["test_reponaut_regression.py"])

    def test_requires_corroboration(self):
        for modified in (
            SAMPLE.replace(b"trailing zeros", b"bits"),
            SAMPLE.replace(b"decimal", b"binary"),
            SAMPLE.replace(b"8300", b"8301"),
            SAMPLE.replace(b"digits = 0", b"digits = read()"),
            SAMPLE.replace(b"value /= 10", b"value /= 10\n        value /= 10"),
        ):
            self.assertEqual(examples({"example.py": modified}), [])

    def test_limits(self):
        with self.assertRaisesRegex(ValueError, "step limit"):
            model(ast.parse("while n > 0:\n n += 0\nreturn 1").body, "n", 1)
        with self.assertRaisesRegex(ValueError, "magnitude"):
            operation(ast.Add(), MAX_INPUT, 1)
        with self.assertRaisesRegex(ValueError, "exact integer division"):
            operation(ast.FloorDiv(), 11, 10)
        with self.assertRaisesRegex(ValueError, "divisor"):
            operation(ast.Div(), 2, 0)
        with self.assertRaisesRegex(ValueError, "bounded"):
            contract(
                encode(
                    {"file": "a.py", "function": "f", "cases": [[1, 0], [2, 1], [MAX_INPUT + 1, 0]]}
                )
            )
        for source in ("return unknown", "if n>0:\n break", "return n/3", "n=1", "pass"):
            with self.assertRaises(ValueError):
                model(ast.parse(source).body, "n", 2)

    def test_large_inputs_only_in_bounded_loops(self):
        spec = {"file": "one.py", "function": "f", "cases": [[1, 1], [2, 2], [10**30, 10]]}
        with self.assertRaisesRegex(ValueError, "Large"):
            propose({"one.py": b"def f(n): return n + 1"}, spec)
        spec["function"] = "count_suffix"
        result, changes = propose({"one.py": SAMPLE}, spec)
        self.assertIsNone(changes)
        self.assertEqual(result["state"], "INCONCLUSIVE")

    def test_historical_gate_and_offline_evaluation(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.py"
            source.write_bytes(SAMPLE)
            with self.assertRaisesRegex(ValueError, "revision"):
                precision.measure(source)
            with (
                patch.object(precision, "BEFORE", digest(SAMPLE)),
                patch.object(precision, "AFTER", digest(SAMPLE.replace(b"/=", b"//="))),
                patch("reponaut.runner.execute") as worker,
            ):
                result = precision.measure(source)
                self.assertEqual(result["state"], "PATCH_GENERATED")
                self.assertEqual(result["checks"], {})
                worker.assert_not_called()
                worker.side_effect = ValueError("offline")
                with self.assertRaisesRegex(ValueError, "BLOCKED"):
                    precision.measure(source, "worker")
