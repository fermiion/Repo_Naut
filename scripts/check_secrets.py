"""Check tracked blobs for selected credential formats. Never print matched content."""

import re
import subprocess
from pathlib import Path

PATTERNS = (
    rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----",
    rb"\b(?:gh[pousr]_|github_pat_|sk-(?:proj-)?)[A-Za-z0-9_-]{20,}",
    rb"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    rb"(?i)\b(?:api_key|password|client_secret|access_token)\s*=\s*['\"][^'\" \r\n]{12,}['\"]",
)


def check() -> list[str]:
    found = []
    listing = subprocess.check_output(["git", "ls-files", "-s", "-z"])
    for row in listing.split(b"\0"):
        if not row:
            continue
        meta, path = row.split(b"\t", 1)
        mode, blob, _ = meta.split()
        if mode == b"160000":
            continue
        data = subprocess.check_output(["git", "cat-file", "blob", blob.decode()])
        if any(re.search(pattern, data) for pattern in PATTERNS):
            found.append(path.decode(errors="replace"))
    return found


if __name__ == "__main__":
    import os

    os.chdir(Path(__file__).resolve().parents[1])
    hits = check()
    for name in hits:
        print(f"Potential credential in {name!r}")
    print(f"Tracked files requiring review {len(hits)}")
    raise SystemExit(bool(hits))
