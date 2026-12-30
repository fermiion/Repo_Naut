"""Human-readable, reproducible summaries without raw test logs or model output."""

import json

from .security import redact_secrets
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
    if "root_cause" in record and isinstance(record["root_cause"], dict):
        rc = record["root_cause"]
        lines.extend(
            [
                "",
                "## Root cause analysis",
                "",
                f"- Mechanism: {rc.get('mechanism', 'unknown')}",
                f"- Alternatives evaluated: {rc.get('alternatives_evaluated', 0)}",
                f"- Failing witnesses: {rc.get('symptom_count', 0)}",
            ]
        )
        dependents = rc.get("affected_dependents")
        if dependents:
            lines.append(f"- Affected dependents: {', '.join(str(d) for d in dependents)}")
    if "findings" in record:
        sec_count = sum(1 for f in record["findings"] if f.get("responsible_disclosure"))
        lines.extend(
            [
                "",
                "## Discovery",
                "",
                f"Static suspicions {len(record['findings'])}",
                "",
                f"Security-sensitive findings (responsible disclosure) {sec_count}",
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
    return redact_secrets("\n".join(lines))


def format_summary(store: Store, run: str) -> str:
    """Compact human-readable terminal summary for a workflow run."""
    history = store.audit(run)["events"]
    record: Record = json.loads(store.get(history[-1]["ref"]))
    out = [
        f"RepoNaut run {run}",
        f"  Operation : {record.get('operation', 'unknown')}",
        f"  State     : {record.get('state', 'unknown')}",
    ]
    if record.get("root"):
        out.append(f"  Target    : {record['root']}")
    if record.get("file"):
        out.append(
            f"  Location  : {record['file']}:{record.get('line', '?')} ({record.get('function', '?')})"
        )
    if record.get("explanation"):
        out.append(f"  Evidence  : {record['explanation']}")
    if isinstance(record.get("root_cause"), dict):
        out.append(f"  Root cause: {record['root_cause'].get('mechanism', 'unknown')}")
    if record.get("derived_inputs"):
        out.append(f"  Derived   : {len(record['derived_inputs'])} oracle inputs")
    if record.get("patch"):
        out.append(f"  Patch hash: {record['patch']}")
    if record.get("reason"):
        out.append(f"  Reason    : {record['reason']}")
    out.append(f"  Stages    : {' -> '.join(e['state'] for e in history)}")
    if "elapsed_seconds" in record:
        out.append(f"  Duration  : {record['elapsed_seconds']}s")
    return redact_secrets("\n".join(out) + "\n")


def format_scan(report: Record) -> str:
    """Compact human-readable summary for analyze, discover, or security-scan output."""
    if "security_findings" in report and "operation" not in report:
        items = report["security_findings"]
        lines = [
            f"RepoNaut security-scan ({report.get('count', len(items))} findings)",
            f"  Target   : {report.get('root', '?')}",
            f"  Snapshot : {report.get('snapshot', '?')}",
        ]
        for item in items[:25]:
            lines.append(
                f"  [{item['rule']}] {item['severity']} {item['path']}:{item['line']} - {item['observation']}"
            )
        if report.get("notice"):
            lines.append(f"  Notice   : {report['notice']}")
        return redact_secrets("\n".join(lines) + "\n")
    arch = report.get("architecture") or {}
    lines = [
        f"RepoNaut {report.get('operation', 'scan')} ({report.get('state', 'unknown')})",
        f"  Run        : {report.get('run', '?')}",
        f"  Target     : {report.get('root', '?')}",
        f"  Base SHA   : {report.get('base') or 'none'}",
        (
            f"  Files      : {report.get('python_files', 0)} Python, {report.get('symbols', 0)} symbols, "
            f"{len(report.get('parse_errors') or {})} parse errors, {report.get('skipped', 0)} skipped"
        ),
    ]
    if report.get("languages"):
        tiers = report.get("language_support") or {}
        lang_str = ", ".join(
            f"{name} ({count}, {tiers.get(name, 'inventory-only')})"
            for name, count in sorted(report["languages"].items())
        )
        lines.append(f"  Languages  : {lang_str}")
    if arch.get("build_systems") or arch.get("test_frameworks"):
        lines.append(
            f"  Stack      : build={','.join(arch.get('build_systems') or ['-'])} "
            f"tests={','.join(arch.get('test_frameworks') or ['-'])}"
        )
    if arch.get("docs_present"):
        lines.append(f"  Docs       : {', '.join(arch['docs_present'])}")
    findings = report.get("findings") or []
    candidates = report.get("contract_candidates") or []
    sec_count = report.get("security_findings", 0)
    lines.append(
        f"  Findings   : {len(findings)} static ({sec_count} security-disclosure), "
        f"{len(candidates)} repair candidates"
    )
    for item in findings[:15]:
        tag = " [SEC]" if item.get("responsible_disclosure") else ""
        lines.append(
            f"    [{item['rule']}]{tag} {item['severity']} {item['path']}:{item['line']} - {item['observation']}"
        )
    if len(findings) > 15:
        lines.append(f"    ... and {len(findings) - 15} more (use --json or defects list)")
    for cand in candidates[:10]:
        spec = cand.get("spec") or {}
        lines.append(
            f"    [CANDIDATE {cand.get('id', '?')}] {spec.get('file', '?')}:{cand.get('line', '?')} "
            f"({spec.get('function', '?')}) score={cand.get('ranking_score', '?')}"
        )
    if "elapsed_seconds" in report:
        lines.append(f"  Duration   : {report['elapsed_seconds']}s")
    return redact_secrets("\n".join(lines) + "\n")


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
