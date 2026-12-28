"""Bounded repair of single-expression integer functions."""

import ast
import difflib
import json
import operator
import re

from . import numeric_loops
from .expressions import FLIP, search
from .oracle import observations
from .store import Record, digest, encode

OPS = {
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}
ARITH = {"+": operator.add, "-": operator.sub, "*": operator.mul}


def contract(raw: bytes) -> Record:
    if len(raw) > 32768:
        raise ValueError("Contract too large")
    spec = json.loads(raw)
    if not isinstance(spec, dict) or set(spec) != {"file", "function", "cases"}:
        raise ValueError("Expected file, function and cases")
    for key, suffix in [("file", r"(?:/[A-Za-z_]\w*)*\.py"), ("function", "")]:
        if not isinstance(spec[key], str) or not re.fullmatch(
            r"[A-Za-z_]\w*" + suffix, spec[key], re.ASCII
        ):
            raise ValueError("Expected a safe Python module path and function identifier")
    cases = spec["cases"]
    if not isinstance(cases, list) or not 3 <= len(cases) <= 128:
        raise ValueError("Provide 3 to 128 cases")
    for pair in cases:
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or type(pair[0]) is not int
            or abs(pair[0]) > numeric_loops.MAX_INPUT
            or type(pair[1]) not in (bool, int)
            or abs(pair[1]) > 2**53
        ):
            raise ValueError("Expected bounded integer input and boolean or integer output")
    if len({type(y) for _, y in cases}) != 1:
        raise ValueError("Do not mix boolean and integer expectations")
    if len(dict(cases)) != len(cases):
        raise ValueError("Duplicate case input")
    return spec


def propose(files: dict[str, bytes], spec: Record) -> tuple[Record, dict[str, bytes] | None]:
    path, fn = spec["file"], spec["function"]
    if path not in files or "test_reponaut_regression.py" in files:
        raise ValueError("Missing target or regression filename conflict")
    parts = path[:-3].split("/")
    if any("/".join(parts[:i]) + "/__init__.py" not in files for i in range(1, len(parts))):
        raise ValueError("Nested modules require explicit package initializers")
    source = files[path].decode("utf8")
    tree = ast.parse(source)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn]
    if len(nodes) != 1:
        raise ValueError("Expected one top-level function")
    node = nodes[0]
    args = node.args
    body = node.body
    if isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    if (
        node.decorator_list
        or len(args.args) != 1
        or args.vararg
        or args.kwarg
        or args.kwonlyargs
        or args.posonlyargs
        or not body
        or not isinstance(body[-1], (ast.Return, ast.If))
    ):
        raise ValueError("Only simple single-argument return predicates supported")
    if any(isinstance(stmt, ast.While) for stmt in body):
        report, correction = numeric_loops.search(source, node, body, spec)
        if correction is None:
            return report, None
        return assemble(files, spec, report, correction)
    if any(abs(x) > 2**53 for x, _ in spec["cases"]):
        raise ValueError("Large integer inputs require a supported numeric loop")
    last = body[-1]
    expr = last.value if isinstance(last, ast.Return) else None
    snippet = ast.get_source_segment(source, expr) if expr else None
    match = re.fullmatch(
        re.escape(args.args[0].arg) + r"\s*(==|!=|<=?|>=?|[+*-])\s*(-?[0-9]{1,16})", snippet or ""
    )
    if len(body) > 1 or not match or not snippet or not expr or expr.lineno != expr.end_lineno:
        report, correction = search(source, node, body, spec)
        if correction is None:
            return report, None
        return assemble(files, spec, report, correction)
    old, boundary = match[1], int(match[2])
    cases = dict(spec["cases"])
    arithmetic = old in ARITH
    if type(next(iter(cases.values()))) is not (int if arithmetic else bool):
        raise ValueError("Expected result type does not match the expression")
    if not arithmetic and not {boundary - 1, boundary, boundary + 1} <= cases.keys():
        raise ValueError("Contract must cover threshold and both adjacent values")
    operations = ARITH if arithmetic else OPS
    alternatives = [op for op in ARITH if op != old] if arithmetic else [FLIP[old]]
    observations = [
        {"input": x, "expected": y, "before": operations[old](x, boundary)}
        for x, y in cases.items()
    ]
    report = {
        "file": path,
        "function": fn,
        "line": expr.lineno,
        "cases": observations,
        "evidence": "Static expression model only",
        "threshold": boundary,
        "original": old,
        "family": "arithmetic"
        if arithmetic
        else ("equality" if old in ("==", "!=") else "boundary"),
    }
    failed = [r for r in observations if r["before"] != r["expected"]]
    if not failed:
        return dict(report, state="NO_MISMATCH"), None
    scores = {
        op: sum(operations[op](x, boundary) != y for x, y in cases.items()) for op in alternatives
    }
    report["candidate_mismatches"] = scores
    matches = [op for op in alternatives if scores[op] == 0]
    if len(matches) != 1:
        return dict(report, state="INCONCLUSIVE", reason="No unique supported correction"), None
    new = matches[0]
    report["candidate"] = new
    for item in observations:
        item["after"] = operations[new](item["input"], boundary)
    lines = source.splitlines(keepends=True)
    row = expr.lineno - 1
    at = expr.col_offset + len(snippet[: match.start(1)].encode())
    line = lines[row].encode()
    if line[at : at + len(old)] != old.encode():
        raise ValueError("Comparison position mismatch")
    lines[row] = (line[:at] + new.encode() + line[at + len(old) :]).decode()
    updated = "".join(lines)
    return assemble(files, spec, report, updated)


