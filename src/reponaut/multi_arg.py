"""Bounded multi-argument and sequence-length repair without executing target code."""

from __future__ import annotations

import ast
import difflib
import io
import operator
import re
import tokenize
from collections.abc import Callable
from typing import Any

from .expressions import FLIP
from .store import Record, digest, encode

_INT_OPS: dict[type[ast.operator], Callable[[int, int], int]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_CMP_OPS: dict[type[ast.cmpop], Callable[[int, int], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
_MAX_ABS = 2**53
_MAX_SEQ = 256
Value = int | bool | list[int]
REGRESSION = "test_reponaut_regression.py"


def _eval_int(node: ast.expr, env: dict[str, Value]) -> int:
    if isinstance(node, ast.Name) and node.id in env:
        val = env[node.id]
        if type(val) is int:
            return val
    if isinstance(node, ast.Constant) and type(node.value) is int and abs(node.value) <= _MAX_ABS:
        return int(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval_int(node.operand, env)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "len"
        and len(node.args) == 1
        and not node.keywords
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id in env
        and isinstance(env[node.args[0].id], list)
    ):
        seq = env[node.args[0].id]
        assert isinstance(seq, list)
        return len(seq)
    if isinstance(node, ast.BinOp) and type(node.op) in _INT_OPS:
        out = _INT_OPS[type(node.op)](_eval_int(node.left, env), _eval_int(node.right, env))
        if abs(out) <= _MAX_ABS:
            return out
    raise ValueError("Unsupported multi-arg integer expression")


def _eval_pred(node: ast.expr, env: dict[str, Value]) -> bool:
    if isinstance(node, ast.BoolOp):
        vals = (_eval_pred(v, env) for v in node.values)
        return all(vals) if isinstance(node.op, ast.And) else any(vals)
    if isinstance(node, ast.Compare):
        left = _eval_int(node.left, env)
        for op, comp in zip(node.ops, node.comparators, strict=True):
            if type(op) not in _CMP_OPS:
                raise ValueError("Unsupported comparison operator")
            right = _eval_int(comp, env)
            if not _CMP_OPS[type(op)](left, right):
                return False
            left = right
        return True
    raise ValueError("Unsupported boolean expression")


def _eval_body(body: list[ast.stmt], env: dict[str, Value]) -> int | bool:
    local = dict(env)
    for stmt in body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            local[stmt.targets[0].id] = _eval_int(stmt.value, local)
        elif isinstance(stmt, ast.If):
            cond = _eval_pred(stmt.test, local)
            branch = stmt.body if cond else stmt.orelse
            if branch:
                if len(branch) != 1 or not isinstance(branch[0], ast.Return) or not branch[0].value:
                    raise ValueError("Expected single return per branch")
                return _eval_expr(branch[0].value, local)
        elif isinstance(stmt, ast.Return) and stmt.value is not None:
            return _eval_expr(stmt.value, local)
        else:
            raise ValueError("Unsupported multi-arg statement")
    raise ValueError("Missing return statement")


def _eval_expr(node: ast.expr, env: dict[str, Value]) -> int | bool:
    if isinstance(node, ast.IfExp):
        return _eval_expr(node.body if _eval_pred(node.test, env) else node.orelse, env)
    if isinstance(node, ast.Constant) and type(node.value) is bool:
        return bool(node.value)
    if isinstance(node, (ast.Compare, ast.BoolOp)):
        return _eval_pred(node, env)
    return _eval_int(node, env)


def _valid_arg(val: Any) -> bool:
    if type(val) is int:
        return abs(val) <= _MAX_ABS
    if isinstance(val, list) and len(val) <= _MAX_SEQ:
        return all(type(x) is int and abs(x) <= _MAX_ABS for x in val)
    return False


def validate_multi_contract(raw: bytes) -> Record:
    """Validate a 2-4 argument contract JSON payload."""
    if len(raw) > 32768:
        raise ValueError("Contract too large")
    spec: Any = __import__("json").loads(raw)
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
    arities = set()
    out_types = set()
    seen: set[str] = set()
    for pair in cases:
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or not isinstance(pair[0], list)
            or not 2 <= len(pair[0]) <= 4
            or not all(_valid_arg(a) for a in pair[0])
            or type(pair[1]) not in (int, bool)
            or (type(pair[1]) is int and abs(pair[1]) > _MAX_ABS)
        ):
            raise ValueError("Invalid multi-argument case entry")
        key = encode(pair[0]).decode()
        if key in seen:
            raise ValueError("Duplicate case input")
        seen.add(key)
        arities.add(len(pair[0]))
        out_types.add(type(pair[1]))
    if len(arities) != 1 or len(out_types) != 1:
        raise ValueError("Inconsistent argument arity or output type")
    return spec


def propose_multi(files: dict[str, bytes], spec: Record) -> tuple[Record, dict[str, bytes] | None]:
    """Search for a unique single-operator correction in a 2-4 argument pure function."""
    path, fn_name = spec["file"], spec["function"]
    if path not in files or REGRESSION in files:
        raise ValueError("Missing target or regression filename conflict")
    source = files[path].decode("utf8")
    tree = ast.parse(source)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn_name]
    if len(nodes) != 1:
        raise ValueError("Expected one top-level function")
    fn = nodes[0]
    args = fn.args
    body = fn.body
    if isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        body = body[1:]
    if (
        fn.decorator_list
        or not 2 <= len(args.args) <= 4
        or args.vararg
        or args.kwarg
        or args.kwonlyargs
        or args.posonlyargs
        or len(body) > 9
        or sum(1 for _ in ast.walk(fn)) > 160
    ):
        raise ValueError("Unsupported multi-argument function shape")
    params = [a.arg for a in args.args]
    cases = spec["cases"]
    if any(len(inp) != len(params) for inp, _ in cases):
        raise ValueError("Contract argument count does not match function signature")
    rows: list[Record] = []
    for inp, expected in cases:
        env = dict(zip(params, inp, strict=True))
        observed = _eval_body(body, env)
        if type(observed) is not type(expected):
            raise ValueError("Result type mismatch")
        rows.append({"input": inp, "expected": expected, "before": observed})
    report: Record = {
        "file": path,
        "function": fn_name,
        "cases": rows,
        "threshold": None,
        "family": "multi_arg",
        "evidence": "Bounded multi-argument static model",
    }
    if all(r["before"] == r["expected"] for r in rows):
        return dict(report, state="NO_MISMATCH"), None
    lines = source.splitlines(True)
    scores: dict[str, int] = {}
    solutions: list[tuple[str, int, int, str, str, list[int | bool]]] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        row, col = token.start
        if not body[0].lineno <= row <= (body[-1].end_lineno or body[-1].lineno):
            continue
        old = token.string
        if token.type != tokenize.OP or old not in ("+", "-", "*", "//", "%", *FLIP):
            continue
        options = (
            [FLIP[old]]
            if old in FLIP
            else (["+", "-", "*"] if old in {"+", "-", "*"} else ["//", "%"])
        )
        for new in options:
            if new == old:
                continue
            if len(scores) >= 40:
                raise ValueError("Too many alternatives")
            line = lines[row - 1]
            updated = "".join(
                lines[: row - 1] + [line[:col] + new + line[token.end[1] :]] + lines[row:]
            )
            try:
                changed = next(
                    n
                    for n in ast.parse(updated).body
                    if isinstance(n, ast.FunctionDef) and n.name == fn_name
                )
                cbody = changed.body
                if isinstance(cbody[0], ast.Expr) and isinstance(cbody[0].value, ast.Constant):
                    cbody = cbody[1:]
                results = [
                    _eval_body(cbody, dict(zip(params, inp, strict=True))) for inp, _ in cases
                ]
            except (SyntaxError, ValueError, ZeroDivisionError):
                continue
            errs = sum(
                type(v) is not type(r["expected"]) or v != r["expected"]
                for v, r in zip(results, rows, strict=True)
            )
            scores[f"{row}:{col + 1} {old} to {new}"] = errs
            if errs == 0:
                solutions.append((updated, row, col, old, new, results))
    report["candidate_mismatches"] = scores
    if len(solutions) != 1:
        return dict(report, state="INCONCLUSIVE", reason="No unique supported correction"), None
    updated, row, col, old, new, results = solutions[0]
    for case, after in zip(rows, results, strict=True):
        case["after"] = after
    module = path[:-3].replace("/", ".")
    assertion = "assertIs" if type(cases[0][1]) is bool else "assertEqual"
    test_src = (
        f"import unittest\nfrom {module} import {fn_name} as predicate\n\n\n"
        "class MultiArgRegression(unittest.TestCase):\n"
        "    def test_contract(self):\n"
        f"        for args, expected in {cases!r}:\n"
        "            with self.subTest(args=args):\n"
        "                actual = predicate(*args)\n"
        "                self.assertIs(type(actual), type(expected))\n"
        f"                self.{assertion}(actual, expected)\n"
    )
    ast.parse(test_src)
    changes = {path: updated.encode(), REGRESSION: test_src.encode()}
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
    witness = next(r for r in rows if r["before"] != r["expected"])
    top_alts = sorted(scores.items(), key=lambda kv: (kv[1], kv[0]))[:3]
    report.update(
        state="PATCH_GENERATED",
        line=row,
        column=col + 1,
        original=old,
        candidate=new,
        explanation=f"At {witness['input']}, {old} returns {witness['before']} but contract requires {witness['expected']}.",
        patch=digest(diff.encode()),
        contract_hash=digest(encode(spec)),
        diff=diff,
        root_cause={
            "mechanism": "Single-operator defect in bounded multi-argument function",
            "category": "multi_arg",
            "fault_location": {
                "file": path,
                "function": fn_name,
                "line": row,
                "original": old,
                "candidate": new,
            },
            "symptom": [
                {"input": r["input"], "expected": r["expected"], "observed": r["before"]}
                for r in rows
                if r["before"] != r["expected"]
            ][:5],
            "symptom_count": sum(1 for r in rows if r["before"] != r["expected"]),
            "alternatives_evaluated": len(scores),
            "top_alternatives": [{"change": k, "mismatches": v} for k, v in top_alts],
        },
    )
    return report, changes
