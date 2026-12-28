"""Probe the Linux worker with a fixed unittest and no target source."""

from .runner import execute
from .store import Record

PROBE = b"""
import os, socket, unittest
from pathlib import Path
class WorkerPolicy(unittest.TestCase):
    def test_limits(self):
        self.assertEqual(os.getuid(),65534)
        self.assertFalse(Path('/var/run/docker.sock').exists())
        self.assertTrue(os.statvfs('/').f_flag & os.ST_RDONLY)
        self.assertTrue(os.statvfs('/tmp').f_flag & os.ST_NOEXEC)
        self.assertEqual({name for _,name in socket.if_nameindex()}, {'lo'})
        status = dict(line.split(':',1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
        self.assertEqual(int(status['CapEff'],16),0)
        self.assertEqual(int(status['NoNewPrivs']),1)
        self.assertEqual(int(status['Seccomp']),2)
        control = Path('/sys/fs/cgroup')
        self.assertLessEqual(int((control/'memory.max').read_text()),512*1024*1024)
        self.assertLessEqual(int((control/'pids.max').read_text()),64)
        quota, period = (control/'cpu.max').read_text().split()
        self.assertLessEqual(int(quota),int(period))
        self.assertFalse(set(os.environ).intersection({'GH_TOKEN','GITHUB_TOKEN','OPENAI_API_KEY','AWS_SECRET_ACCESS_KEY'}))
        print('WORKER_POLICY_OK')
"""


def probe(image: str) -> Record:
    result = execute({"test_worker_policy.py": PROBE}, "test_worker_policy.py", image)
    if (
        result["code"] != 0
        or "WORKER_POLICY_OK" not in result["log"]
        or "Ran 1 test in" not in result["log"]
    ):
        raise ValueError("Worker did not confirm Linux cgroup v2 isolation controls")
    return {"state": "POLICY_CHECKED", "image": image}
