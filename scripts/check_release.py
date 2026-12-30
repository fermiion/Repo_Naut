"""Local release preflight. Never writes remotes, changes source or generates a lock."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
results = {}


def check(name: str, *cmd: str) -> None:
    if not shutil.which(cmd[0]):
        results[name] = "BLOCKED: missing " + cmd[0]
        return
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired:
        results[name] = "BLOCKED: timeout"
        return
    if proc.returncode:
        print((proc.stdout + proc.stderr)[-2000:], file=sys.stderr)
    passed = proc.returncode == 0
    if passed and name.startswith("worker_"):
        passed = json.loads(proc.stdout).get("state") == "PATCH_VERIFIED"
    results[name] = "PASS" if passed else "FAIL"


check("unit", sys.executable, "-m", "unittest", "discover", "-s", "tests")
check("synthetic", sys.executable, "-m", "benchmarks.synthetic")
check("examples", sys.executable, "-m", "benchmarks.evaluate", "examples/manifest.json")
check("clean_install", sys.executable, "scripts/check_install.py")
check("tracked_credentials", sys.executable, "scripts/check_secrets.py")
check("git", "git", "rev-parse", "--verify", "HEAD")
check("docker", "docker", "info")
image = os.environ.get("REPONAUT_IMAGE")
if results["docker"] == "PASS" and image:
    import tempfile

    with tempfile.TemporaryDirectory() as state:
        check("policy", sys.executable, "-m", "reponaut", "check-sandbox", "--image", image)
        check(
            "docker_security",
            sys.executable,
            "-m",
            "unittest",
            "tests.test_docker_security",
        )
        for sample in ("shop", "parcel", "fees", "cart", "tariff"):
            check(
                "worker_" + sample,
                sys.executable,
                "-m",
                "reponaut",
                "--home",
                state,
                "run",
                "examples/" + sample,
                "--image",
                image,
            )
else:
    results["worker"] = "BLOCKED: Docker and REPONAUT_IMAGE required"
check("uv", "uv", "--version")
if (ROOT / "uv.lock").is_file():
    check("lock", "uv", "lock", "--check")
    if results["lock"] == "PASS":
        for name, command in {
            "format": ["ruff", "format", "--check", "src", "tests"],
            "lint": ["ruff", "check", "src", "tests"],
            "typing": ["mypy", "src"],
            "coverage": ["pytest", "--cov=reponaut", "--cov-report=term-missing"],
        }.items():
            check(name, "uv", "run", "--locked", *command)
else:
    results["lock"] = "BLOCKED: no generated uv.lock"
print(json.dumps(results, indent=2))
sys.exit(int(any(value != "PASS" for value in results.values())))
