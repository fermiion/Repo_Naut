"""Tests for security helpers, metadata intelligence, extended rules, repairs, and triage."""

import io
import json
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from reponaut import advisor, github
from reponaut.cli import main
from reponaut.config import Settings
from reponaut.index import inspect_source, scan
from reponaut.languages import SUPPORTED_SUPPORT_TIERS, inspect_foreign
from reponaut.metadata import inspect_metadata
from reponaut.repair import propose, ranked
from reponaut.reviewer import inspect_patch
from reponaut.security import (
    is_credential_env,
    redact_secrets,
    safe_resolve,
    validate_tar_members,
    validate_zip_members,
)
from reponaut.store import Store, encode
from reponaut.worktree import apply_changes, isolated_worktree, worktree_diff


class SecurityHelperTests(unittest.TestCase):
    def test_redaction_and_env_detection(self):
        fake_key = "sk-" + "a" * 24
        fake_aws = "AKIA" + "IOSFODNN7EXAMPLE"
        sample = f"token=supersecret\nAuthorization: Bearer xyz\nkey={fake_key}\n{fake_aws}"
        cleaned = redact_secrets(sample)
        self.assertNotIn("supersecret", cleaned)
        self.assertNotIn(fake_key, cleaned)
        self.assertNotIn(fake_aws, cleaned)
        self.assertIn("[redacted]", cleaned)
        header = "-----BEGIN " + "RSA PRIVATE KEY-----"
        footer = "-----END " + "RSA PRIVATE KEY-----"
        pem = f"{header}\nabc\n{footer}"
        self.assertEqual(redact_secrets(pem), "[redacted-private-key]")
        self.assertTrue(is_credential_env("GITHUB_TOKEN"))
        self.assertTrue(is_credential_env("MY_APP_SECRET"))
        self.assertFalse(is_credential_env("PATH"))

    def test_safe_resolve_and_archives(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            self.assertEqual(safe_resolve(base, "sub/file.py"), (base / "sub/file.py").resolve())
            for bad in ("", "../escape.py", "/etc/passwd", "a/../../b.py", "a\x00b"):
                with self.assertRaises(ValueError):
                    safe_resolve(base, bad)

            zip_path = base / "bad.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("../evil.py", "x = 1")
            with zipfile.ZipFile(zip_path) as zf, self.assertRaises(ValueError):
                validate_zip_members(zf, base)

            sym_zip = base / "sym.zip"
            with zipfile.ZipFile(sym_zip, "w") as zf:
                info = zipfile.ZipInfo("link.py")
                info.external_attr = (0o120777) << 16
                zf.writestr(info, "/etc/passwd")
            with zipfile.ZipFile(sym_zip) as zf, self.assertRaises(ValueError):
                validate_zip_members(zf, base)

            good_zip = base / "good.zip"
            with zipfile.ZipFile(good_zip, "w") as zf:
                zf.writestr("pkg/mod.py", "x = 1")
            with zipfile.ZipFile(good_zip) as zf:
                self.assertEqual(validate_zip_members(zf, base), ["pkg/mod.py"])

            tar_path = base / "bad.tar"
            with tarfile.open(tar_path, "w") as tf:
                link = tarfile.TarInfo("sym")
                link.type = tarfile.SYMTYPE
                link.linkname = "/etc/passwd"
                tf.addfile(link)
            with tarfile.open(tar_path) as tf, self.assertRaises(ValueError):
                validate_tar_members(tf, base)

            good_tar = base / "good.tar"
            with tarfile.open(good_tar, "w") as tf:
                payload = b"ok = True\n"
                member = tarfile.TarInfo("pkg/ok.py")
                member.size = len(payload)
                tf.addfile(member, io.BytesIO(payload))
            with tarfile.open(good_tar) as tf:
                self.assertEqual(validate_tar_members(tf, base), ["pkg/ok.py"])


class WorktreeTests(unittest.TestCase):
    def test_isolated_worktree_preserves_original_repo(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder) / "repo"
            repo.mkdir()
            (repo / "app.py").write_text("def ok(x):\n    return x > 3\n")
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
            subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True)

            with isolated_worktree(repo) as wt:
                written = apply_changes(
                    wt,
                    {
                        "app.py": b"def ok(x):\n    return x >= 3\n",
                        "test_new.py": b"assert True\n",
                    },
                )
                self.assertEqual(written, ["app.py", "test_new.py"])
                diff = worktree_diff(wt)
                self.assertIn("-    return x > 3", diff)
                self.assertIn("+    return x >= 3", diff)
                self.assertIn("test_new.py", diff)
                wt_path = wt

            self.assertFalse(wt_path.exists())
            self.assertEqual((repo / "app.py").read_text(), "def ok(x):\n    return x > 3\n")
            self.assertFalse((repo / "test_new.py").exists())


