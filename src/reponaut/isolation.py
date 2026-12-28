"""Probe the Linux worker with a fixed unittest and no target source."""

from .policy import PROBE
from .runner import execute
from .store import Record


def probe(image: str) -> Record:
    result = execute({"test_worker_policy.py": PROBE}, "test_worker_policy.py", image)
    if (
        result["code"] != 0
        or "WORKER_POLICY_OK" not in result["log"]
        or "Ran 1 test in" not in result["log"]
    ):
        raise ValueError("Worker did not confirm Linux cgroup v2 isolation controls")
    return {"state": "POLICY_CHECKED", "image": image}
