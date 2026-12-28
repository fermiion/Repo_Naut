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
    if report["candidate"] not in allowed.get(report["original"], set()):
        raise ValueError("Unsupported operator substitution")
    tokens = tokenize.generate_tokens(io.StringIO(original).readline)
    positions = [
        t
        for t in tokens
        if t.type == tokenize.OP and t.string == report["original"] and t.start[0] == report["line"]
    ]
    lines = original.splitlines(keepends=True)
    permitted = False
    for token in positions:
        row, col = token.start
        line = lines[row - 1]
        candidate = line[:col] + report["candidate"] + line[token.end[1] :]
        if "".join(lines[: row - 1] + [candidate] + lines[row:]) == patched:
            permitted = True
            break
    if not permitted:
        raise ValueError("Unexpected changes outside operator")
    module = path[:-3].replace("/", ".")
    assertion = "assertIs" if type(spec["cases"][0][1]) is bool else "assertEqual"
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
