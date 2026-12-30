"""Deterministic Python defect and security-disclosure rules (RN006-RN012, RNS001-RNS004)."""

from __future__ import annotations

import ast
from collections.abc import Callable
from typing import Any

Record = dict[str, Any]

_UNSAFE_DESERIALIZERS = frozenset({"pickle.loads", "pickle.load", "marshal.loads", "marshal.load"})
_SUBPROCESS_CALLS = frozenset(
    {
        "subprocess.run",
        "subprocess.Popen",
        "subprocess.call",
        "subprocess.check_call",
        "subprocess.check_output",
    }
)


def _qualified_name(node: ast.expr) -> str | None:
    parts: list[str] = []
    cur: ast.expr = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        return ".".join(reversed(parts))
    return None


def _is_non_singleton_literal(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, (str, bytes, int, float, complex)) and not isinstance(
            node.value, bool
        )
    return isinstance(node, (ast.Tuple, ast.List, ast.Dict, ast.Set))


def _is_always_truthy_literal(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return bool(node.value) and type(node.value) is not bool
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return bool(node.elts)
    if isinstance(node, ast.Dict):
        return bool(node.keys)
    return False


def _is_noop_body(body: list[ast.stmt]) -> bool:
    if len(body) != 1:
        return False
    stmt = body[0]
    return isinstance(stmt, ast.Pass) or (
        isinstance(stmt, ast.Expr)
        and isinstance(stmt.value, ast.Constant)
        and stmt.value.value is Ellipsis
    )


def _check_block_unreachable(
    stmts: list[ast.stmt], emit: Callable[[ast.stmt, str, str, str, str], None]
) -> None:
    for idx, stmt in enumerate(stmts[:-1]):
        if isinstance(stmt, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
            nxt = stmts[idx + 1]
            # Idiomatic unreachable `yield` keeps a function as a generator.
            if isinstance(nxt, ast.Expr) and isinstance(nxt.value, (ast.Yield, ast.YieldFrom)):
                break
            emit(
                nxt,
                "RN008",
                "Statement is unreachable after terminating control flow",
                "medium",
                "dead_code",
            )
            break


def _check_if_chain(
    node: ast.If, emit: Callable[[ast.expr | ast.stmt, str, str, str, str], None]
) -> None:
    seen: set[str] = set()
    cur: ast.If | None = node
    while cur is not None:
        key = ast.dump(cur.test, include_attributes=False)
        if key in seen:
            emit(
                cur.test,
                "RN009",
                "Duplicate condition in if/elif chain makes this branch unreachable",
                "medium",
                "logic",
            )
        seen.add(key)
        if len(cur.orelse) == 1 and isinstance(cur.orelse[0], ast.If):
            cur = cur.orelse[0]
        else:
            break


def _check_resource_leaks(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    emit: Callable[[ast.expr | ast.stmt, str, str, str, str], None],
) -> None:
    with_calls: set[int] = set()
    closed_names: set[str] = set()
    returned_names: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if isinstance(item.context_expr, ast.Call):
                    with_calls.add(id(item.context_expr))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "close"
            and isinstance(node.func.value, ast.Name)
        ):
            closed_names.add(node.func.value.id)
        elif isinstance(node, ast.Return) and isinstance(node.value, ast.Name):
            returned_names.add(node.value.id)
    for node in ast.walk(fn):
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call)
            and id(node.value) not in with_calls
            and _qualified_name(node.value.func) == "open"
        ):
            name = node.targets[0].id
            if name not in closed_names and name not in returned_names:
                emit(
                    node,
                    "RN012",
                    f"File handle '{name}' opened without context manager or close()",
                    "low",
                    "resource",
                )


