"""Extract narrowly supported literal examples without evaluating repository code."""

import ast
from collections import defaultdict
from collections.abc import Iterator


def literal(node: ast.expr) -> int | bool | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and abs(node.value) <= 2**53:
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = literal(node.operand)
        if type(value) is int:
            return -value
    return None


def assertion(node: ast.stmt) -> tuple[ast.expr, ast.expr] | None:
    if isinstance(node, ast.Assert) and isinstance(node.test, ast.Compare):
        test = node.test
        if len(test.ops) == 1 and isinstance(test.ops[0], (ast.Eq, ast.Is)):
            return test.left, test.comparators[0]
    if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
        call = node.value
        if not isinstance(call.func, ast.Attribute) or call.keywords:
            return None
        if not isinstance(call.func.value, ast.Name) or call.func.value.id != "self":
            return None
        if call.func.attr in ("assertEqual", "assertIs") and len(call.args) == 2:
            return call.args[0], call.args[1]
        if call.func.attr in ("assertTrue", "assertFalse") and len(call.args) == 1:
            return call.args[0], ast.Constant(value=call.func.attr == "assertTrue")
    return None


def observations(files: dict[str, bytes]) -> Iterator[tuple[str, str, int, int | bool, str]]:
    for path, data in sorted(files.items()):
        name = path.rsplit("/", 1)[-1]
        if not (name.startswith("test_") or name.endswith("_test.py")):
            continue
        try:
            tree = ast.parse(data.decode("utf8"))
        except (ValueError, SyntaxError, RecursionError):
            continue
        imports: dict[str, list[tuple[str, str]]] = defaultdict(list)
        for item in tree.body:
            if isinstance(item, ast.ImportFrom) and item.module and not item.level:
                module = item.module.replace(".", "/") + ".py"
                if module not in files:
                    continue
                for alias in item.names:
                    imports[alias.asname or alias.name].append((module, alias.name))
        tests = [item for item in tree.body if isinstance(item, ast.FunctionDef)]
        for item in tree.body:
            if isinstance(item, ast.ClassDef) and not item.decorator_list:
                tests.extend(n for n in item.body if isinstance(n, ast.FunctionDef))
        for fn in tests:
            if not fn.name.startswith("test") or fn.decorator_list:
                continue
            shadowed = {
                n.id
                for n in ast.walk(fn)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
            }
            shadowed.update(n.arg for n in ast.walk(fn) if isinstance(n, ast.arg))
            if any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in ast.walk(fn)):
                continue
            for stmt in fn.body:
                pair = assertion(stmt)
                if not pair:
                    continue
                call, expected = pair
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                    continue
                alias_name = call.func.id
                if alias_name in shadowed or len(imports.get(alias_name, [])) != 1:
                    continue
                if call.keywords or len(call.args) != 1:
                    continue
                x, y = literal(call.args[0]), literal(expected)
                if type(x) is int and y is not None:
                    module, symbol = imports[alias_name][0]
                    yield module, symbol, x, y, f"{path}:{stmt.lineno}"
