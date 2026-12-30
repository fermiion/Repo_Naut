"""Independent structural review of the generated change and regression test."""

import ast
import io
import tokenize
from typing import Any

from .store import digest

REGRESSION = "test_reponaut_regression.py"


def inspect_patch(
    files: dict[str, bytes], changes: dict[str, bytes], spec: dict[str, Any], report: dict[str, Any]
) -> dict[str, Any]:
    path = spec["file"]
    filename = path.split("/")[-1]
    if filename.startswith("test_") or filename.endswith("_test.py") or "tests" in path.split("/"):
        raise ValueError("Refusing modifications to existing tests")
    if set(changes) != {path, REGRESSION} or REGRESSION in files:
        raise ValueError("Unexpected change scope")
    if report["patch"] != digest(report["diff"].encode()):
        raise ValueError("Patch digest mismatch")
    original = files[path].decode()
    patched = changes[path].decode()
    allowed = {
        "<": {"<="},
        "<=": {"<"},
        ">": {">="},
        ">=": {">"},
        "==": {"!="},
        "!=": {"=="},
        "/=": {"//="},
        "/": {"//"},
        "//": {"%"},
        "%": {"//"},
        "+": {"-", "*"},
        "-": {"+", "*"},
        "*": {"+", "-"},
    }
    orig_tok = str(report["original"])
    cand_tok = str(report["candidate"])
    off_by_one = False
    if report.get("family") == "off_by_one":
        try:
            off_by_one = abs(int(cand_tok) - int(orig_tok)) == 1
        except ValueError:
            off_by_one = False
        if not off_by_one:
            raise ValueError("Unsupported constant adjustment")
    elif cand_tok not in allowed.get(orig_tok, set()):
        raise ValueError("Unsupported operator substitution")
    lines = original.splitlines(keepends=True)
    permitted = False
    if off_by_one:
        row = int(report["line"]) - 1
        line = lines[row]
        start_idx = 0
        while (pos := line.find(orig_tok, start_idx)) != -1:
            end_pos = pos + len(orig_tok)
            before_ok = pos == 0 or not (line[pos - 1].isalnum() or line[pos - 1] in "_-")
            after_ok = end_pos == len(line) or not (line[end_pos].isalnum() or line[end_pos] == "_")
            if before_ok and after_ok:
                candidate = line[:pos] + cand_tok + line[end_pos:]
                if "".join(lines[:row] + [candidate] + lines[row + 1 :]) == patched:
                    permitted = True
                    break
            start_idx = pos + 1
    else:
        tokens = tokenize.generate_tokens(io.StringIO(original).readline)
        positions = [
            t
            for t in tokens
            if t.type == tokenize.OP and t.string == orig_tok and t.start[0] == report["line"]
        ]
        for token in positions:
            row, col = token.start
            line = lines[row - 1]
            candidate = line[:col] + cand_tok + line[token.end[1] :]
            if "".join(lines[: row - 1] + [candidate] + lines[row:]) == patched:
                permitted = True
                break
    if not permitted:
        raise ValueError("Unexpected changes outside operator")
    module = path[:-3].replace("/", ".")
    assertion = "assertIs" if type(spec["cases"][0][1]) is bool else "assertEqual"
    if report.get("family") == "multi_arg":
        expected = f"""import unittest
from {module} import {spec["function"]} as predicate
class MultiArgRegression(unittest.TestCase):
    def test_contract(self):
        for args, expected in {spec["cases"]!r}:
            with self.subTest(args=args):
                actual = predicate(*args)
                self.assertIs(type(actual), type(expected))
                self.{assertion}(actual, expected)
"""
    else:
        expected = f"""import unittest
from {module} import {spec["function"]} as predicate
class BoundaryRegression(unittest.TestCase):
    def test_contract(self):
        for value, expected in {spec["cases"]!r}:
            with self.subTest(value=value):
                actual = predicate(value)
                self.assertIs(type(actual), type(expected))
                self.{assertion}(actual, expected)
"""
    if ast.dump(ast.parse(changes[REGRESSION])) != ast.dump(ast.parse(expected)):
        raise ValueError("Regression test deviates from contract")
    return {
        "changed_operators": 1,
        "assertions": len(spec["cases"]),
        "source_sha256": digest(changes[path]),
        "regression_sha256": digest(changes[REGRESSION]),
    }
