"""Command interface and checkpointed local workflow."""

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import __version__, github
from .advisor import PROVIDERS, panel, review
from .config import Settings
from .dashboard import make_server
from .index import scan
from .isolation import probe
from .lifecycle import validate
from .lsp import language_capabilities
from .management import manage, register, shorthand
from .repair import contract, propose, ranked
from .reporting import format_scan, format_summary, metrics, render
from .reviewer import inspect_patch
from .runner import verify
from .store import Record, Store, encode


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="reponaut", description="RepoNaut | Python repository intelligence and repair"
    )
    p.add_argument("--version", action="version", version=f"RepoNaut {__version__}")
    p.add_argument("--config", type=Path, help="explicit operator TOML settings")
    p.add_argument("--verbose", action="store_true", help="emit JSON workflow events to stderr")
    p.add_argument("--home", help="external state directory")
    p.add_argument("--json", action="store_true", help="compact machine-readable report")
    p.add_argument(
        "--compact",
        action="store_true",
        help="concise human-readable summary for analyze, discover, and security-scan",
    )
    sub = p.add_subparsers(dest="command")
    register(sub)
    sub.add_parser("metrics", help="summarize audited local workflow outcomes")
    sub.add_parser("budget", help="show UTC request and cost reservations")
    sub.add_parser("usage", help="aggregate reported token counts for accepted model responses")
    sub.add_parser("version", help="print version")
    sub.add_parser("languages", help="show language support tiers and installed LSP servers")
    dash = sub.add_parser("dashboard", help="serve read-only local state dashboard on 127.0.0.1")
    dash.add_argument("--port", type=int, default=8765)
    sandbox = sub.add_parser("check-sandbox", help="probe Docker restrictions using a fixed test")
    sandbox.add_argument("--image")
    for name, help_text in [
        ("analyze", "index Python files and dependencies"),
        ("discover", "rank unverified correctness findings"),
        ("security-scan", "list security-sensitive findings for responsible disclosure"),
        ("search", "search indexed symbols"),
        ("repair", "prepare a contract-based patch"),
        ("run", "prepare and verify a patch in Docker"),
    ]:
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("repo", type=Path)
        if name == "search":
            cmd.add_argument("query")
        if name in ("repair", "run"):
            source = cmd.add_mutually_exclusive_group()
            source.add_argument("--candidate", help="snapshot-bound ID from discover")
            source.add_argument(
                "--contract", type=Path, help="default: infer from literal examples and tests"
            )
            cmd.add_argument("--provider", choices=sorted(PROVIDERS))
            cmd.add_argument("--model")
            cmd.add_argument(
                "--panel", action="store_true", help="request three separate advisory reviews"
            )
            cmd.add_argument("--image", help="preloaded Python image pinned by digest")
            if name == "run":
                cmd.add_argument("--mode", choices=["autonomous"], default="autonomous")
    for name in ["report", "summary", "resume", "verify", "audit", "stage", "contribute", "patch"]:
        cmd = sub.add_parser(name)
        if name != "audit":
            cmd.add_argument("run")
        if name == "report":
            cmd.add_argument("--markdown", action="store_true")
        if name == "audit":
            cmd.add_argument(
                "--anchor", help="require this previously saved event hash in the chain"
            )
        if name in ("resume", "verify"):
            cmd.add_argument("--image")
        if name == "contribute":
            cmd.add_argument("--image")
            cmd.add_argument("--fork", help="existing direct fork holding the verified branch")
        if name in ("stage", "contribute"):
            cmd.add_argument("--github", required=name == "stage")
            cmd.add_argument("--branch", required=name == "stage")
    cmd = sub.add_parser("fork", help="preview a personal fork for a verified contribution")
    cmd.add_argument("run")
    cmd.add_argument("--github", required=True)
    cmd.add_argument("--destination", required=True)
    cmd = sub.add_parser("revoke", help="permanently invalidate a preview")
    cmd.add_argument("approval")
    cmd = sub.add_parser("publish", help="explicitly authorize one reviewed remote action")
    cmd.add_argument("--approve", required=True)
    cmd = sub.add_parser("monitor", help="read current PR checks and reviews")
    cmd.add_argument("github")
    cmd.add_argument("number", type=int)
    cmd.add_argument(
        "--details",
        action="store_true",
        help="include review comments and failed check annotations",
    )
    cmd.add_argument("--polls", type=int, choices=range(1, 21), default=1, metavar="1..20")
    return p


def blobs(files: dict[str, bytes]) -> dict[str, str]:
    return {
        path: hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()
        for path, data in files.items()
    }


