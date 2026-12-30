"""Compare an upstream defect with its fix. Never import either source file."""

import hashlib
import json
import sys
from pathlib import Path

from reponaut.index import inspect_source

SOURCE = "src/tests/py_utils/android_helper.py"
BEFORE = "44a8184ba48c064c7a767742f737670657984d50"
AFTER = "3cabe8c25ad30b0761ee74bc4d9f455cb5ba84c7"
BLOBS = {
    "old": "9e710cf27ee83de89a56f79ffc5d90ad7989752b",
    "new": "431f354f1fd9d2afcde33af0b764b819e54a415c",
}


def measure(folder: Path) -> dict[str, list[int]]:
    results = {}
    for name, expected in BLOBS.items():
        file = folder / (name + "_" + Path(SOURCE).name)
        if file.is_symlink() or not file.is_file() or file.stat().st_size > 262144:
            raise ValueError("Missing or oversized case")
        raw = file.read_bytes()
        identity = hashlib.sha1(
            f"blob {len(raw)}\0".encode() + raw, usedforsecurity=False
        ).hexdigest()
        if identity != expected:
            raise ValueError("Incorrect upstream revision")
        data = inspect_source(raw)
        if "parse_error" in data:
            raise ValueError("Incomplete scan")
        results[name] = [item["line"] for item in data["issues"] if item["rule"] == "RN003"]
    return results


if __name__ == "__main__":
    result = measure(Path(sys.argv[1]))
    print(
        json.dumps(
            {
                "repository": "google/angle",
                "path": SOURCE,
                "before": BEFORE,
                "after": AFTER,
                "RN003": result,
            },
            indent=2,
        )
    )
    raise SystemExit(int(result != {"old": [43], "new": []}))
