"""Build offline, install in a new venv, and exercise only the authored samples."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def smoke(tmp: Path) -> None:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    env["REPONAUT_HOME"] = str(tmp / "state")
    venv.create(tmp / "clean", with_pip=True)
    binary = tmp / "clean" / ("Scripts" if os.name == "nt" else "bin")
    python = binary / "python"
    cli = binary / "reponaut"

    def call(*args: str | Path, cwd: Path = tmp) -> bytes:
        return subprocess.run(args, env=env, cwd=cwd, check=True, timeout=60,
                              stdout=subprocess.PIPE).stdout

    call(python, "-m", "pip", "install", "--no-cache-dir", "--no-index", "--no-build-isolation", ROOT)
    version = call(cli, "--version")
    if version != call(python, "-m", "reponaut", "version"):
        raise RuntimeError("Console and module versions differ")
    for name in ("shop", "fees", "parcel", "cart", "tariff"):
        target = tmp / name
        shutil.copytree(ROOT / "examples" / name, target, ignore=shutil.ignore_patterns("__pycache__"))
        before = json.loads(call(cli, "--json", "analyze", target))
        report = json.loads(call(cli, "--json", "repair", target))
        after = json.loads(call(cli, "--json", "analyze", target))
        if before["snapshot"] != after["snapshot"] or report["state"] != "PATCH_GENERATED":
            raise RuntimeError("Unexpected snapshot change or missing proposal")
        patch = tmp / f"{name}.diff"
        patch.write_bytes(call(cli, "patch", report["run"]))
        call("git", "apply", "--check", patch, cwd=target)
        call("git", "apply", "--include=test_reponaut_regression.py", patch, cwd=target)
        before_fix = subprocess.run(
            [python, "-B", "-m", "unittest", "test_reponaut_regression"], cwd=target,
            env=env, capture_output=True, timeout=20, check=False,
        )
        if (before_fix.returncode != 1 or b"AssertionError" not in before_fix.stderr
                or b"FAILED (failures=" not in before_fix.stderr):
            raise RuntimeError("Regression test did not reproduce the expected failure")
        call("git", "apply", "--exclude=test_reponaut_regression.py", patch, cwd=target)
        call(python, "-B", "-m", "unittest", "discover", cwd=target)
        print(name, "passed", report["patch"])
    call(cli, "audit")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        smoke(Path(folder).resolve())
