"""Live Docker security & end-to-end acceptance tests.

Runs automatically when REPONAUT_IMAGE is set to a locally available digest-pinned
Python image and skips cleanly otherwise.
"""

import os
import tempfile
import unittest
from pathlib import Path

from reponaut.cli import main
from reponaut.isolation import probe
from reponaut.runner import execute

IMAGE = os.environ.get("REPONAUT_IMAGE", "")


@unittest.skipUnless(IMAGE, "REPONAUT_IMAGE not set")
class DockerSecurityAcceptanceTests(unittest.TestCase):
    def test_sandbox_policy_probe(self):
        result = probe(IMAGE)
        self.assertEqual(result["state"], "POLICY_CHECKED")

    def test_hostile_container_restrictions(self):
        test_code = b"""
import os, socket, subprocess, unittest
from pathlib import Path

class Restrictions(unittest.TestCase):
    def test_enforced(self):
        # Non-root nobody UID
        self.assertEqual(os.getuid(), 65534)
        # Read-only root filesystem
        with self.assertRaises(OSError):
            Path('/reponaut-should-fail').write_text('x')
        # No docker socket
        self.assertFalse(Path('/var/run/docker.sock').exists())
        # No network egress
        with self.assertRaises(OSError):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(1)
            try:
                sock.connect(('1.1.1.1', 443))
            finally:
                sock.close()
        # /tmp is noexec
        script = Path('/tmp/try_exec.sh')
        script.write_text('#!/bin/sh\\necho bad\\n')
        os.chmod(script, 0o755)
        with self.assertRaises(PermissionError):
            subprocess.run([str(script)], check=True)
        # Sensitive env vars absent
        for key in ('GH_TOKEN', 'GITHUB_TOKEN', 'OPENAI_API_KEY', 'AWS_SECRET_ACCESS_KEY'):
            self.assertNotIn(key, os.environ)
"""
        res = execute({"test_restrict.py": test_code}, "test_restrict.py", IMAGE)
        self.assertEqual(res["code"], 0, res["log"])
        self.assertIn("OK", res["log"])

    def test_path_traversal_rejected_inside_worker(self):
        with self.assertRaises(ValueError):
            execute({"../escape.py": b"x = 1\n", "test_ok.py": b""}, "test_ok.py", IMAGE)

    def test_off_by_one_repair_verified_in_docker(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "proj"
            root.mkdir()
            (root / "limit.py").write_text(
                'def ok(x):\n    """\n'
                "    >>> ok(8)\n    False\n"
                "    >>> ok(9)\n    False\n"
                "    >>> ok(10)\n    True\n"
                "    >>> ok(11)\n    True\n"
                "    >>> ok(12)\n    True\n"
                '    """\n    return x >= 11\n'
            )
            (root / "test_limit.py").write_text(
                "import unittest\nfrom limit import ok\n"
                "class T(unittest.TestCase):\n"
                "    def test_low(self): self.assertFalse(ok(8))\n"
                "    def test_high(self): self.assertTrue(ok(12))\n"
            )
            home = Path(folder) / "home"
            code = main(["--home", str(home), "--json", "run", str(root), "--image", IMAGE])
            self.assertEqual(code, 0)
            # Original working tree must remain untouched.
            self.assertIn("return x >= 11", (root / "limit.py").read_text())
