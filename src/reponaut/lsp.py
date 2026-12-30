"""Optional LSP server discovery and bounded JSON-RPC 2.0 stdio framing."""

from __future__ import annotations

import json
import shutil
from typing import Any

from .languages import SUPPORTED_SUPPORT_TIERS

_MAX_MESSAGE_BYTES = 1024 * 1024

KNOWN_SERVERS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("pyright-langserver", "Python", ("--stdio",)),
    ("pylsp", "Python", ()),
    ("typescript-language-server", "JavaScript/TypeScript", ("--stdio",)),
    ("rust-analyzer", "Rust", ()),
    ("gopls", "Go", ()),
    ("clangd", "C/C++", ()),
    ("jdtls", "Java", ()),
)


def discover_servers() -> list[dict[str, Any]]:
    """Report which known Language Server executables are installed on PATH."""
    results: list[dict[str, Any]] = []
    for binary, language, args in KNOWN_SERVERS:
        location = shutil.which(binary)
        results.append(
            {
                "server": binary,
                "language": language,
                "args": list(args),
                "installed": location is not None,
                "path": location,
            }
        )
    return results


def language_capabilities() -> dict[str, Any]:
    """Return built-in language analysis tiers alongside installed LSP servers."""
    return {
        "tiers": dict(SUPPORTED_SUPPORT_TIERS),
        "lsp_servers": discover_servers(),
        "tree_sitter_note": (
            "Optional; Python uses stdlib AST (complete) and non-Python languages use "
            "experimental regex extractors when no LSP server is attached."
        ),
    }


def encode_message(payload: dict[str, Any]) -> bytes:
    """Encode a JSON-RPC 2.0 message with LSP Content-Length framing."""
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    if len(raw) > _MAX_MESSAGE_BYTES:
        raise ValueError("LSP payload exceeds maximum frame size")
    return f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw


def decode_message(buffer: bytes) -> tuple[dict[str, Any], bytes] | None:
    """Decode one Content-Length framed JSON-RPC message from buffer if complete."""
    sep = buffer.find(b"\r\n\r\n")
    if sep == -1:
        return None
    header_block = buffer[:sep].decode("ascii", errors="strict")
    length: int | None = None
    for line in header_block.split("\r\n"):
        if line.lower().startswith("content-length:"):
            length = int(line.split(":", 1)[1].strip())
    if length is None or not 0 < length <= _MAX_MESSAGE_BYTES:
        raise ValueError("Invalid or oversized LSP Content-Length header")
    start = sep + 4
    end = start + length
    if len(buffer) < end:
        return None
    body = json.loads(buffer[start:end].decode("utf-8"))
    if not isinstance(body, dict):
        raise TypeError("Expected JSON object in LSP frame")
    return body, buffer[end:]
