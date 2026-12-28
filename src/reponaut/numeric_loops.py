"""Bounded numeric loop analysis. Target code is parsed and never imported here."""

import ast
import io
import operator
import re
import tokenize
from collections.abc import Callable

from .store import Record

MAX_INPUT = 10**36
Number = int | float
COMPARISONS: dict[type[ast.cmpop], Callable[[Number, Number], bool]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
ALLOWED = (
    ast.Assign,
    ast.AugAssign,
    ast.Name,
    ast.Load,
    ast.Store,
    ast.Constant,
    ast.Return,
    ast.While,
    ast.If,
    ast.Break,
    ast.Compare,
    *COMPARISONS,
    ast.BinOp,
    ast.UnaryOp,
    ast.USub,
    ast.Add,
    ast.Sub,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
)


def decimal_examples(
    fn: ast.FunctionDef, observed: list[tuple[int, int | bool, str]]
) -> list[tuple[int, int, str]]:
    """Use a decimal digit oracle only when both the contract and examples support it."""
    doc = ast.get_docstring(fn) or ""
    if not re.search(r"\btrailing\s+zero(?:es|s)?\b", doc, re.IGNORECASE) or not any(
        isinstance(node, ast.While) for node in fn.body
    ):
        return []
    if re.search(r"\b(?:binary|hexadecimal|factorial|octal)\b", doc, re.IGNORECASE):
        return []

    def count(value: int) -> int:
        digits = str(value)
        return len(digits) - len(digits.rstrip("0"))

    positive = {x: y for x, y, _ in observed if x > 0}
    if (
        len(positive) < 3
        or not any(y == 0 for y in positive.values())
        or not any(y >= 2 for y in positive.values())
        or any(type(y) is not int or count(x) != y for x, y, _ in observed if x > 0)
    ):
        return []
    probes = (10**16, 10**23 - 10, 10**23, 10**23 + 10, 10**24, 10**30 + 1)
    return [(x, count(x), "derived:decimal-suffix") for x in probes if x not in positive]


def operation(op: ast.operator, a: Number, b: Number) -> Number:
    if isinstance(op, ast.Add):
        result = a + b
    elif isinstance(op, ast.Sub):
        result = a - b
    elif isinstance(op, ast.Mod) and b > 0:
        result = a % b
    elif isinstance(op, ast.FloorDiv) and b > 0:
        if type(a) is not int or type(b) is not int or a % b:
            raise ValueError("Expected exact integer division in precision model")
        result = a // b
    elif isinstance(op, ast.Div) and b > 0:
        result = a / b
    else:
        raise ValueError("Unsupported arithmetic or divisor")
    if abs(result) > MAX_INPUT:
        raise ValueError("Loop magnitude limit exceeded")
    return result


def model(body: list[ast.stmt], arg: str, x: int) -> int:
    env: dict[str, Number] = {arg: x}
    remaining = 256

    def value(node: ast.expr) -> Number:
        if isinstance(node, ast.Name) and node.id in env:
            return env[node.id]
        if (
            isinstance(node, ast.Constant)
            and type(node.value) is int
            and abs(node.value) <= MAX_INPUT
        ):
            return int(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -value(node.operand)
        if isinstance(node, ast.BinOp):
            return operation(node.op, value(node.left), value(node.right))
        raise ValueError("Expected a defined numeric value")

    def condition(node: ast.expr) -> bool:
        if (
            isinstance(node, ast.Compare)
            and len(node.ops) == 1
            and type(node.ops[0]) in COMPARISONS
        ):
            return COMPARISONS[type(node.ops[0])](value(node.left), value(node.comparators[0]))
        raise ValueError("Expected a numeric comparison")

    class BreakLoop(Exception):
        pass

    def block(statements: list[ast.stmt]) -> int | None:
        nonlocal remaining
        for stmt in statements:
            remaining -= 1
            if remaining < 0:
                raise ValueError("Loop step limit exceeded")
            if (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)
            ):
                env[stmt.targets[0].id] = value(stmt.value)
            elif isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
                env[stmt.target.id] = operation(stmt.op, value(stmt.target), value(stmt.value))
            elif isinstance(stmt, ast.If):
                selected = block(stmt.body if condition(stmt.test) else stmt.orelse)
                if selected is not None:
                    return selected
            elif isinstance(stmt, ast.While) and not stmt.orelse:
                try:
                    while condition(stmt.test):
                        returned = block(stmt.body)
                        if returned is not None:
                            return returned
                except BreakLoop:
                    pass
            elif isinstance(stmt, ast.Break):
                raise BreakLoop
            elif isinstance(stmt, ast.Return) and stmt.value:
                result = value(stmt.value)
                if type(result) is int:
                    return result
                raise ValueError("Expected an integer return value")
            else:
                raise ValueError("Unsupported loop statement")
        return None

    try:
        answer = block(body)
    except BreakLoop as exc:
        raise ValueError("Break outside loop") from exc
    if answer is None:
        raise ValueError("Missing integer return value")
    return answer


def search(
    source: str, fn: ast.FunctionDef, body: list[ast.stmt], spec: Record
) -> tuple[Record, str | None]:
    nodes = [item for stmt in body for item in ast.walk(stmt)]
    if (
        len(source) > 65536
        or len(nodes) > 100
        or any(type(n) not in ALLOWED for n in nodes)
        or sum(isinstance(n, ast.While) for n in nodes) != 1
        or any(type(y) is not int for _, y in spec["cases"])
    ):
        raise ValueError("Unsupported numeric loop")
    arg = fn.args.args[0].arg
    rows = [{"input": x, "expected": y, "before": model(body, arg, x)} for x, y in spec["cases"]]
    report: Record = {
        "file": spec["file"],
        "function": fn.name,
        "cases": rows,
        "family": "integer_precision",
        "threshold": None,
        "evidence": "Bounded numeric loop model",
    }
    if all(c["expected"] == c["before"] for c in rows):
        return dict(report, state="NO_MISMATCH"), None
    divisions = [
        n for n in nodes if isinstance(n, (ast.BinOp, ast.AugAssign)) and isinstance(n.op, ast.Div)
    ]
    if len(divisions) != 1:
        return dict(report, state="INCONCLUSIVE", reason="Expected exactly one true division"), None
    div = divisions[0]
    old = "/=" if isinstance(div, ast.AugAssign) else "/"
    lines = source.splitlines(keepends=True)
    options = []
    for t in tokenize.generate_tokens(io.StringIO(source).readline):
        r, c = t.start
        if (
            t.type == tokenize.OP
            and t.string == old
            and div.lineno <= r <= (div.end_lineno or div.lineno)
        ):
            offset = len(lines[r - 1][:c].encode())
            if r == div.lineno and offset < div.col_offset:
                continue
            if r == div.end_lineno and offset >= (div.end_col_offset or 0):
                continue
            options.append(t)
    if len(options) != 1:
        raise ValueError("Ambiguous division token")
    row, col = options[0].start
    lines[row - 1] = lines[row - 1][:col] + "/" + lines[row - 1][col:]
    updated = "".join(lines)
    changed = next(
        n for n in ast.parse(updated).body if isinstance(n, ast.FunctionDef) and n.name == fn.name
    )
    for case in rows:
        case["after"] = model(changed.body[-len(body) :], arg, case["input"])
    errors = sum(c["after"] != c["expected"] for c in rows)
    report.update(
        line=row,
        column=col + 1,
        original=old,
        candidate="/" + old,
        candidate_mismatches={"/" + old: errors},
    )
    if errors:
        return dict(
            report, state="INCONCLUSIVE", reason="Integer division violates the contract"
        ), None
    report["root_cause"] = (
        "True division converts an integer to a float. Integer division preserves the exact quotient for divisible inputs."
    )
    return report, updated