def workflow(
    args: argparse.Namespace, store: Store, root: Path, previous: Record | None = None
) -> Record:
    start = time.monotonic()
    run = uuid.uuid4().hex[:16]
    result: Record = {"run": run, "root": str(root), "state": "STARTED", "operation": args.command}
    if getattr(args, "provider", None):
        result["review_requested"] = True
    if previous:
        if previous.get("review_requested"):
            result["review_requested"] = True
            result["advice"] = previous["advice"]
            result["reviewed_patch"] = previous["reviewed_patch"]
        result["parent"] = previous["run"]
        result["spec"] = previous["spec"]
        if "contract_source" in previous:
            result["contract_source"] = previous["contract_source"]
            result["derived_inputs"] = previous.get("derived_inputs", [])
            result["failing_sources"] = previous.get("failing_sources", [])

    current: str | None = None

    def save(stage: str, *, finished: bool = False) -> None:
        nonlocal current
        validate(current, stage)
        result["elapsed_seconds"] = round(time.monotonic() - start, 4)
        store.record(run, stage, dict(result, checkpoint=stage), finished=finished)
        current = stage
        result["checkpoint"] = stage
        if args.verbose:
            print(
                json.dumps({"run": run, "stage": stage, "seconds": result["elapsed_seconds"]}),
                file=sys.stderr,
            )

    try:
        if args.command in ("repair", "run") and args.contract:
            if not args.contract.is_file():
                raise ValueError("Expected a regular contract file")
            with args.contract.open("rb") as stream:
                result["spec"] = contract(stream.read(32769))
        save("STARTED")
        index_start = time.monotonic()
        report, files = scan(root, store)
        result.update(
            index_seconds=round(time.monotonic() - index_start, 6),
            python_files=report["python_files"],
            symbols=report["symbols"],
            static_suspicions=len(report["findings"]),
        )
        if store.cancel_requested(run):
            raise KeyboardInterrupt("Cancelled by operator")
        if previous and (
            report["snapshot"] != previous.get("snapshot") or report["base"] != previous["base"]
        ):
            raise ValueError("Changed snapshot. Start a new run.")
        result.update(snapshot=report["snapshot"], base=report["base"], state="INDEXED")
        result["policies"] = report["policies"]
        if previous and result["policies"] != previous.get("policies", []):
            raise ValueError("Changed contribution guidance. Start a new run.")
        if args.command in ("analyze", "discover"):
            result.update(report)
            if args.command == "discover":
                result["contract_candidates"] = ranked(files, report["snapshot"])
                result["state"] = (
                    "SUSPECTED"
                    if report["findings"] or result["contract_candidates"]
                    else "NO_SUPPORTED_FINDINGS"
                )
        else:
            if "spec" not in result:
                candidates = ranked(files, report["snapshot"])
                if getattr(args, "candidate", None):
                    candidates = [c for c in candidates if c["id"] == args.candidate]
                    if not candidates:
                        raise ValueError("Unknown or stale candidate. Run discover again.")
                if not candidates:
                    result.update(state="NO_SUPPORTED_FINDINGS")
                    save(result["state"], finished=True)
                    return result
                if len(candidates) > 1 and args.command != "run":
                    raise ValueError(
                        "Multiple candidates. Select one using --candidate or --contract"
                    )
                result["ranked_ids"] = [item["id"] for item in candidates]
                result["candidate_id"] = candidates[0]["id"]
                result["spec"] = candidates[0]["spec"]
                result["contract_source"] = candidates[0]["sources"]
                result["derived_inputs"] = candidates[0]["derived_inputs"]
                result["failing_sources"] = candidates[0]["failing_sources"]
            result["image"] = args.image
            save("INDEXED")
            spec = result["spec"]
            proposal, changes = propose(files, spec)
            if previous and previous.get("patch") and previous["patch"] != proposal.get("patch"):
                raise ValueError("Changed repair requires a fresh run")
            result.update(proposal)
            if changes:
                if isinstance(proposal.get("root_cause"), dict):
                    proposal["root_cause"]["affected_dependents"] = report.get(
                        "dependents", {}
                    ).get(spec["file"], [])
                if (
                    previous
                    and previous.get("review_requested")
                    and previous["reviewed_patch"] != proposal["patch"]
                ):
                    raise ValueError("Changed repair requires fresh model review")
                result["structural_review"] = inspect_patch(files, changes, spec, proposal)
                result.update(
                    source_hashes=blobs(files),
                    patched_hashes=blobs({**files, **changes}),
                    artifacts={"patch": store.put(result["diff"].encode())},
                )
                if args.command in ("run", "resume", "verify") or args.image:
                    save("PATCH_GENERATED")
                if getattr(args, "provider", None):
                    advisor = panel if args.panel else review
                    review_start = time.monotonic()
                    result["advice"] = advisor(result, args.provider, args.model, store)
                    result["review_seconds"] = round(time.monotonic() - review_start, 6)
                    result["reviewed_patch"] = result["patch"]
                    if result["advice"]["verdict"] == "unsure":
                        result.update(
                            state="INCONCLUSIVE",
                            reason="Advisory review requested human investigation",
                        )
                        save("INCONCLUSIVE", finished=True)
                        return result
                if args.command in ("run", "resume", "verify") or args.image:
                    if report["parse_errors"] or report["skipped"]:
                        raise ValueError("Incomplete Python snapshot")
                    result["artifacts"].update({k: store.put(v) for k, v in changes.items()})
                    result["image"] = args.image
                    verify(files, changes, args.image, result, save, args.settings)
        if current != result["state"]:
            save(result["state"], finished=True)
        return result
    except (ValueError, OSError, SyntaxError, KeyboardInterrupt, RecursionError) as exc:
        result.update(
            state="CANCELLED" if isinstance(exc, KeyboardInterrupt) else "BLOCKED",
            reason=str(exc) if not isinstance(exc, SyntaxError) else "Cannot parse target",
        )
        save(result["state"], finished=True)
        return result


