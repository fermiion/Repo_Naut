"""Operator commands. Diagnostics never transmit project files or print credentials."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
from dataclasses import asdict

from . import __version__
from .advisor import PROVIDERS, review
from .store import Record, Store


def register(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    for name, description in [
        ("init", "initialize private state and an example settings file"),
        ("doctor", "check local tools and audit integrity"),
        ("config", "print effective non-secret settings"),
        ("status", "show a run's checkpoint history"),
        ("cancel", "request a stop at the next checkpoint"),
    ]:
        p = sub.add_parser(name, help=description)
        if name in {"status", "cancel"}:
            p.add_argument("run")
    for name, actions in [
        ("models", ("list", "test")),
        ("sandbox", ("check",)),
        ("cache", ("clear",)),
        ("storage", ("status",)),
        ("defects", ("list", "inspect")),
    ]:
        group = sub.add_parser(name).add_subparsers(dest="action", required=True)
        for action in actions:
            cmd = group.add_parser(action)
            if name == "models" and action == "test":
                cmd.add_argument("--provider", choices=sorted(PROVIDERS), default="ollama")
                cmd.add_argument("--model")
            elif name == "sandbox":
                cmd.add_argument("--image")
            elif name == "defects":
                cmd.add_argument("--run", help="defaults to the latest discovery")
                if action == "inspect":
                    cmd.add_argument("identifier")


def discovery(store: Store, args: argparse.Namespace) -> Record:
    run = args.run
    if not run:
        row = store.db.execute("SELECT run FROM discoveries ORDER BY rowid DESC LIMIT 1").fetchone()
        if not row:
            # Support older state directories without the discovery index.
            for event in reversed(store.audit()["events"]):
                if event["state"] in {"SUSPECTED", "NO_SUPPORTED_FINDINGS"}:
                    record = json.loads(store.get(event["ref"]))
                    if record.get("operation") == "discover":
                        run = event["run"]
                        break
        else:
            run = row[0]
    if not run:
        raise ValueError("Run discover first")
    report = store.latest(run)
    if "contract_candidates" not in report:
        raise ValueError("Expected a completed discovery run")
    items: list[Record] = [
        dict(c, status="SUSPECTED", kind="contract") for c in report["contract_candidates"]
    ]
    items.extend(dict(f, kind="static") for f in report["findings"])
    common = {"run": run, "snapshot": report["snapshot"], "root": report["root"]}
    if args.action == "inspect":
        for item in items:
            if item["id"] == args.identifier:
                return dict(common, defect=item)
        raise ValueError("Unknown defect in this discovery")
    return dict(
        common,
        defects=[
            {k: v for k, v in i.items() if k != "spec"}
            | (
                {"path": i["spec"]["file"], "function": i["spec"]["function"]}
                if "spec" in i
                else {}
            )
            for i in items
        ],
    )


def manage(args: argparse.Namespace, store: Store) -> Record:
    cmd = args.command
    if cmd == "init":
        path = store.home / "settings.example.toml"
        try:
            with path.open("x", encoding="utf-8") as stream:
                stream.write(
                    "# Use --config with your own copy of this file.\n"
                    "daily_requests = 30\ntimeout = 60\nmax_output = 262144\n"
                    '# image = "python@sha256:..."\n# model = "your-local-model"\n'
                )
        except FileExistsError:
            pass
        return {"home": str(store.home), "example": str(path)}
    if cmd == "config":
        return {**asdict(store.settings), "home": str(store.home)}
    if cmd == "doctor":
        return {
            "version": __version__,
            "python": sys.version.split()[0],
            "sqlite": sqlite3.sqlite_version,
            "audit_head": store.audit()["head"],
            "executables": {
                key: bool(shutil.which(key)) for key in ("git", "gh", "docker", "uv", "ollama")
            },
            "image_configured": bool(store.settings.image),
        }
    if cmd == "cache":
        with store.db:
            count = store.db.execute("DELETE FROM cache").rowcount
            store.db.execute("DELETE FROM symbols")
        return {"cleared": count, "audit_preserved": True}
    if cmd == "storage":
        db_path = store.home / "state.db"
        db_bytes = db_path.stat().st_size if db_path.is_file() else 0
        artifact_count = 0
        artifact_bytes = 0
        for child in store.home.iterdir():
            if len(child.name) == 64 and child.is_file():
                artifact_count += 1
                artifact_bytes += child.stat().st_size
        cache_rows = store.db.execute("SELECT count(*) FROM cache").fetchone()[0]
        event_rows = store.db.execute("SELECT count(*) FROM events").fetchone()[0]
        return {
            "home": str(store.home),
            "database_bytes": db_bytes,
            "artifacts": artifact_count,
            "artifact_bytes": artifact_bytes,
            "total_bytes": db_bytes + artifact_bytes,
            "cache_entries": cache_rows,
            "audit_events": event_rows,
        }
    if cmd == "defects":
        return discovery(store, args)
    if cmd == "models":
        if args.action == "list":
            return {
                "models": [
                    {
                        "provider": provider,
                        "local": key is None,
                        "credential_present": bool(os.environ.get(key)) if key else None,
                    }
                    for provider, (_, key) in PROVIDERS.items()
                ],
                "configured_model": store.settings.model,
            }
        data = {
            "original": ">",
            "candidate": ">=",
            "threshold": 3,
            "cases": [
                {"input": x, "expected": x >= 3, "before": x > 3, "after": x >= 3}
                for x in (2, 3, 4)
            ],
        }
        result = review(
            data, args.provider, args.model or store.settings.model or "", store, fresh=True
        )
        return {"provider": args.provider, "response": result}
    if cmd == "status":
        events = store.audit(args.run)["events"]
        return {
            "run": args.run,
            "checkpoint": events[-1]["state"],
            "timeline": [e["state"] for e in events],
            "cancel_requested": store.cancel_requested(args.run),
        }
    if cmd == "cancel":
        store.cancel(args.run)
        return {"run": args.run, "state": "CANCELLATION_REQUESTED"}
    raise ValueError("Unknown operator command")


def shorthand(argv: list[str]) -> list[str]:
    """Expand an explicit path without interpreting an option's value as a target."""
    i = 0
    while i < len(argv):
        value = argv[i]
        if value in ("--home", "--config"):
            i += 2
        elif value.startswith("-"):
            i += 1
        else:
            if "/" in value or value in {".", ".."}:
                return [*argv[:i], "run", *argv[i:]]
            break
    return argv