class ExtendedRulesAndMetadataTests(unittest.TestCase):
    def test_extended_defect_rules(self):
        src = (
            "def f(a):\n"
            "    fh = open('x.txt')\n"
            "    if a == 1 or 'always':\n"
            "        return 1\n"
            "        x = 2\n"
            "    elif a == 1 or 'always':\n"
            "        return 2\n"
            "    try:\n"
            "        if a is 'hi':\n"
            "            pass\n"
            "    except Exception:\n"
            "        pass\n"
            "    finally:\n"
            "        return 0\n"
        )
        rules = {item["rule"] for item in inspect_source(src.encode())["issues"]}
        for code in ("RN006", "RN007", "RN008", "RN009", "RN010", "RN011", "RN012"):
            self.assertIn(code, rules)

        # Nested loop break inside finally and idiomatic generator yield after raise are valid.
        clean_src = (
            "def f():\n"
            "    try:\n"
            "        pass\n"
            "    finally:\n"
            "        while True:\n"
            "            break\n"
            "def gen():\n"
            "    raise RuntimeError('boom')\n"
            "    yield\n"
        )
        self.assertEqual(inspect_source(clean_src.encode())["issues"], [])

    def test_security_disclosure_rules(self):
        src = (
            "import pickle, subprocess, yaml\n"
            "def danger(raw, cmd):\n"
            "    eval(raw)\n"
            "    pickle.loads(raw)\n"
            "    subprocess.run(cmd, shell=True)\n"
            "    yaml.load(raw)\n"
        )
        issues = inspect_source(src.encode())["issues"]
        sec_rules = {i["rule"] for i in issues if i.get("responsible_disclosure")}
        self.assertEqual(sec_rules, {"RNS001", "RNS002", "RNS003", "RNS004"})

        # Safe equivalents must not trigger RNS rules.
        safe_src = (
            "import subprocess, yaml\n"
            "def safe(raw, cmd):\n"
            "    subprocess.run(cmd, shell=False)\n"
            "    yaml.load(raw, Loader=yaml.SafeLoader)\n"
            "    with open('x.txt') as f:\n"
            "        return f.read()\n"
        )
        self.assertEqual(inspect_source(safe_src.encode())["issues"], [])

    def test_metadata_reverse_deps_and_call_graph(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "proj"
            root.mkdir()
            (root / "pyproject.toml").write_text(
                '[project]\nname = "demo"\nversion = "1.0.0"\n'
                'dependencies = ["requests>=2"]\n'
                '[project.scripts]\ndemo = "app:main"\n'
                "[tool.pytest.ini_options]\ntestpaths = ['tests']\n"
            )
            (root / "requirements.txt").write_text("click>=8\n# comment\n")
            (root / "package.json").write_text(
                '{"dependencies": {"lodash": "^4"}, "scripts": {"test": "jest"}}'
            )
            (root / "uv.lock").write_text("version = 1\n")
            (root / "README.md").write_text("# Demo\n")
            (root / "SECURITY.md").write_text("# Security\n")
            (root / "AGENTS.md").write_text("# Agents\n")
            (root / "CODEOWNERS").write_text("* @owner\n")
            (root / ".github" / "workflows").mkdir(parents=True)
            (root / ".github" / "workflows" / "ci.yml").write_text("name: CI\n")
            (root / "helper.py").write_text("def compute(x):\n    return x + 1\n")
            (root / "app.py").write_text(
                "import helper\nfrom helper import compute\n\ndef main():\n    return compute(1)\n"
            )
            meta = inspect_metadata(root, ["unittest"])
            self.assertEqual(meta["project"]["name"], "demo")
            self.assertIn("requests", meta["dependencies"])
            self.assertIn("click", meta["dependencies"])
            self.assertEqual(meta["entry_points"], {"demo": "app:main"})
            self.assertEqual(meta["test_frameworks"], ["npm-test", "pytest", "unittest"])
            self.assertIn("lodash", meta["dependencies"])
            self.assertIn("uv", meta["package_managers"])
            self.assertTrue(meta["security_policy_present"])
            self.assertTrue(meta["agents_md_present"])
            self.assertTrue(meta["codeowners_present"])
            self.assertEqual(meta["workflows"], [".github/workflows/ci.yml"])

            store = Store(Path(folder) / "state", root)
            self.addCleanup(store.db.close)
            report, _ = scan(root, store)
            self.assertEqual(report["dependents"]["helper.py"], ["app.py"])
            self.assertIn("helper.py:compute", report["call_graph"]["app.py:main:4"])
            self.assertEqual(report["language_support"]["Python"], "complete")

    def test_experimental_language_adapters(self):
        self.assertEqual(SUPPORTED_SUPPORT_TIERS["Python"], "complete")
        samples = {
            "JavaScript": b"import fs from 'fs';\nexport function greet(x) {}\nclass App {}\n",
            "TypeScript": b"import { A } from './a';\nexport interface User {}\nfunction run<T>() {}\n",
            "Go": b'import "fmt"\ntype Server struct{}\nfunc (s *Server) Start() {}\n',
            "Rust": b"use std::io;\npub struct Config {}\npub async fn init() {}\n",
            "Java": b"import java.util.List;\npublic class Service {}\n",
            "C": b"#include <stdio.h>\nstruct Node { int x; };\n",
            "C++": b'#include "vec.hpp"\nclass Engine {\n};\n',
        }
        for lang, src in samples.items():
            info = inspect_foreign(lang, src)
            self.assertEqual(info["support"], "experimental")
            self.assertTrue(info["symbols"], lang)
            self.assertTrue(info["imports"], lang)
        self.assertEqual(inspect_foreign("Swift", b"func a() {}")["support"], "inventory-only")


class RepairRankingAndRootCauseTests(unittest.TestCase):
    def test_off_by_one_constant_repair_and_review(self):
        files = {"limit.py": b"def ok(x):\n    return x >= 11\n"}
        spec = {
            "file": "limit.py",
            "function": "ok",
            "cases": [[8, False], [9, False], [10, True], [11, True], [12, True]],
        }
        report, changes = propose(files, spec)
        self.assertIsNotNone(changes)
        assert changes is not None
        self.assertEqual(report["family"], "off_by_one")
        self.assertEqual(report["original"], "11")
        self.assertEqual(report["candidate"], "10")
        self.assertEqual(changes["limit.py"], b"def ok(x):\n    return x >= 10\n")
        self.assertIn("root_cause", report)
        self.assertEqual(report["root_cause"]["symptom_count"], 1)
        review = inspect_patch(files, changes, spec, report)
        self.assertEqual(review["changed_operators"], 1)

    def test_negative_off_by_one_repair(self):
        files = {"neg.py": b"def ok(x):\n    return x >= -4\n"}
        spec = {
            "file": "neg.py",
            "function": "ok",
            "cases": [[-6, False], [-5, True], [-4, True], [-3, True]],
        }
        report, changes = propose(files, spec)
        self.assertIsNotNone(changes)
        assert changes is not None
        self.assertEqual(report["family"], "off_by_one")
        self.assertEqual(report["original"], "-4")
        self.assertEqual(report["candidate"], "-5")
        inspect_patch(files, changes, spec, report)

    def test_explainable_ranking_fields(self):
        files = {
            "shop.py": (
                b'def qualifies(x):\n    """\n'
                b"    >>> qualifies(99)\n    False\n"
                b"    >>> qualifies(100)\n    True\n"
                b"    >>> qualifies(101)\n    True\n"
                b'    """\n    return x > 100\n'
            )
        }
        items = ranked(files, "snap")
        self.assertEqual(len(items), 1)
        self.assertIn("ranking_score", items[0])
        self.assertIn("score_breakdown", items[0])
        self.assertGreater(items[0]["confidence"], 0.5)


class GatewayTriageAndCliTests(unittest.TestCase):
    def test_openai_compatible_url_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            cfg = Path(folder) / "cfg.toml"
            cfg.write_text('openai_base_url = "http://example.com/v1"\n')
            store = Store(Path(folder) / "state", settings=Settings.load(cfg, {}))
            self.addCleanup(store.db.close)
            facts = {"threshold": 5, "original": ">", "candidate": ">=", "cases": []}
            with (
                patch.dict("os.environ", {"OPENAI_COMPATIBLE_API_KEY": "k"}),
                self.assertRaisesRegex(ValueError, "https"),
            ):
                advisor.review(facts, "openai_compatible", "m", store)

            cfg.write_text('openai_base_url = "http://127.0.0.1:8080/v1"\n')
            store2 = Store(Path(folder) / "state2", settings=Settings.load(cfg, {}))
            self.addCleanup(store2.db.close)
            body = encode(
                {"choices": [{"message": {"content": '{"verdict":"agree","reason":"ok"}'}}]}
            )
            with (
                patch.dict("os.environ", {"OPENAI_COMPATIBLE_API_KEY": "k"}),
                patch("urllib.request.build_opener") as op,
            ):
                op.return_value.open.return_value = io.BytesIO(body)
                reply = advisor.review(facts, "openai_compatible", "m", store2)
                self.assertEqual(reply["verdict"], "agree")
                req = op.return_value.open.call_args.args[0]
                self.assertEqual(req.full_url, "http://127.0.0.1:8080/v1/chat/completions")

    def test_ci_follow_up_classification(self):
        self.assertEqual(github.recommend_follow_up("CLOSED", [], {})["action"], "stop")
        self.assertEqual(github.recommend_follow_up("STOP_REQUESTED", [], {})["action"], "stop")
        self.assertEqual(github.recommend_follow_up("CHECKS_COMPLETE", [], {})["action"], "none")
        self.assertEqual(github.recommend_follow_up("WAITING", [], {})["action"], "wait")
        infra = github.recommend_follow_up(
            "REVIEW_REQUIRED", ["ci"], {"annotations": [{"classification": "INFRASTRUCTURE"}]}
        )
        self.assertEqual(infra["action"], "investigate_infra")
        test_fail = github.recommend_follow_up(
            "REVIEW_REQUIRED", ["ci"], {"annotations": [{"classification": "TEST"}]}
        )
        self.assertEqual(test_fail["action"], "prepare_follow_up")
        manual = github.recommend_follow_up("REVIEW_REQUIRED", ["ci"], {})
        self.assertEqual(manual["action"], "manual_review")

    def test_cli_security_scan_storage_and_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "target"
            root.mkdir()
            (root / "bad.py").write_text("def run(x):\n    return eval(x)\n")
            (root / "shop.py").write_text(
                'def qualifies(x):\n    """\n    >>> qualifies(99)\n    False\n'
                "    >>> qualifies(100)\n    True\n    >>> qualifies(101)\n    True\n"
                '    """\n    return x > 100\n'
            )
            home = Path(folder) / "home"
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(
                    main(["--home", str(home), "--json", "security-scan", str(root)]), 0
                )
            sec = json.loads(buf.getvalue())
            self.assertEqual(sec["count"], 1)
            self.assertEqual(sec["security_findings"][0]["rule"], "RNS001")

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main(["--home", str(home), "--json", "repair", str(root)]), 0)
            rep = json.loads(buf.getvalue())
            run_id = rep["run"]

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main(["--home", str(home), "summary", run_id]), 0)
            self.assertIn("Root cause:", buf.getvalue())
            self.assertIn("Patch hash:", buf.getvalue())

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main(["--home", str(home), "report", run_id, "--markdown"]), 0)
            self.assertIn("## Root cause analysis", buf.getvalue())
            self.assertNotIn("| root_cause |", buf.getvalue())

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(
                    main(["--home", str(home), "--compact", "security-scan", str(root)]), 0
                )
            self.assertIn("[RNS001]", buf.getvalue())

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main(["--home", str(home), "--compact", "discover", str(root)]), 0)
            self.assertIn("RepoNaut discover", buf.getvalue())
            self.assertIn("[CANDIDATE", buf.getvalue())

            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main(["--home", str(home), "--json", "storage", "status"]), 0)
            storage = json.loads(buf.getvalue())
            self.assertGreater(storage["audit_events"], 0)
            self.assertGreater(storage["artifacts"], 0)