def dispatch(args: argparse.Namespace) -> Record | str:
    cmd = args.command
    root = args.repo.resolve(strict=True) if hasattr(args, "repo") else None
    settings = args.settings = Settings.load(args.config)
    directory_preview = cmd == "contribute" and Path(args.run).is_dir()
    if directory_preview:
        if args.fork:
            raise ValueError("Use a verified run ID to preview a PR from an existing fork")
        root = Path(args.run).resolve(strict=True)
        args.command = "run"
        args.image = args.image or settings.image
        args.provider = args.contract = args.candidate = None
    if cmd == "languages":
        return language_capabilities()
    if cmd == "dashboard":
        store = Store(args.home or settings.home, None, settings)
        server = make_server(store, args.port)
        actual_port = server.server_address[1]
        print(f"RepoNaut dashboard listening on http://127.0.0.1:{actual_port} (Ctrl-C to stop)")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            store.db.close()
        return {"state": "STOPPED", "url": f"http://127.0.0.1:{actual_port}"}
    if cmd in {"check-sandbox", "sandbox"}:
        return probe(args.image or settings.image or "")
    if cmd in ("repair", "run", "resume"):
        if cmd == "run":
            args.image = args.image or settings.image
        if cmd != "resume":
            if args.panel and not args.provider:
                raise ValueError("--panel requires explicit --provider")
            args.model = args.model or settings.model
    store = Store(args.home or settings.home, root, settings)
    try:
        if cmd in {
            "init",
            "doctor",
            "config",
            "cache",
            "storage",
            "models",
            "defects",
            "status",
            "cancel",
        }:
            return manage(args, store)
        if cmd == "security-scan":
            if root is None:
                raise ValueError("Repository path required")
            report, _ = scan(root, store)
            security_items = [f for f in report["findings"] if f.get("responsible_disclosure")]
            return {
                "root": str(root),
                "snapshot": report["snapshot"],
                "security_findings": security_items,
                "count": len(security_items),
                "notice": (
                    "Follow the repository's responsible disclosure policy (SECURITY.md). "
                    "Do not publish unpatched security issues automatically."
                ),
            }
        if cmd == "search":
            rows = store.db.execute(
                "SELECT path,name,kind,line FROM symbols WHERE root=? AND symbols MATCH ? LIMIT 100",
                (str(root), '"' + args.query.replace('"', '""') + '"'),
            )
            return {"matches": [dict(zip(("path", "name", "kind", "line"), r)) for r in rows]}
        if cmd == "metrics":
            return metrics(store)
        if cmd == "budget":
            return store.budget()
        if cmd == "usage":
            return {"usage": store.usage()}
        if cmd == "audit":
            history = store.audit()
            if args.anchor and args.anchor not in {item["hash"] for item in history["events"]}:
                raise ValueError("Previously recorded audit head missing")
            return history
        if cmd == "revoke":
            return github.revoke(store, args.approval)
        if cmd == "fork":
            return github.prepare_fork(store, store.latest(args.run), args.github, args.destination)
        if directory_preview and root is not None:
            if bool(args.github) != bool(args.branch):
                raise ValueError("Specify both --github and --branch to prepare remote staging")
            local = workflow(args, store, root)
            if local["state"] != "PATCH_VERIFIED":
                return local
            if args.github:
                return github.stage(store, local, args.github, args.branch)
            return dict(
                local,
                next_action="Review the patch and policies. Use stage with the run ID, --github and --branch for a branch preview.",
            )
        if cmd == "publish":
            return github.publish(store, args.approve)
        if cmd == "monitor":
            run = uuid.uuid4().hex[:16]
            head = None
            for attempt in range(args.polls):
                if attempt:
                    time.sleep(30)
                status = github.monitor(args.github, args.number, details=args.details)
                if head and status["head"] != head:
                    status["status"] = "HEAD_CHANGED"
                head = status["head"]
                status.update(run=run, poll=attempt + 1)
                store.record(run, "MONITORED", status)
                if status["status"] != "WAITING" or attempt + 1 == args.polls:
                    return status
            raise ValueError("Invalid poll count")
        if cmd in ("report", "summary", "patch", "stage", "contribute", "resume", "verify"):
            if cmd == "summary":
                return format_summary(store, args.run)
            if cmd == "report" and args.markdown:
                return render(store, args.run)
            prior = store.latest(args.run)
            if cmd == "report":
                return prior
            if cmd == "patch":
                if "patch" not in prior:
                    raise ValueError("Run has no patch")
                return store.get(prior["patch"]).decode()
            if cmd == "stage":
                return github.stage(store, prior, args.github, args.branch)
            if cmd == "contribute":
                if not args.github or not args.branch:
                    raise ValueError("Draft preview requires --github and --branch")
                return github.prepare(store, prior, args.github, args.branch, args.fork)
            if prior.get("review_requested") and prior.get("advice", {}).get("verdict") != "agree":
                raise ValueError("Advisory disagreement requires a new reviewed run")
            if "spec" not in prior or "snapshot" not in prior:
                raise ValueError("No repair checkpoint")
            args.image = args.image or settings.image or prior.get("image")
            if not args.image:
                raise ValueError("Verification requires --image or REPONAUT_IMAGE")
            root = Path(prior["root"]).resolve(strict=True)
            if store.home.is_relative_to(root):
                raise ValueError("Unsafe state location")
            return workflow(args, store, root, prior)
        if root is None:
            raise ValueError("Repository path required")
        return workflow(args, store, root)
    finally:
        store.db.close()


