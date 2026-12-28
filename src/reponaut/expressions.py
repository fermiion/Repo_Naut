"""Bounded static integer interpreter, never imports the inspected target."""

import ast
import io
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


def evaluate(body: list[ast.stmt], arg: str, x: int) -> tuple[int, dict[str, int]]:
    env = {arg: x}
    for stmt in body[:-1]:
        if (
            not isinstance(stmt, ast.Assign)
            or len(stmt.targets) != 1
            or not isinstance(stmt.targets[0], ast.Name)
        ):
            raise ValueError("Expected local assignment")
        env[stmt.targets[0].id] = calculate(stmt.value, env)
    last = body[-1]
    if not isinstance(last, ast.Return) or last.value is None:
        raise ValueError("Expected final return")
    return calculate(last.value, env), env


def search(
    source: str, fn: ast.FunctionDef, body: list[ast.stmt], spec: Record
) -> tuple[Record, str | None]:
    if len(body) > 9 or sum(1 for _ in ast.walk(fn)) > 128 or len(source) > 65536:
        raise ValueError("Expression search budget exceeded")
    arg = fn.args.args[0].arg
    rows = []
    for x, y in spec["cases"]:
        if type(y) is not int:
            raise ValueError("Expected integer output")
        try:
            value, trace = evaluate(body, arg, x)
        except ZeroDivisionError as exc:
            raise ValueError("Undefined baseline arithmetic") from exc
        rows.append({"input": x, "expected": y, "before": value, "trace": trace})
    report: Record = {
        "family": "expression",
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
        old = token.string
        if token.type != tokenize.OP or old not in ("+", "-", "*", "//", "%"):
            continue
        for new in ["+", "-", "*"] if old in {"+", "-", "*"} else ["//", "%"]:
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
            errors = sum(v != r["expected"] for (v, _), r in zip(results, rows, strict=True))
            scores[f"{row}:{col + 1} {old} to {new}"] = errors
            if not errors:
                solutions.append((updated, row, col, old, new, results))
    report["candidate_mismatches"] = scores
    if len(solutions) != 1:
        return dict(report, state="INCONCLUSIVE", reason="No unique supported correction"), None
    updated, row, col, old, new, results = solutions[0]
    for case, (value, trace) in zip(rows, results, strict=True):
        case.update(after=value, corrected_trace=trace)
    report.update(line=row, column=col + 1, original=old, candidate=new)
    return report, updated
