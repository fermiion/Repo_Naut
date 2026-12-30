"""Fixed commands for disposable offline workers. No shell or host mounts."""

import base64
import os
import re
import selectors
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from contextvars import ContextVar

from .config import Settings
from .policy import PREFLIGHT
from .security import redact_secrets
from .store import Record, encode

DEFAULTS = Settings()
LIMITS = ContextVar("limits", default=DEFAULTS)

BOOT = """
import base64, json, os, pathlib, sys, unittest
os.chdir('/tmp')
for name, content in json.load(sys.stdin).items():
    path = pathlib.Path(name)
    if path.is_absolute() or '..' in path.parts:
        print('PATH_TRAVERSAL_REJECTED:' + name, file=sys.stderr)
        sys.exit(79)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(content))
sys.path.insert(0, '/tmp')
suite = unittest.defaultTestLoader.discover('.', pattern=sys.argv[1])
result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(0 if result.testsRun and result.wasSuccessful() and not result.skipped else 1)
"""


def execute(files: dict[str, bytes], pattern: str, image: str) -> Record:
    limits = LIMITS.get()
    docker = shutil.which("docker")
    if not docker or not re.fullmatch(r"[a-z0-9][a-z0-9./_-]*@sha256:[0-9a-f]{64}", image or ""):
        raise ValueError("Requires Docker and a preloaded digest-pinned Python image")
    for rel in files:
        parts = rel.replace("\\", "/").split("/")
        if not rel or "\x00" in rel or rel.startswith("/") or ".." in parts:
            raise ValueError(f"Invalid worker file path: {rel}")
    name = "reponaut-" + uuid.uuid4().hex
    cmd = [
        docker,
        "run",
        "--rm",
        "-i",
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--read-only",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=64",
        "--memory=512m",
        "--memory-swap=512m",
        "--cpus=1",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=64m,mode=1777",
        "--ulimit",
        "nofile=128:128",
        "--log-driver=none",
        "--entrypoint=python",
        image,
        "-ISB",
        "-c",
        PREFLIGHT + BOOT,
        pattern,
    ]
    payload = encode({k: base64.b64encode(v).decode() for k, v in files.items()})
    with tempfile.TemporaryFile() as inp:
        inp.write(payload)
        inp.seek(0)
        proc = subprocess.Popen(cmd, stdin=inp, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        log = bytearray()
        try:
            deadline = time.monotonic() + limits.timeout
            if proc.stdout is None:
                raise RuntimeError("Missing worker output pipe")
            with proc.stdout as pipe, selectors.DefaultSelector() as selector:
                selector.register(pipe, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise ValueError("Worker exceeded time budget")
                    chunk = os.read(pipe.fileno(), min(16384, limits.max_output + 1 - len(log)))
                    if not chunk:
                        break
                    log.extend(chunk)
                    if len(log) > limits.max_output:
                        raise ValueError("Worker exceeded output budget")
            proc.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Worker failed to terminate") from exc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
                subprocess.run(
                    [docker, "rm", "-f", name], timeout=10, capture_output=True, check=False
                )
        if proc.returncode == 78:
            raise ValueError("Worker isolation policy failed before test discovery")
        if proc.returncode == 79:
            raise ValueError("Worker rejected unsafe file path")
        if len(log) > limits.max_output or proc.returncode not in (0, 1):
            raise ValueError(f"Worker failed or output exceeded limit (exit {proc.returncode})")
        text = redact_secrets(log.decode(errors="replace"))
        return {"code": proc.returncode, "log": text}


def verify(
    files: dict[str, bytes],
    changes: dict[str, bytes],
    image: str,
    result: Record,
    checkpoint: Callable[[str], None],
    settings: Settings = DEFAULTS,
) -> None:
    token = LIMITS.set(settings)
    try:
        check_stages(files, changes, image, result, checkpoint)
    finally:
        LIMITS.reset(token)


def check_stages(
    files: dict[str, bytes],
    changes: dict[str, bytes],
    image: str,
    result: Record,
    checkpoint: Callable[[str], None],
) -> None:
    regression = "test_reponaut_regression.py"
    stages = [
        ("baseline", files, "test*.py"),
        ("reproduction", {**files, regression: changes[regression]}, regression),
        ("regression", {**files, **changes}, regression),
        ("suite", {**files, **changes}, "test*.py"),
    ]
    result["checks"] = {}
    for stage, snapshot, pattern in stages:
        began = time.monotonic()
        check: Record = dict(
            execute(snapshot, pattern, image), elapsed_seconds=round(time.monotonic() - began, 6)
        )
        result["checks"][stage] = check
        log = check["log"]
        counts = re.findall(r"^Ran (\d+) tests? in ", log, re.MULTILINE)
        ok = len(counts) == 1 and int(counts[0]) > 0
        if stage == "reproduction":
            failed = {r["input"] for r in result["cases"] if r["before"] != r["expected"]}
            observed = {
                int(x)
                for x in re.findall(r"^FAIL: test_contract .*?\(value=(-?\d+)\)", log, re.MULTILINE)
            }
            ok = (
                ok
                and int(counts[0]) == 1
                and check["code"] == 1
                and observed == failed
                and log.count("AssertionError:") == len(failed)
                and log.strip().endswith(f"FAILED (failures={len(failed)})")
            )
        else:
            ok = ok and check["code"] == 0 and log.strip().endswith("OK")
        if stage == "baseline" and not ok and check["code"] == 1:
            # Only accept assertion failures at literal test locations used by discovery.
            origins = result.get("failing_sources", [])
            failed_lines = re.findall(r'File "/tmp/([^"]+)", line (\d+), in test', log)
            failures = len(failed_lines)
            ok = (
                len(counts) == 1
                and int(counts[0]) >= failures > 0
                and isinstance(origins, list)
                and all(f"{p}:{n}" in origins for p, n in failed_lines)
                and log.count("AssertionError:") == failures
                and log.strip().endswith(f"FAILED (failures={failures})")
            )
            if ok:
                result["baseline_failures"] = [f"{p}:{n}" for p, n in failed_lines]
        if stage == "baseline" and ok:
            baseline = int(counts[0])
        if stage == "suite" and ok:
            ok = int(counts[0]) == baseline + 1
        if not ok:
            result.update(state="INCONCLUSIVE", reason=f"Unexpected {stage} outcome")
            return
        checkpoint(stage.upper())
    result.update(
        state="PATCH_VERIFIED", evidence="Four isolated unittest stages passed acceptance checks"
    )