def main(argv: list[str] | None = None) -> int:
    p = parser()
    args = p.parse_args(shorthand(sys.argv[1:] if argv is None else argv))
    if not args.command:
        p.print_help()
        return 0
    if args.command == "version":
        print(f"RepoNaut {__version__}")
        return 0
    try:
        output = dispatch(args)
        if isinstance(output, str):
            if hasattr(sys.stdout, "buffer"):
                sys.stdout.buffer.write(output.encode())
            else:
                sys.stdout.write(output)
            return 0
        if args.compact and args.command in ("analyze", "discover", "security-scan"):
            formatted = format_scan(output)
            if hasattr(sys.stdout, "buffer"):
                sys.stdout.buffer.write(formatted.encode())
            else:
                sys.stdout.write(formatted)
            return 1 if output.get("state") in ("BLOCKED", "CANCELLED", "INCONCLUSIVE") else 0
        if args.compact and args.command == "defects" and args.action == "list":
            lines = [
                f"RepoNaut defects ({len(output.get('defects', []))}) run={output.get('run', '?')}"
            ]
            for d in output.get("defects", []):
                tag = f"[{d.get('rule', d.get('kind', '?'))}]"
                loc = f"{d.get('path', '?')}:{d.get('line', '?')}"
                lines.append(
                    f"  {d.get('id', '?')} {tag} {loc} - {d.get('observation') or d.get('explanation', '')}"
                )
            text = "\n".join(lines) + "\n"
            if hasattr(sys.stdout, "buffer"):
                sys.stdout.buffer.write(text.encode())
            else:
                sys.stdout.write(text)
            return 0
        if args.json:
            print(encode(output).decode())
        else:
            print(json.dumps(output, indent=2, sort_keys=True))
        return 1 if output.get("state") in ("BLOCKED", "CANCELLED", "INCONCLUSIVE") else 0
    except (
        subprocess.SubprocessError,
        OSError,
        ValueError,
        sqlite3.Error,
        RecursionError,
        KeyError,
        TypeError,
    ) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
