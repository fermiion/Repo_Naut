"""Tests for v1.1.0 features: multi-arg/container repair, dashboard, LSP framing, and compact defects."""

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

from reponaut.cli import main
from reponaut.dashboard import make_server
from reponaut.lsp import decode_message, discover_servers, encode_message, language_capabilities
from reponaut.repair import contract, propose
from reponaut.reviewer import inspect_patch
from reponaut.store import Store, encode


class MultiArgAndContainerTests(unittest.TestCase):
    def test_two_arg_arithmetic_repair_and_review(self):
        files = {"ship.py": b"def total(weight, distance):\n    return weight * 2 - distance\n"}
        raw = encode(
            {
                "file": "ship.py",
                "function": "total",
                "cases": [
                    [[2, 5], 9],
                    [[3, 4], 10],
                    [[5, 1], 11],
                ],
            }
        )
        spec = contract(raw)
        report, changes = propose(files, spec)
        self.assertIsNotNone(changes)
        assert changes is not None
        self.assertEqual(report["state"], "PATCH_GENERATED")
        self.assertEqual(report["family"], "multi_arg")
        self.assertEqual(report["candidate"], "+")
        self.assertIn(b"weight * 2 + distance", changes["ship.py"])
        self.assertIn(b"predicate(*args)", changes["test_reponaut_regression.py"])
        inspect_patch(files, changes, spec, report)
        # Re-evaluating the repaired source yields NO_MISMATCH.
        repaired_report, repaired_changes = propose({"ship.py": changes["ship.py"]}, spec)
        self.assertEqual(repaired_report["state"], "NO_MISMATCH")
        self.assertIsNone(repaired_changes)

    def test_three_arg_range_boundary_and_container_len(self):
        files = {"bounds.py": b"def in_range(x, lo, hi):\n    return lo < x <= hi\n"}
        spec = contract(
            encode(
                {
                    "file": "bounds.py",
                    "function": "in_range",
                    "cases": [
                        [[0, 0, 5], True],
                        [[-1, 0, 5], False],
                        [[5, 0, 5], True],
                        [[6, 0, 5], False],
                    ],
                }
            )
        )
        report, changes = propose(files, spec)
        self.assertIsNotNone(changes)
        assert changes is not None
        self.assertEqual(report["original"], "<")
        self.assertEqual(report["candidate"], "<=")
        inspect_patch(files, changes, spec, report)

        # Container length check: idx <= len(items) -> idx < len(items)
        seq_files = {"seq.py": b"def valid_index(items, idx):\n    return idx <= len(items)\n"}
        seq_spec = contract(
            encode(
                {
                    "file": "seq.py",
                    "function": "valid_index",
                    "cases": [
                        [[[10, 20], 0], True],
                        [[[10, 20], 1], True],
                        [[[10, 20], 2], False],
                    ],
                }
            )
        )
        seq_report, seq_changes = propose(seq_files, seq_spec)
        self.assertIsNotNone(seq_changes)
        assert seq_changes is not None
        self.assertIn(b"idx < len(items)", seq_changes["seq.py"])
        inspect_patch(seq_files, seq_changes, seq_spec, seq_report)

    def test_multi_arg_validation_and_ambiguity(self):
        for bad in (
            {"file": "a.py", "function": "f", "cases": [[[1], 1], [[2], 2], [[3], 3]]},
            {"file": "a.py", "function": "f", "cases": [[[1, 2], 1], [[1, 2], 1], [[2, 3], 2]]},
            {
                "file": "a.py",
                "function": "f",
                "cases": [[[1, 2], 1], [[2, 3, 4], 2], [[3, 4], 3]],
            },
        ):
            with self.assertRaises(ValueError):
                contract(encode(bad))


class DashboardTests(unittest.TestCase):
    def test_read_only_dashboard_endpoints_and_xss_escape(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "home")
            self.addCleanup(store.db.close)
            store.record(
                "abcdef0123456789",
                "PATCH_VERIFIED",
                {
                    "run": "abcdef0123456789",
                    "operation": "run",
                    "state": "PATCH_VERIFIED",
                    "root": "<script>alert(1)</script>",
                    "file": "app.py",
                    "diff": "--- a/app.py\n+++ b/app.py\n",
                    "root_cause": {"mechanism": "boundary"},
                    "elapsed_seconds": 0.42,
                },
                finished=True,
            )
            server = make_server(store, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(2)))

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("default-src 'none'", resp.headers["Content-Security-Policy"])
                self.assertEqual(resp.headers["X-Frame-Options"], "DENY")
                html_body = resp.read().decode()
                self.assertNotIn("<script>alert(1)</script>", html_body)
                self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_body)

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as resp:
                data = json.loads(resp.read().decode())
                self.assertEqual(data["event_count"], 1)
                self.assertEqual(data["runs"][0]["run"], "abcdef0123456789")

            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/run/abcdef0123456789", timeout=5
            ) as resp:
                detail = resp.read().decode()
                self.assertIn("Patch Diff", detail)
                self.assertIn("boundary", detail)

            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/run/not-valid!", timeout=5)
            self.assertEqual(ctx.exception.code, 404)

            req = urllib.request.Request(f"http://127.0.0.1:{port}/", method="POST")
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 405)


class LspAndCliTests(unittest.TestCase):
    def test_lsp_framing_and_discovery(self):
        msg = {"jsonrpc": "2.0", "id": 1, "method": "initialize"}
        frame = encode_message(msg)
        self.assertIsNone(decode_message(frame[:10]))
        parsed, rest = decode_message(frame) or (None, b"")
        self.assertEqual(parsed, msg)
        self.assertEqual(rest, b"")
        with self.assertRaises(ValueError):
            decode_message(b"Bad-Header: 1\r\n\r\n{}")
        servers = discover_servers()
        self.assertTrue(len(servers) >= 5)
        caps = language_capabilities()
        self.assertEqual(caps["tiers"]["Python"], "complete")
        self.assertIn("lsp_servers", caps)

    def test_cli_languages_and_compact_defects(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "proj"
            root.mkdir()
            (root / "bad.py").write_text("def f(a=[]):\n    return a\n")
            home = Path(folder) / "home"

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main(["--home", str(home), "--json", "languages"]), 0)
            self.assertEqual(json.loads(buf.getvalue())["tiers"]["Python"], "complete")

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main(["--home", str(home), "--json", "discover", str(root)]), 0)

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main(["--home", str(home), "--compact", "defects", "list"]), 0)
            self.assertIn("[RN001]", buf.getvalue())
