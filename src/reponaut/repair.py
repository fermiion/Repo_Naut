"""Bounded repair of single-expression integer functions."""

import ast
import difflib
import json
import operator
import re

from . import numeric_loops
from .expressions import FLIP, search
from .multi_arg import propose_multi, validate_multi_contract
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
    if all(isinstance(p, list) and len(p) == 2 and isinstance(p[0], list) for p in cases):
        return validate_multi_contract(raw)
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
    if spec.get("cases") and isinstance(spec["cases"][0][0], list):
        return propose_multi(files, spec)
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
    matches = [op for op in alternatives if scores[op] == 0]
    if len(matches) == 1:
        new = matches[0]
        report["candidate_mismatches"] = scores
        report["candidate"] = new
        for item in observations:
            item["after"] = operations[new](item["input"], boundary)
        replace_text = new
        token_start = expr.col_offset + len(snippet[: match.start(1)].encode())
        token_old = old
    elif not matches:
        # Fallback: check unique literal off-by-one (+/- 1) constant adjustment.
        const_scores: dict[str, int] = {}
        const_matches: list[int] = []
        for delta in (-1, 1):
            alt_boundary = boundary + delta
            if abs(alt_boundary) > 2**53:
                continue
            if (
                not arithmetic
                and not {alt_boundary - 1, alt_boundary, alt_boundary + 1} <= cases.keys()
            ):
                continue
            errs = sum(operations[old](x, alt_boundary) != y for x, y in cases.items())
            const_scores[f"{boundary}->{alt_boundary}"] = errs
            if errs == 0:
                const_matches.append(alt_boundary)
        report["candidate_mismatches"] = {**scores, **const_scores}
        if len(const_matches) != 1:
            return (
                dict(report, state="INCONCLUSIVE", reason="No unique supported correction"),
                None,
            )
        new_boundary = const_matches[0]
        report["family"] = "off_by_one"
        report["original"] = str(boundary)
        report["candidate"] = str(new_boundary)
        for item in observations:
            item["after"] = operations[old](item["input"], new_boundary)
        replace_text = str(new_boundary)
        token_start = expr.col_offset + len(snippet[: match.start(2)].encode())
        token_old = match[2]
    else:
        report["candidate_mismatches"] = scores
        return dict(report, state="INCONCLUSIVE", reason="No unique supported correction"), None
    lines = source.splitlines(keepends=True)
    row = expr.lineno - 1
    line = lines[row].encode()
    if line[token_start : token_start + len(token_old)] != token_old.encode():
        raise ValueError("Comparison position mismatch")
    lines[row] = (
        line[:token_start] + replace_text.encode() + line[token_start + len(token_old) :]
    ).decode()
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
        root_cause=build_root_cause(report),
    )
    return report, changes


def build_root_cause(report: Record) -> Record:
    """Summarize symptom vs root cause from static model evidence."""
    mechanisms = {
        "boundary": "Strict versus inclusive comparison boundary mismatch",
        "equality": "Reversed equality/inequality comparison operator",
        "arithmetic": "Incorrect arithmetic operator in integer expression",
        "off_by_one": "Literal comparison or offset constant shifted by one",
        "conditional": "Single-operator defect in conditional predicate or branch",
        "expression": "Single-operator defect in bounded integer expression",
        "integer_precision": (
            "True division converts an integer to a float; integer division preserves exact quotients"
        ),
    }
    family = str(report.get("family", "expression"))
    symptoms = [
        {"input": c["input"], "expected": c["expected"], "observed": c["before"]}
        for c in report.get("cases", [])
        if c["before"] != c["expected"]
    ]
    raw_scores = report.get("candidate_mismatches") or {}
    top_alternatives = sorted(raw_scores.items(), key=lambda kv: (kv[1], kv[0]))[:3]
    return {
        "mechanism": mechanisms.get(family, "Single-token defect in bounded function"),
        "category": family,
        "fault_location": {
            "file": report.get("file"),
            "function": report.get("function"),
            "line": report.get("line"),
            "original": report.get("original"),
            "candidate": report.get("candidate"),
        },
        "symptom": symptoms[:5],
        "symptom_count": len(symptoms),
        "alternatives_evaluated": len(raw_scores),
        "top_alternatives": [{"change": k, "mismatches": v} for k, v in top_alternatives],
    }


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
                    "family": result.get("family", "expression"),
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
    """Rank by distinct failing evidence locations, then contract size, with transparent scoring."""
    candidates = examples(files)
    for item in candidates:
        item["id"] = digest(encode([snapshot, item["spec"]]))[:24]
        item["failing_locations"] = len(item["failing_sources"])
        item["case_count"] = len(item["spec"]["cases"])
        loc_score = min(40.0, item["failing_locations"] * 20.0)
        cov_score = min(30.0, item["case_count"] * 5.0)
        scope_score = 20.0
        repro_score = 10.0
        item["score_breakdown"] = {
            "evidence_locations": loc_score,
            "case_coverage": cov_score,
            "scope_minimality": scope_score,
            "static_reproducibility": repro_score,
        }
        item["ranking_score"] = round(loc_score + cov_score + scope_score + repro_score, 1)
        item["confidence"] = round(
            min(0.95, 0.55 + 0.1 * item["failing_locations"] + 0.03 * min(item["case_count"], 5)), 2
        )
        item["category"] = item.get("family", "expression")
        item["severity"] = (
            "medium" if item["category"] in {"boundary", "equality", "off_by_one"} else "high"
        )
    return sorted(candidates, key=lambda c: (-c["failing_locations"], -c["case_count"], c["id"]))
