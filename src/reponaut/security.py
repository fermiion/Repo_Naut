"""Shared security helpers: secret redaction, path validation, and archive safety."""

from __future__ import annotations

import re
import tarfile
import zipfile
from pathlib import Path

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?i)\b(authorization|token|api[_-]?key|password|secret)\s*[:=]\s*[^\n]+"),
        r"\1=[redacted]",
    ),
    (
        re.compile(r"\b(?:gh[pousr]_|github_pat_|sk-(?:proj-)?)[A-Za-z0-9_-]{12,}"),
        "[redacted]",
    ),
    (
        re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
        "[redacted]",
    ),
    (
        re.compile(
            r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----[\s\S]*?-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----"
        ),
        "[redacted-private-key]",
    ),
)

_CREDENTIAL_ENV_KEYS = frozenset(
    {
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "OPENAI_API_KEY",
        "GROQ_API_KEY",
        "OPENROUTER_API_KEY",
        "DEEPSEEK_API_KEY",
        "GEMINI_API_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_ACCESS_KEY_ID",
        "AWS_SESSION_TOKEN",
    }
)


def redact_secrets(text: str) -> str:
    """Mask common credential formats in logs, reports, and outbound payloads."""
    cleaned = text
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def is_credential_env(name: str) -> bool:
    """Return True for known sensitive environment variable names."""
    upper = name.upper()
    return upper in _CREDENTIAL_ENV_KEYS or any(
        marker in upper for marker in ("SECRET", "TOKEN", "PASSWORD", "API_KEY", "PRIVATE_KEY")
    )


def safe_resolve(base: Path, relative: str) -> Path:
    """Resolve a relative path inside base, rejecting traversal and symlink escapes."""
    if not relative or "\x00" in relative:
        raise ValueError("Invalid relative path")
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError(f"Path traversal rejected: {relative}")
    base_resolved = base.resolve()
    target = (base_resolved / candidate).resolve()
    if not target.is_relative_to(base_resolved) or target == base_resolved:
        raise ValueError(f"Path escapes root boundary: {relative}")
    return target


def validate_zip_members(archive: zipfile.ZipFile, destination: Path) -> list[str]:
    """Validate zip archive entries against zip-slip and symlink escapes without extracting."""
    base = destination.resolve()
    accepted: list[str] = []
    for info in archive.infolist():
        name = info.filename
        if not name or "\x00" in name:
            raise ValueError("Invalid archive member name")
        # Reject Unix symlinks stored in external attributes.
        unix_type = (info.external_attr >> 16) & 0o170000
        if unix_type == 0o120000:
            raise ValueError(f"Symlink archive member rejected: {name}")
        member = Path(name)
        if member.is_absolute() or ".." in member.parts:
            raise ValueError(f"Archive member escapes destination: {name}")
        resolved = (base / member).resolve()
        if not resolved.is_relative_to(base):
            raise ValueError(f"Archive member escapes destination: {name}")
        accepted.append(name)
    return accepted


def validate_tar_members(archive: tarfile.TarFile, destination: Path) -> list[str]:
    """Validate tar archive entries against traversal, symlinks, hardlinks, and device nodes."""
    base = destination.resolve()
    accepted: list[str] = []
    for info in archive.getmembers():
        name = info.name
        if not name or "\x00" in name:
            raise ValueError("Invalid archive member name")
        if info.issym() or info.islnk() or info.isdev():
            raise ValueError(f"Unsafe tar member rejected: {name}")
        member = Path(name)
        if member.is_absolute() or ".." in member.parts:
            raise ValueError(f"Archive member escapes destination: {name}")
        resolved = (base / member).resolve()
        if not resolved.is_relative_to(base):
            raise ValueError(f"Archive member escapes destination: {name}")
        accepted.append(name)
    return accepted
