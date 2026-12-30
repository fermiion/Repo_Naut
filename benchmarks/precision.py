"""Pinned historical module. Host code reads bytes and ASTs only. Live tests require Docker."""

import argparse
import json
import tempfile
from pathlib import Path

from reponaut.cli import dispatch, parser
from reponaut.store import Record, digest

REVISION = "0751a5acb92e8381c346a890c07fce4121b6f26d"
BEFORE = "611e7acdd1fdd0aa96eed6978502fd18db1293083af971a934d2d60bd8b3bb2a"
AFTER = "773eaf675f4a94a51a1468cc09becbf28b13d3700febae65bef10515bc579bb3"
MODULE = "trailing_zeroes.py"

# Expose the original module's doctests to the disposable unittest worker. No extra assertions.
ADAPTER = b"""import doctest
import trailing_zeroes


def load_tests(loader, suite, pattern):
    suite.addTests(doctest.DocTestSuite(trailing_zeroes))
    return suite
"""


def measure(path: Path, image: str | None = None) -> Record:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Expected a regular file under 64 KiB")
    raw = path.read_bytes()
    if digest(raw) != BEFORE:
        raise ValueError("Unexpected input revision")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve() / "case"
        root.mkdir()
        (root / MODULE).write_bytes(raw)
        (root / "test_documented.py").write_bytes(ADAPTER)
        base = ["--home", str(root.parent / "state")]
        cli = parser()

        def invoke(*argv: str) -> Record:
            output = dispatch(cli.parse_args([*base, *argv]))
            if not isinstance(output, dict):
                raise TypeError("Expected a structured report")
            return output

        found = invoke("discover", str(root))
        if len(found.get("contract_candidates", [])) != 1:
            raise ValueError("Expected a unique correction inferred from the original source")
        selected = found["contract_candidates"][0]
        args = ["run", str(root), "--image", image] if image else ["repair", str(root)]
        run = invoke(*args, "--candidate", selected["id"])
        expected = "PATCH_VERIFIED" if image else "PATCH_GENERATED"
        if run["state"] != expected:
            raise ValueError(f"Expected {expected}, got {run['state']}. {run.get('reason', '')}")
        if run["structural_review"]["source_sha256"] != AFTER:
            raise ValueError("Candidate differs from the historical correction")
        if (
            (root / MODULE).read_bytes() != raw
            or (root / "test_documented.py").read_bytes() != ADAPTER
            or len(list(root.iterdir())) != 2
        ):
            raise ValueError("Input directory changed")
        stages = run.get("checks", {})
        codes = {stage: result["code"] for stage, result in stages.items()}
        if image and codes != {"baseline": 0, "reproduction": 1, "regression": 0, "suite": 0}:
            raise ValueError("Unexpected worker results")
        return {
            "project": "TheAlgorithms/Python",
            "path": "maths/" + MODULE,
            "revision": REVISION,
            "scope": "single module and original doctests",
            "state": run["state"],
            "source_sha256": BEFORE,
            "candidate_sha256": AFTER,
            "exact_source_match": True,
            "derived_inputs": run["derived_inputs"],
            "witnesses": [c for c in run["cases"] if c["before"] != c["expected"]],
            "checks": codes,
            "image": image,
            "audit_head": invoke("audit")["head"],
        }


if __name__ == "__main__":
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("source", type=Path)
    command.add_argument("--image", help="pinned local Python image for live verification")
    options = command.parse_args()
    if options.image is not None and not options.image.strip():
        command.error("A non-empty pinned image is required for worker verification")
    print(json.dumps(measure(options.source, options.image), indent=2))
