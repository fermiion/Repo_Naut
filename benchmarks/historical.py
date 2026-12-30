"""Evaluate exact pre-fix files without executing them."""

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from reponaut.index import scan
from reponaut.repair import ranked
from reponaut.store import Store


def measure(folder: Path) -> list[dict[str, object]]:
    rows = []
    for fix, path, blob in json.loads(Path(__file__).with_suffix(".json").read_text()):
        name = Path(path).name
        file = folder / name
        if file.is_symlink() or not file.is_file() or file.stat().st_size > 262144:
            raise ValueError(f"Expected regular file {name}")
        raw = file.read_bytes()
        if (
            hashlib.sha1(f"blob {len(raw)}\0".encode() + raw, usedforsecurity=False).hexdigest()
            != blob
        ):
            raise ValueError(f"Wrong revision of {name}")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "source"
            root.mkdir()
            (root / name).write_bytes(raw)
            store = Store(root.parent / "state")
            try:
                report, files = scan(root, store)
                if report["parse_errors"] or len(files) != 1:
                    raise ValueError("Incomplete snapshot")
                proposals = ranked(files, report["snapshot"])
                rows.append(
                    {
                        "fix": fix,
                        "file": name,
                        "findings": report["findings"],
                        "candidate_functions": [p["spec"]["function"] for p in proposals],
                    }
                )
            finally:
                store.db.close()
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(measure(parser.parse_args().folder), indent=2))
