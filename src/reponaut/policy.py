"""Fixed diagnostic shared by the worker entry point and explicit sandbox test."""

POLICY = """
import os, unittest
from pathlib import Path
class WorkerPolicy(unittest.TestCase):
    def test_limits(self):
        self.assertEqual(os.getuid(),65534)
        self.assertFalse(Path('/var/run/docker.sock').exists())
        self.assertTrue(os.statvfs('/').f_flag & os.ST_RDONLY)
        self.assertTrue(os.statvfs('/tmp').f_flag & os.ST_NOEXEC)
        up = {
            p.name
            for p in Path('/sys/class/net').iterdir()
            if p.is_dir() and (int((p/'flags').read_text(), 16) & 1)
        }
        self.assertEqual(up, {'lo'})
        routes = Path('/proc/net/route').read_text().splitlines()
        self.assertEqual(len(routes), 1)
        ipv6_routes = Path('/proc/net/ipv6_route').read_text().splitlines() if Path('/proc/net/ipv6_route').exists() else []
        self.assertTrue(all(line.split()[-1] == 'lo' for line in ipv6_routes if line.split()))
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

"""


PREFLIGHT = (
    POLICY
    + """
try:
    WorkerPolicy('test_limits').test_limits()
except Exception as error:
    raise SystemExit(78) from error
"""
)

PROBE = (POLICY.rstrip() + "\n        print('WORKER_POLICY_OK')\n").encode()
