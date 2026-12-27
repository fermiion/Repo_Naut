"""Read-only indexing smoke test on installed distributions. No target imports."""

import json
import tempfile
import time
from importlib.metadata import distribution
from pathlib import Path

from reponaut.index import scan
from reponaut.store import Store


def measure(name: str, package: str) -> dict[str, object]:
    dist = distribution(name)
    root = Path(str(dist.locate_file(package))).resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(tmp)
        try:
            start = time.perf_counter()
            before, _ = scan(root, store)
            cold = time.perf_counter() - start
            start = time.perf_counter()
            after, _ = scan(root, store)
            warm = time.perf_counter() - start
        finally:
            store.db.close()
    if not before["python_files"] or before["snapshot"] != after["snapshot"]:
        raise RuntimeError("Missing or changed source snapshot")
    if after["cache_hits"] != before["python_files"]:
        raise RuntimeError("Incomplete cache reuse")
    return {
        "distribution": name,
        "version": dist.version,
        "snapshot": before["snapshot"],
        "files": before["python_files"],
        "skipped": before["skipped"],
        "parse_errors": len(before["parse_errors"]),
        "symbols": before["symbols"],
        "warm_cache_hits": after["cache_hits"],
        "cold_seconds": round(cold, 4),
        "warm_seconds": round(warm, 4),
    }


if __name__ == "__main__":
    print(
        json.dumps(
            [
                measure("packaging", "packaging"),
                measure("pytest", "_pytest"),
                measure("hypothesis", "hypothesis"),
            ],
            indent=2,
        )
    )
