"""Bounded source snapshot. Never import the inspected package."""

import ast
import fnmatch
import hashlib
import json
import os
import re
import stat
from collections import Counter
from pathlib import Path
from typing import Never

from .languages import SUPPORTED_SUPPORT_TIERS, inspect_foreign
from .metadata import inspect_metadata
from .rules import inspect_extended
from .store import Record, Store, digest, encode

IGNORE = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "build",
    "dist",
    "vendor",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
}
LANG = {
    ".py": "Python",
    ".js": "JavaScript",
    ".ts": "TypeScript",
    ".rs": "Rust",
    ".c": "C",
    ".cpp": "C++",
    ".go": "Go",
    ".java": "Java",
    ".swift": "Swift",
}
FRAMEWORKS = {"django", "flask", "fastapi", "pytest", "torch", "streamlit", "unittest"}


def revision(root: Path) -> str | None:
    git = root / ".git"
    if git.is_symlink() or not git.is_dir():
        return None
    head = git / "HEAD"
    if head.is_symlink() or not head.is_file():
        return None
    with head.open("rb") as stream:
        value = stream.read(512).decode("ascii", "replace").strip()
    if value.startswith("ref: "):
        ref = value[5:]
        if not re.fullmatch(r"refs/heads/[\w./-]+", ref) or ".." in ref:
            return None
        path = git / ref
        if path.resolve() != path:
            return None
        if not path.is_file():
            packed = git / "packed-refs"
            if packed.is_symlink() or not packed.is_file() or packed.stat().st_size > 4194304:
                return None
            with packed.open("rb") as stream:
                for line in stream:
                    sha, _, name = line.rstrip().partition(b" ")
                    if name == ref.encode() and re.fullmatch(b"[0-9a-f]{40}|[0-9a-f]{64}", sha):
                        return sha.decode()
            return None
        with path.open("rb") as stream:
            value = stream.read(128).decode("ascii", "replace").strip()
    return value if re.fullmatch("[a-f0-9]{40}|[a-f0-9]{64}", value) else None


def wraparound(loop: ast.For) -> ast.Subscript | None:
    """Check a zero-based loop's first comparison for an implicit last-element read."""
    call = loop.iter
    target = loop.target
    if not (
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "enumerate"
        and len(call.args) == 1
        and not call.keywords
        and isinstance(call.args[0], ast.Name)
        and isinstance(target, ast.Tuple)
        and len(target.elts) == 2
        and isinstance(target.elts[0], ast.Name)
        and isinstance(loop.body[0], ast.If)
    ):
        return None
    index = target.elts[0].id
    test = loop.body[0].test
    if not isinstance(test, ast.Compare):
        return None
    for item in ast.walk(test):
        if not (
            isinstance(item, ast.Subscript)
            and isinstance(item.value, ast.Name)
            and item.value.id == call.args[0].id
        ):
            continue
        offset = item.slice
        if (
            isinstance(offset, ast.BinOp)
            and isinstance(offset.op, ast.Sub)
            and isinstance(offset.left, ast.Name)
            and offset.left.id == index
            and isinstance(offset.right, ast.Constant)
            and offset.right.value == 1
        ):
            return item
    return None


def inspect_source(data: bytes) -> Record:
    symbols: list[list[str | int]] = []
    imports: set[str] = set()
    issues: list[Record] = []
    calls: dict[str, list[str]] = {}

    def finding(node: ast.expr | ast.Assert, code: str, message: str, severity: str) -> None:
        issues.append(
            {
                "line": node.lineno,
                "column": node.col_offset + 1,
                "rule": code,
                "observation": message,
                "severity": severity,
                "status": "SUSPECTED",
            }
        )

    try:
        tree = ast.parse(data.decode("utf-8-sig"))
    except (SyntaxError, ValueError, UnicodeError, RecursionError) as exc:
        return {"symbols": [], "imports": [], "issues": [], "parse_error": type(exc).__name__}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            symbols.append([node.name, type(node).__name__, node.lineno])
            if not isinstance(node, ast.ClassDef):
                calls[f"{node.name}:{node.lineno}"] = sorted(
                    {
                        n.func.id if isinstance(n.func, ast.Name) else n.func.attr
                        for n in ast.walk(node)
                        if isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute))
                    }
                )
                for arg in node.args.defaults + node.args.kw_defaults:
                    if isinstance(arg, (ast.List, ast.Dict, ast.Set)):
                        finding(arg, "RN001", "Mutable default shared across calls", "medium")
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            if node.module:
                imports.add("." * node.level + node.module)
            else:
                imports.update("." * node.level + alias.name for alias in node.names)
        if (
            isinstance(node, ast.BinOp)
            and isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod))
            and isinstance(node.right, ast.Constant)
            and node.right.value == 0
        ):
            finding(node, "RN002", "Literal zero divisor or modulo operand", "high")
        if isinstance(node, ast.Assert) and isinstance(node.test, ast.Tuple) and node.test.elts:
            finding(node, "RN003", "Nonempty tuple assertion is always truthy", "medium")
        if isinstance(node, ast.For):
            previous = wraparound(node)
            if previous is not None:
                finding(
                    previous,
                    "RN005",
                    "At index zero this comparison reads the final element. Check whether wraparound is intended.",
                    "medium",
                )
        if isinstance(node, ast.Dict):
            seen = set()
            for key in node.keys:
                if isinstance(key, ast.Constant):
                    if key.value in seen:
                        finding(
                            key, "RN004", "Later literal key replaces an earlier value", "medium"
                        )
                    seen.add(key.value)
    issues.extend(inspect_extended(tree))
    return {"symbols": symbols, "imports": sorted(imports), "issues": issues, "calls": calls}


