"""Bounded static integer interpreter, never imports the inspected target."""

import ast
import io
import itertools
import operator
import tokenize
from collections.abc import Callable

from .store import Record

OPS: dict[type[ast.operator], Callable[[int, int], int]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}


def calculate(node: ast.expr, env: dict[str, int]) -> int:
    if isinstance(node, ast.Name) and node.id in env:
        return env[node.id]
    if isinstance(node, ast.Constant) and type(node.value) is int and abs(node.value) <= 2**53:
        return int(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -calculate(node.operand, env)
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        value = OPS[type(node.op)](calculate(node.left, env), calculate(node.right, env))
        if abs(value) <= 2**53:
            return value
    raise ValueError("Unsupported or out-of-range integer expression")


COMPARE: dict[type[ast.cmpop], Callable[[int, int], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
FLIP = {"<": "<=", "<=": "<", ">": ">=", ">=": ">", "==": "!=", "!=": "=="}


def predicate(node: ast.expr, env: dict[str, int]) -> bool:
    if isinstance(node, ast.BoolOp):
        values = (predicate(test, env) for test in node.values)
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.Compare):
        left = calculate(node.left, env)
        for op, right in zip(node.ops, node.comparators, strict=True):
            if type(op) not in COMPARE:
                raise ValueError("Unsupported comparison")
            value = calculate(right, env)
            if not COMPARE[type(op)](left, value):
                return False
            left = value
        return True
    raise ValueError("Expected an integer comparison")


def output(node: ast.expr, env: dict[str, int]) -> int:
    if isinstance(node, ast.IfExp):
        branch = predicate(node.test, env)
        env[f"branch@{node.lineno}"] = branch
        return output(node.body if branch else node.orelse, env)
    if isinstance(node, ast.Constant) and type(node.value) is bool:
        return bool(node.value)
    if isinstance(node, (ast.Compare, ast.BoolOp)):
        return predicate(node, env)
    return calculate(node, env)


def evaluate(body: list[ast.stmt], arg: str, x: int) -> tuple[int, dict[str, int]]:
    env = {arg: x}
    for stmt in body:
        if (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            env[stmt.targets[0].id] = calculate(stmt.value, env)
        elif isinstance(stmt, ast.Return) and stmt.value is not None:
            return output(stmt.value, env), env
        elif isinstance(stmt, ast.If):
            condition = predicate(stmt.test, env)
            env[f"branch@{stmt.lineno}"] = condition
            selected = stmt.body if condition else stmt.orelse
            if selected:
                ret = selected[0]
                if len(selected) != 1 or not isinstance(ret, ast.Return) or ret.value is None:
                    raise ValueError("Expected a single branch return")
                return output(ret.value, env), env
        else:
            raise ValueError("Expected an assignment or return")
    raise ValueError("Missing return")


def validate_shape(body: list[ast.stmt], spec: Record, arg: str) -> None:
    allowed = (
        ast.Assign,
        ast.Name,
        ast.Constant,
        ast.Return,
        ast.If,
        ast.IfExp,
        ast.Compare,
        ast.BoolOp,
        ast.And,
        ast.Or,
        ast.UnaryOp,
        ast.USub,
        ast.BinOp,
        ast.Load,
        ast.Store,
        *COMPARE,
        *OPS,
    )
    inputs = {x for x, _ in spec["cases"]}
    for stmt in body:
        for node in ast.walk(stmt):
            if type(node) not in allowed:
                raise ValueError("Unsupported statement or expression")
            if isinstance(node, ast.If) and any(
                len(part) != 1 or not isinstance(part[0], ast.Return)
                for part in (node.body, node.orelse)
                if part
            ):
                raise ValueError("Expected a single branch return")
            if isinstance(node, ast.Compare):
                sides = [node.left, *node.comparators]
                for a, b in itertools.pairwise(sides):
                    if isinstance(b, ast.Name):
                        a, b = b, a
                    if (
                        isinstance(a, ast.Name)
                        and a.id == arg
                        and isinstance(b, (ast.Constant, ast.UnaryOp))
                    ):
                        threshold = calculate(b, {})
                        if not {threshold - 1, threshold, threshold + 1} <= inputs:
                            raise ValueError("Missing comparison boundary and adjacent inputs")


def search(
    source: str, fn: ast.FunctionDef, body: list[ast.stmt], spec: Record
) -> tuple[Record, str | None]:
    if len(body) > 9 or sum(1 for _ in ast.walk(fn)) > 128 or len(source) > 65536:
        raise ValueError("Expression search budget exceeded")
    arg = fn.args.args[0].arg
    validate_shape(body, spec, arg)
    rows = []
    for x, y in spec["cases"]:
        try:
            value, trace = evaluate(body, arg, x)
        except ZeroDivisionError as exc:
            raise ValueError("Undefined baseline arithmetic") from exc
        if type(value) is not type(y):
            raise ValueError("Result type does not match the contract")
        rows.append({"input": x, "expected": y, "before": value, "trace": trace})
    report: Record = {
        "family": "conditional"
        if any(isinstance(n, (ast.If, ast.IfExp, ast.Compare)) for n in ast.walk(fn))
        else "expression",
        "file": spec["file"],
        "function": fn.name,
        "cases": rows,
        "threshold": None,
        "evidence": "Static integer expression model",
    }
    if all(r["before"] == r["expected"] for r in rows):
        return dict(report, state="NO_MISMATCH"), None
    lines = source.splitlines(True)
    scores: dict[str, int] = {}
    solutions = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        row, col = token.start
        if not body[0].lineno <= row <= (body[-1].end_lineno or body[-1].lineno):
            continue
        offset = len(lines[row - 1][:col].encode())
        if row == body[0].lineno and offset < body[0].col_offset:
            continue
        if row == body[-1].end_lineno and offset >= (body[-1].end_col_offset or 0):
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
            if len(scores) >= 32:
                raise ValueError("Too many alternatives")
            line = lines[row - 1]
            updated = "".join(
                lines[: row - 1] + [line[:col] + new + line[token.end[1] :]] + lines[row:]
            )
            try:
                changed = next(
                    n
                    for n in ast.parse(updated).body
                    if isinstance(n, ast.FunctionDef) and n.name == fn.name
                )
                results = [evaluate(changed.body[-len(body) :], arg, x) for x, _ in spec["cases"]]
            except (SyntaxError, ValueError, ZeroDivisionError):
                continue
            errors = sum(
                type(v) is not type(r["expected"]) or v != r["expected"]
                for (v, _), r in zip(results, rows, strict=True)
            )
            scores[f"{row}:{col + 1} {old} to {new}"] = errors
            if not errors:
                branches = {
                    f"branch@{n.lineno}"
                    for stmt in body
                    for n in ast.walk(stmt)
                    if isinstance(n, (ast.If, ast.IfExp))
                }
                if all(
                    {trace[k] for _, trace in results if k in trace} == {True, False}
                    for k in branches
                ):
                    solutions.append((updated, row, col, old, new, results))
    report["candidate_mismatches"] = scores
    if len(solutions) != 1:
        return dict(report, state="INCONCLUSIVE", reason="No unique supported correction"), None
    updated, row, col, old, new, results = solutions[0]
    for case, (value, trace) in zip(rows, results, strict=True):
        case.update(after=value, corrected_trace=trace)
    report.update(line=row, column=col + 1, original=old, candidate=new)
    return report, updated
