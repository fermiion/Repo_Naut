"""Evaluate labelled before/after snapshots without importing or executing their code."""
import argparse
import json
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

from reponaut.index import scan
from reponaut.repair import examples, propose
from reponaut.store import Store


def evaluate(manifest: Path) -> dict[str, Any]:
    base = manifest.parent.resolve()
    cases = json.loads(manifest.read_text(encoding="utf8"))
    if not isinstance(cases, list) or not 1 <= len(cases) <= 500:
        raise ValueError("Expected 1 to 500 labelled cases")
    rows = []
    seen = set()
    start = time.perf_counter()
    tracemalloc.start()
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(tmp)
        try:
            for case in cases:
                if type(case.get("defect")) is not bool or case["id"] in seen:
                    raise ValueError("Expected unique id and boolean defect label")
                seen.add(case["id"])
                root = (base / case["source"]).resolve(strict=True)
                if not root.is_relative_to(base):
                    raise ValueError("Source outside benchmark directory")
                report, files = scan(root, store)
                if report["skipped"] or report["parse_errors"] or not files:
                    raise ValueError("Incomplete benchmark snapshot")
                # The repair engine receives only the before snapshot.
                found = examples(files)
                target = [item for item in found if item["spec"]["file"] == case["file"]
                          and item["spec"]["function"] == case["function"]]
                row = dict(id=case["id"], snapshot=report["snapshot"], positive=case["defect"],
                           detected=bool(target), exact_match=None)
                if case["defect"] and len(target) == 1:
                    _, changes = propose(files, target[0]["spec"])
                    expected = (base / case["expected"]).resolve(strict=True)
                    if not expected.is_relative_to(base) or expected.is_relative_to(root):
                        raise ValueError("Keep held-out reference outside source snapshot")
                    row["exact_match"] = changes[case["file"]] == expected.read_bytes()
                rows.append(row)
        finally:
            store.db.close()
            peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
    hits = sum(r["positive"] and r["detected"] for r in rows)
    positives = sum(r["positive"] for r in rows)
    detected = sum(r["detected"] for r in rows)
    return dict(rows=rows, precision=hits/detected if detected else None,
                recall=hits/positives if positives else None,
                false_positive_rate=(detected-hits)/(len(rows)-positives) if positives < len(rows) else None,
                exact_repairs=sum(r["exact_match"] is True for r in rows),
                seconds=time.perf_counter()-start, peak_python_bytes=peak)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    result = evaluate(parser.parse_args().manifest)
    print(json.dumps(result, indent=2))
    raise SystemExit(int(any(r["detected"] != r["positive"] or r["exact_match"] is False
                             for r in result["rows"])))