def _check_finally_control_flow(
    stmts: list[ast.stmt], emit: Callable[[ast.stmt, str, str, str, str], None]
) -> None:
    """Flag return/break/continue that actually escape a finally block.

    Do not descend into nested functions/classes (for return/break/continue)
    or nested loops (for break/continue).
    """

    def walk(node: ast.AST, in_loop: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        if isinstance(node, ast.Return):
            emit(
                node,
                "RN010",
                "'return' inside finally block silently discards exceptions",
                "high",
                "exception",
            )
            return
        if isinstance(node, (ast.Break, ast.Continue)):
            if not in_loop:
                emit(
                    node,
                    "RN010",
                    f"'{type(node).__name__.lower()}' inside finally block silently discards exceptions",
                    "high",
                    "exception",
                )
            return
        next_in_loop = in_loop or isinstance(node, (ast.For, ast.AsyncFor, ast.While))
        for child in ast.iter_child_nodes(node):
            walk(child, next_in_loop)

    for stmt in stmts:
        walk(stmt, in_loop=False)


def inspect_extended(tree: ast.AST) -> list[Record]:
    """Run extended deterministic defect and security-disclosure rules on an AST."""
    issues: list[Record] = []
    seen_if_tails: set[int] = set()

    def emit(
        node: ast.expr | ast.stmt | ast.ExceptHandler,
        code: str,
        message: str,
        severity: str,
        category: str,
        *,
        responsible_disclosure: bool = False,
    ) -> None:
        item: Record = {
            "line": getattr(node, "lineno", 1),
            "column": getattr(node, "col_offset", 0) + 1,
            "rule": code,
            "observation": message,
            "severity": severity,
            "category": category,
            "status": "SUSPECTED",
            "confidence": 0.85 if severity == "high" else (0.7 if severity == "medium" else 0.55),
        }
        if responsible_disclosure:
            item["responsible_disclosure"] = True
        issues.append(item)

    for node in ast.walk(tree):
        # RN006: bare except or swallowed broad except
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                emit(
                    node,
                    "RN006",
                    "Bare except catches SystemExit and KeyboardInterrupt",
                    "medium",
                    "exception",
                )
            elif (
                isinstance(node.type, ast.Name)
                and node.type.id in {"Exception", "BaseException"}
                and _is_noop_body(node.body)
            ):
                emit(
                    node,
                    "RN006",
                    f"Broad 'except {node.type.id}' silently swallows failures",
                    "medium",
                    "exception",
                )

        # RN007: identity comparison with non-singleton literal
        if isinstance(node, ast.Compare):
            left = node.left
            for op, right in zip(node.ops, node.comparators, strict=True):
                if isinstance(op, (ast.Is, ast.IsNot)) and (
                    _is_non_singleton_literal(left) or _is_non_singleton_literal(right)
                ):
                    emit(
                        node,
                        "RN007",
                        "Identity comparison ('is'/'is not') with a literal value may fail unexpectedly",
                        "medium",
                        "logic",
                    )
                    break
                left = right

        # RN008: unreachable code in blocks
        for field in ("body", "orelse", "finalbody"):
            block = getattr(node, field, None)
            if isinstance(block, list) and len(block) >= 2 and isinstance(block[0], ast.stmt):
                _check_block_unreachable(block, emit)

        # RN009: duplicate conditions in top-level if/elif chain
        if (
            isinstance(node, ast.If)
            and id(node) not in seen_if_tails
            and len(node.orelse) == 1
            and isinstance(node.orelse[0], ast.If)
        ):
            seen_if_tails.add(id(node.orelse[0]))
            _check_if_chain(node, emit)

        # RN010: return/break/continue that escapes finally swallows active exceptions
        if isinstance(node, ast.Try) and node.finalbody:
            _check_finally_control_flow(node.finalbody, emit)

        # RN011: always-truthy literal in boolean 'or' condition
        test = node.test if isinstance(node, (ast.If, ast.While, ast.Assert)) else None
        if (
            isinstance(test, ast.BoolOp)
            and isinstance(test.op, ast.Or)
            and any(_is_always_truthy_literal(val) for val in test.values[1:])
        ):
            emit(
                test,
                "RN011",
                "Boolean 'or' with a non-empty literal operand always evaluates truthy",
                "high",
                "logic",
            )

        # RN012: unclosed open() handle
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _check_resource_leaks(node, emit)

        # Security-disclosure rules (never auto-published as public PRs)
        if isinstance(node, ast.Call):
            qname = _qualified_name(node.func)
            if qname in {"eval", "exec"}:
                emit(
                    node,
                    "RNS001",
                    f"Dynamic code execution via '{qname}' requires security review",
                    "high",
                    "security",
                    responsible_disclosure=True,
                )
            elif qname in _UNSAFE_DESERIALIZERS:
                emit(
                    node,
                    "RNS002",
                    f"Unsafe deserialization via '{qname}' may allow arbitrary code execution",
                    "high",
                    "security",
                    responsible_disclosure=True,
                )
            elif qname in _SUBPROCESS_CALLS and any(
                kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                for kw in node.keywords
            ):
                emit(
                    node,
                    "RNS003",
                    f"'{qname}' with shell=True risks command injection",
                    "high",
                    "security",
                    responsible_disclosure=True,
                )
            elif qname == "yaml.load" and not any(
                kw.arg == "Loader"
                and _qualified_name(kw.value)
                in {"yaml.SafeLoader", "yaml.CSafeLoader", "SafeLoader"}
                for kw in node.keywords
            ):
                emit(
                    node,
                    "RNS004",
                    "yaml.load without SafeLoader allows unsafe object construction",
                    "high",
                    "security",
                    responsible_disclosure=True,
                )

    return issues