def scan(root: Path, store: Store) -> tuple[Record, dict[str, bytes]]:
    if not root.is_dir():
        raise ValueError("Target must be a directory")
    files: dict[str, bytes] = {}
    modules: dict[str, Record] = {}
    experimental_modules: dict[str, Record] = {}
    errors: dict[str, str] = {}
    findings: list[Record] = []
    languages: Counter[str] = Counter()
    rules: dict[Path, list[tuple[Path, str]]] = {}
    size = entries = hits = skipped = 0
    for directory, dirs, names in os.walk(root, onerror=raise_error):
        folder = Path(directory)
        entries += len(dirs) + len(names)
        if entries > 30000 or len(folder.relative_to(root).parts) > 64:
            raise ValueError("Traversal budget exceeded")
        active = rules.get(folder.parent, [])[:]
        ignore = folder / ".gitignore"
        if not ignore.is_symlink() and ignore.is_file() and ignore.stat().st_size <= 32768:
            active.extend(
                (folder, s.strip().rstrip("/"))
                for s in ignore.read_text(errors="replace").splitlines()
                if s.strip() and not s.lstrip().startswith("#")
            )
        rules[folder] = active

        def allowed(
            name: str, folder: Path = folder, active: list[tuple[Path, str]] = active
        ) -> bool:
            path = folder / name
            if name in IGNORE or name.startswith(".env") or path.is_symlink():
                return False
            keep = True
            for base, pattern in active:
                glob = pattern.removeprefix("!")
                target = path.relative_to(base).as_posix() if "/" in glob else name
                if fnmatch.fnmatchcase(target, glob.lstrip("/")):
                    keep = pattern.startswith("!")
            return keep

        dirs[:] = sorted(filter(allowed, dirs))
        for name in sorted(filter(allowed, names)):
            path = folder / name
            rel = path.relative_to(root).as_posix()
            if path.suffix in LANG:
                lang = LANG[path.suffix]
                languages[lang] += 1
                if (
                    lang != "Python"
                    and len(experimental_modules) < 200
                    and lang in SUPPORTED_SUPPORT_TIERS
                ):
                    try:
                        fmeta = path.lstat()
                        if stat.S_ISREG(fmeta.st_mode) and fmeta.st_size <= 131072:
                            experimental_modules[rel] = inspect_foreign(lang, path.read_bytes())
                    except OSError:
                        pass
            if path.suffix != ".py":
                continue
            meta = path.lstat()
            if (
                not stat.S_ISREG(meta.st_mode)
                or meta.st_size > 262144
                or not re.fullmatch(r"[A-Za-z0-9_./ -]+", rel)
            ):
                skipped += 1
                continue
            with path.open("rb") as stream:
                data = stream.read(262145)
            size += len(data)
            if size > 16 * 1024**2 or len(files) >= 3000 or len(data) > 262144:
                raise ValueError("Source budget exceeded")
            files[rel] = data
            key = "ast5-" + digest(data)
            row = store.db.execute("SELECT data FROM cache WHERE key=?", (key,)).fetchone()
            if row:
                hits += 1
                result = json.loads(row[0])
            else:
                result = inspect_source(data)
                store.db.execute("INSERT OR IGNORE INTO cache VALUES (?,?)", (key, encode(result)))
            if "parse_error" in result:
                errors[rel] = result["parse_error"]
            modules[rel] = result
            for issue in result["issues"]:
                findings.append(dict(issue, path=rel, id=digest(encode([rel, issue]))[:16]))
    with store.db:
        store.db.execute("DELETE FROM symbols WHERE root=?", (str(root),))
        store.db.executemany(
            "INSERT INTO symbols VALUES (?,?,?,?,?)",
            ((str(root), path, *sym) for path, item in modules.items() for sym in item["symbols"]),
        )
    deps = {path: m["imports"] for path, m in modules.items()}
    module_names = {p[:-3].replace("/", ".").removesuffix(".__init__"): p for p in modules}
    graph = {}
    for module_path, imports in deps.items():
        package = module_path.split("/")[:-1]
        local = set()
        for item in imports:
            level = len(item) - len(item.lstrip("."))
            if level > len(package):
                continue
            target = (
                ".".join(package[: len(package) - level + 1] + [item[level:]]) if level else item
            )
            if target in module_names:
                local.add(module_names[target])
            elif "src." + target in module_names:
                local.add(module_names["src." + target])
        graph[module_path] = sorted(local)
    dependents: dict[str, set[str]] = {module_path: set() for module_path in modules}
    for src_path, targets in graph.items():
        for dst_path in targets:
            dependents.setdefault(dst_path, set()).add(src_path)
    reverse_graph = {path: sorted(items) for path, items in dependents.items() if items}
    symbol_index: dict[str, list[str]] = {}
    for mod_path, mod in modules.items():
        for sym_name, _kind, _line in mod["symbols"]:
            symbol_index.setdefault(str(sym_name), []).append(mod_path)
    frameworks = sorted({x.split(".")[0] for items in deps.values() for x in items} & FRAMEWORKS)
    calls = {p: m["calls"] for p, m in modules.items() if m.get("calls")}
    call_graph: dict[str, list[str]] = {}
    for mod_path, mod_calls in calls.items():
        local_deps = set(graph.get(mod_path, [])) | {mod_path}
        for caller, callees in mod_calls.items():
            resolved: set[str] = set()
            for callee in callees:
                owners = [p for p in symbol_index.get(callee, []) if p in local_deps]
                if len(owners) == 1:
                    resolved.add(f"{owners[0]}:{callee}")
            if resolved:
                call_graph[f"{mod_path}:{caller}"] = sorted(resolved)
    architecture = inspect_metadata(root, frameworks)
    policies = []
    for relative in (
        "CONTRIBUTING.md",
        ".github/CONTRIBUTING.md",
        "docs/CONTRIBUTING.md",
        ".github/pull_request_template.md",
        "CODE_OF_CONDUCT.md",
    ):
        path = root / relative
        if path.resolve() == path and path.is_file() and path.stat().st_size <= 65536:
            raw = path.read_bytes()
            lines = raw.decode(errors="replace").splitlines()
            relevant = [
                line[:300]
                for line in lines
                if re.search(
                    r"(?i)\b(must|required|tests?|sign.off|issue|prior approval|generated|automation|bots?)\b",
                    line,
                )
            ]
            ban = re.search(
                r"(?i)\b(?:no|do not (?:accept|submit|allow)|prohibit(?:ed)?)\s+"
                r"(?:automated|bot[- ]generated|ai[- ]generated|bot)\s+(?:pull requests?|prs?|contributions?|patches?|code)\b"
                r"|\b(?:automated|ai[- ]generated|bot) (?:prs?|pull requests?|contributions?|code) "
                r"(?:are |is )?(?:prohibited|not accepted|not allowed)\b",
                " ".join(raw.decode(errors="replace").split()),
            )
            blob = hashlib.sha1(
                f"blob {len(raw)}\0".encode() + raw, usedforsecurity=False
            ).hexdigest()
            policies.append(
                {
                    "path": relative,
                    "digest": digest(raw),
                    "blob": blob,
                    "blocked": bool(ban),
                    "review_lines": relevant[:12],
                }
            )
    snapshot = digest(encode({k: digest(v) for k, v in files.items()}))
    report = {
        "root": str(root),
        "base": revision(root),
        "snapshot": snapshot,
        "languages": dict(languages),
        "language_support": {
            lang: SUPPORTED_SUPPORT_TIERS.get(lang, "inventory-only") for lang in languages
        },
        "experimental_modules": experimental_modules,
        "python_files": len(files),
        "bytes": size,
        "cache_hits": hits,
        "parse_errors": errors,
        "skipped": skipped,
        "symbols": sum(len(m["symbols"]) for m in modules.values()),
        "frameworks": frameworks,
        "architecture": architecture,
        "imports": deps,
        "graph": graph,
        "dependents": reverse_graph,
        "calls": calls,
        "call_graph": call_graph,
        "policies": policies,
        "security_findings": sum(1 for f in findings if f.get("responsible_disclosure")),
        "findings": sorted(findings, key=lambda f: (f["severity"], f["path"], f["line"])),
    }
    return report, files


def raise_error(error: OSError) -> Never:
    raise error
