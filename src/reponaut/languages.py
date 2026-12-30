"""Lightweight experimental symbol and import adapters for non-Python languages.

These regex-based extractors provide approximate structure discovery only.
Python uses the full stdlib AST analyzer; all other languages are marked experimental.
"""

from __future__ import annotations

import re
from typing import Any

Record = dict[str, Any]

_PATTERNS: dict[str, tuple[tuple[str, re.Pattern[str]], ...]] = {
    "JavaScript": (
        (
            "function",
            re.compile(
                r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", re.MULTILINE
            ),
        ),
        ("class", re.compile(r"^\s*(?:export\s+)?class\s+([A-Za-z_$][\w$]*)\b", re.MULTILINE)),
    ),
    "TypeScript": (
        (
            "function",
            re.compile(
                r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*[<(]", re.MULTILINE
            ),
        ),
        (
            "class",
            re.compile(
                r"^\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)\b", re.MULTILINE
            ),
        ),
        (
            "interface",
            re.compile(r"^\s*(?:export\s+)?interface\s+([A-Za-z_$][\w$]*)\b", re.MULTILINE),
        ),
    ),
    "Go": (
        ("func", re.compile(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*[(\[]", re.MULTILINE)),
        ("type", re.compile(r"^type\s+([A-Za-z_]\w*)\s+(?:struct|interface)\b", re.MULTILINE)),
    ),
    "Rust": (
        (
            "fn",
            re.compile(
                r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)\s*[<(]",
                re.MULTILINE,
            ),
        ),
        (
            "struct",
            re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+([A-Za-z_]\w*)\b", re.MULTILINE),
        ),
        ("enum", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?enum\s+([A-Za-z_]\w*)\b", re.MULTILINE)),
        (
            "trait",
            re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?trait\s+([A-Za-z_]\w*)\b", re.MULTILINE),
        ),
    ),
    "Java": (
        (
            "class",
            re.compile(
                r"^\s*(?:public\s+|private\s+|protected\s+)?(?:final\s+|abstract\s+)?(?:class|interface|enum|record)\s+([A-Za-z_]\w*)\b",
                re.MULTILINE,
            ),
        ),
    ),
    "C": (
        ("struct", re.compile(r"^\s*(?:typedef\s+)?struct\s+([A-Za-z_]\w*)\s*\{", re.MULTILINE)),
    ),
    "C++": (("class", re.compile(r"^\s*(?:class|struct)\s+([A-Za-z_]\w*)\s*[:{]", re.MULTILINE)),),
}

_IMPORTS: dict[str, re.Pattern[str]] = {
    "JavaScript": re.compile(
        r"""^\s*(?:import\s+.*?\s+from\s+['"]([^'"]+)['"]|.*?require\(\s*['"]([^'"]+)['"]\s*\))""",
        re.MULTILINE,
    ),
    "TypeScript": re.compile(r"""^\s*import\s+.*?\s+from\s+['"]([^'"]+)['"]""", re.MULTILINE),
    "Go": re.compile(r"""^\s*(?:import\s+"([^"]+)"|"([^"]+)")""", re.MULTILINE),
    "Rust": re.compile(r"^\s*use\s+([A-Za-z_][\w:]*)", re.MULTILINE),
    "Java": re.compile(r"^\s*import\s+(?:static\s+)?([A-Za-z_][\w.*]*);", re.MULTILINE),
    "C": re.compile(r"""^\s*#include\s+[<"]([^>"]+)[>"]""", re.MULTILINE),
    "C++": re.compile(r"""^\s*#include\s+[<"]([^>"]+)[>"]""", re.MULTILINE),
}

SUPPORTED_SUPPORT_TIERS: dict[str, str] = {
    "Python": "complete",
    **{lang: "experimental" for lang in _PATTERNS},
}


def inspect_foreign(language: str, data: bytes) -> Record:
    """Extract approximate symbols and imports for a supported experimental language."""
    patterns = _PATTERNS.get(language)
    if not patterns:
        return {"language": language, "support": "inventory-only", "symbols": [], "imports": []}
    text = data.decode("utf-8", errors="replace")
    symbols: list[list[str | int]] = []
    for kind, pattern in patterns:
        for match in pattern.finditer(text):
            if len(symbols) >= 200:
                break
            line = text.count("\n", 0, match.start()) + 1
            symbols.append([match.group(1), kind, line])
    imports: set[str] = set()
    imp_pat = _IMPORTS.get(language)
    if imp_pat is not None:
        for match in imp_pat.finditer(text):
            val = next((g for g in match.groups() if g), None)
            if val:
                imports.add(val)
            if len(imports) >= 100:
                break
    return {
        "language": language,
        "support": "experimental",
        "symbols": symbols,
        "imports": sorted(imports),
    }
