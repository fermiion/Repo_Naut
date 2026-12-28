"""Human-readable, reproducible summaries without raw test logs or model output."""

import json

from .store import Record, Store, encode


def render(store: Store, run: str) -> str:
    history = store.audit(run)["events"]
    record: Record = json.loads(store.get(history[-1]["ref"]))
    lines = ["# RepoNaut engineering report", "", "| Field | Value |", "|---|---|"]
    for name in (
        "run",
        "operation",
        "state",
        "parent",
        "base",
        "snapshot",
        "image",
        "file",
        "function",
        "line",
        "patch",
        "contract_hash",
        "family",
        "evidence",
        "reason",
        "python_files",
        "symbols",
        "frameworks",
        "candidate_id",
        "index_seconds",
        "review_seconds",
        "elapsed_seconds",
        "static_suspicions",
        "explanation",
        "root_cause",
        "derived_inputs",
        "original",
        "candidate",
        "authorization_scope",
    ):
        if name in record and record[name] is not None:
            # Escape control characters and Markdown delimiters in untrusted values.
            label = encode(record[name]).decode().replace("|", r"\u007c").replace("`", r"\u0060")
            lines.append(f"| {name} | `{label}` |")
    lines.extend(
        [
            "",
            "## Checkpoints",
            "",
            " → ".join(e["state"] for e in history),
            "",
            "Run event hash",
            "",
            "    " + history[-1]["hash"],
        ]
    )
    if "cases" in record:
        lines.extend(
            [
                "",
                "## Contract evidence",
                "",
                "| Input | Expected | Before | Predicted after |",
                "|---:|---:|---:|---:|",
            ]
        )
        for case in record["cases"]:
            lines.append(
                f"| {case['input']} | {case['expected']} | {case['before']} | {case.get('after', 'unknown')} |"
            )
    if "checks" in record and isinstance(record["checks"], dict):
        lines.extend(["", "## Worker exit codes", ""])
        for stage, result in record["checks"].items():
            lines.append(f"- {stage} returned {result['code']}")
        lines.extend(
            [
                "",
                "A reproduced test failure normally returns 1. The final state records whether all checks passed.",
            ]
        )
    if "findings" in record:
        lines.extend(
            [
                "",
                "## Discovery",
                "",
                f"Static suspicions {len(record['findings'])}",
                "",
                f"Repair candidates {len(record.get('contract_candidates', []))}",
            ]
        )
    lines.extend(
        [
            "",
            "## Scope",
            "",
            "Only a PATCH_VERIFIED result records successful worker verification.",
            "Static examples do not establish correctness for all inputs. Inspect the complete JSON and patch locally before approving changes.",
            "",
        ]
    )
    return "\n".join(lines)


def metrics(store: Store) -> Record:
    """Count each workflow once. Retries linked as new runs are separate attempts."""
    from collections import Counter

    history = store.audit()
    runs: dict[str, list[str]] = {}
    latest: dict[str, str] = {}
    for event in history["events"]:
        run = event["run"]
        runs.setdefault(run, []).append(event["state"])
        latest[run] = event["ref"]
    outcomes: Counter[str] = Counter()
    monitors: Counter[str] = Counter()
    attempted = reproduced = verified = 0
    for run, timeline in runs.items():
        report = json.loads(store.get(latest[run]))
        if timeline[-1] == "MONITORED":
            monitors[report["status"]] += 1
            continue
        if "operation" not in report:
            continue
        outcomes[report["state"]] += 1
        if "checks" in report:
            attempted += 1
            reproduced += int("REPRODUCTION" in timeline)
            verified += int("PATCH_VERIFIED" in timeline)
    return {
        "workflows": sum(outcomes.values()),
        "outcomes": dict(outcomes),
        "monitor_outcomes": dict(monitors),
        "verification_attempts": attempted,
        "reproduced": reproduced,
        "verified": verified,
        "reproduction_rate": reproduced / attempted if attempted else None,
        "verification_rate": verified / attempted if attempted else None,
        "usage": store.usage(),
        "budget": store.budget(),
    }