def assemble(
    files: dict[str, bytes], spec: Record, report: Record, updated: str
) -> tuple[Record, dict[str, bytes]]:
    path, fn = spec["file"], spec["function"]
    module = path[:-3].replace("/", ".")
    arithmetic = type(spec["cases"][0][1]) is int
    witness = next(item for item in report["cases"] if item["before"] != item["expected"])
    old = report["original"]
    ast.parse(updated)
    assertion = "assertEqual" if arithmetic else "assertIs"
    test = (
        f"import unittest\nfrom {module} import {fn} as predicate\n\n\n"
        "class BoundaryRegression(unittest.TestCase):\n"
        "    def test_contract(self):\n"
        f"        for value, expected in {spec['cases']!r}:\n"
        "            with self.subTest(value=value):\n"
        "                actual = predicate(value)\n"
        "                self.assertIs(type(actual), type(expected))\n"
        f"                self.{assertion}(actual, expected)\n"
    )
    ast.parse(test)
    changes = {path: updated.encode(), "test_reponaut_regression.py": test.encode()}
    diff = ""
    for name, content in changes.items():
        before = files.get(name, b"").decode().splitlines(True)
        diff_lines = difflib.unified_diff(
            before,
            content.decode().splitlines(True),
            "a/" + name if before else "/dev/null",
            "b/" + name,
        )
        diff += f"diff --git a/{name} b/{name}\n"
        if not before:
            diff += "new file mode 100644\n"
        for part in diff_lines:
            diff += part if part.endswith("\n") else part + "\n\\ No newline at end of file\n"
    report.update(
        state="PATCH_GENERATED",
        explanation=f"At {witness['input']}, {old} returns "
        f"{witness['before']} but contract requires {witness['expected']}.",
        patch=digest(diff.encode()),
        contract_hash=digest(encode(spec)),
        diff=diff,
    )
    return report, changes


def examples(files: dict[str, bytes]) -> list[Record]:
    """Merge literal doctests and test assertions, rejecting conflicting examples."""
    groups: dict[tuple[str, str], list[tuple[int, int | bool, str]]] = {}
    for path, fn, x, y, origin in observations(files):
        groups.setdefault((path, fn), []).append((x, y, origin))
    found = []
    for path, raw in files.items():
        if not re.fullmatch(r"(?:[A-Za-z_]\w*/)*[A-Za-z_]\w*\.py", path, re.ASCII):
            continue
        try:
            tree = ast.parse(raw.decode("utf8"))
        except (SyntaxError, ValueError, RecursionError):
            continue
        for function_node in tree.body:
            if not isinstance(function_node, ast.FunctionDef):
                continue
            doc = ast.get_docstring(function_node) or ""
            pairs = re.findall(
                r"^>>> "
                + re.escape(function_node.name)
                + r"\((-?[0-9]{1,16})\)\n(True|False|-?[0-9]{1,16})$",
                doc,
                re.MULTILINE,
            )
            for x, value in pairs:
                y = value == "True" if value in ("True", "False") else int(value)
                groups.setdefault((path, function_node.name), []).append(
                    (int(x), y, f"{path}:{function_node.lineno}")
                )
            observed = groups.get((path, function_node.name))
            if observed:
                observed.extend(numeric_loops.decimal_examples(function_node, observed))
    for (path, fn), items in sorted(groups.items()):
        if not 3 <= len(items) <= 512:
            continue
        values = {x: (type(y), y) for x, y, _ in items}
        if any(values[x] != (type(y), y) for x, y, _ in items):
            continue
        try:
            cases = [[x, v[1]] for x, v in sorted(values.items())]
            spec = contract(encode({"file": path, "function": fn, "cases": cases}))
            result, changes = propose(files, spec)
        except (ValueError, SyntaxError, RecursionError):
            continue
        if changes:
            found.append(
                {
                    "spec": spec,
                    "line": result["line"],
                    "explanation": result["explanation"],
                    "sources": sorted({origin for _, _, origin in items}),
                    "derived_inputs": sorted(
                        x for x, _, origin in items if origin.startswith("derived:")
                    ),
                    "failing_sources": sorted(
                        {
                            origin
                            for x, _, origin in items
                            if any(
                                c["input"] == x and c["expected"] != c["before"]
                                for c in result["cases"]
                            )
                        }
                    ),
                }
            )
    return found


def ranked(files: dict[str, bytes], snapshot: str) -> list[Record]:
    """Rank by distinct failing evidence locations, then contract size."""
    candidates = examples(files)
    for item in candidates:
        item["id"] = digest(encode([snapshot, item["spec"]]))[:24]
        item["failing_locations"] = len(item["failing_sources"])
        item["case_count"] = len(item["spec"]["cases"])
    return sorted(candidates, key=lambda c: (-c["failing_locations"], -c["case_count"], c["id"]))
