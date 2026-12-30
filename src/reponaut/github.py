"""Explicit GitHub operations on an existing branch, using the user's gh session."""

import json
import re
import subprocess
import time
import urllib.parse
from typing import Any

from .store import Record, Store, encode


def api(repo: str, endpoint: str, payload: Record | None = None) -> Any:
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_][A-Za-z0-9_.-]*", repo):
        raise ValueError("Expected owner/repository")
    cmd = ["gh", "api", "--hostname", "github.com", "repos/" + repo + "/" + endpoint]
    if payload is not None:
        cmd += ["--method", "POST", "--input", "-"]
    response = subprocess.run(
        cmd,
        input=encode(payload) if payload else None,
        capture_output=True,
        check=False,
        timeout=30,
    )
    if response.returncode:
        raise ValueError("GitHub request failed. Check access and remote state before retrying.")
    return json.loads(response.stdout)


def pages(repo: str, endpoint: str, field: str | None = None) -> list[Record]:
    items = []
    for page in range(1, 11):
        separator = "&" if "?" in endpoint else "?"
        suffix = f"{separator}per_page=100" + (f"&page={page}" if page > 1 else "")
        response = api(repo, endpoint + suffix)
        batch = response[field] if field else response
        if not isinstance(batch, list):
            raise TypeError("Unexpected remote listing")
        items.extend(batch)
        if len(batch) < 100:
            return items
    raise ValueError("Remote listing exceeds safe pagination budget")


def classify(text: str) -> str:
    """Labels aid triage only and never trigger commands or further writes."""
    for label, pattern in [
        (
            "STOP",
            r"\b(?:stop|pause|disable|cease)\s+(?:all |the |this )?(?:bot|automation|automated|reponaut)\b|\bdo not (?:push|continue|automate)\b",
        ),
        (
            "INFRASTRUCTURE",
            r"\b(?:runner unavailable|network|rate limit|connection timed out|no space left|502 bad gateway)\b",
        ),
        ("DEPRECATION", r"\b(?:deprecated|deprecation|end of life)\b"),
        ("TEST", r"\b(?:assertionerror|test|tests|pytest|unittest|regression)\b"),
        ("QUALITY", r"\b(?:ruff|mypy|lint|formatting|type checking)\b"),
        ("DOCUMENTATION", r"\b(?:docs?|documentation|readme)\b"),
    ]:
        if re.search(pattern, text, re.IGNORECASE):
            return label
    return "UNCLASSIFIED"


def feedback(repo: str, number: int, checks: list[Record], reviews: list[Record]) -> Record:
    comments = [
        *reviews,
        *pages(repo, f"issues/{number}/comments"),
        *pages(repo, f"pulls/{number}/comments"),
    ]
    notes = []
    for c in comments:
        body = str(c.get("body") or "")
        notes.append(
            {
                "author": (c.get("user") or {}).get("login"),
                "classification": classify(body),
                "url": c.get("html_url"),
                "excerpt": body[:400],
            }
        )
    annotations = []
    # Always prioritize failures, but passing jobs can carry important warnings.
    failures = {"failure", "timed_out", "action_required", "startup_failure"}
    selected = [c for c in checks if c.get("conclusion") in failures]
    selected.extend(
        c
        for c in checks
        if c.get("conclusion") not in failures
        and (c.get("output") or {}).get("annotations_count", 0)
    )
    for check in selected[:5]:
        entries = api(repo, f"check-runs/{int(check['id'])}/annotations?per_page=20")
        if not isinstance(entries, list):
            raise TypeError("Invalid check annotation response")
        for note in entries[:20]:
            message = str(note.get("message") or "")
            annotations.append(
                {
                    "check": check["name"],
                    "level": note.get("annotation_level"),
                    "classification": classify(message),
                    "path": note.get("path"),
                    "line": note.get("start_line"),
                    "excerpt": message[:400],
                }
            )
    return {
        "comments": notes,
        "annotations": annotations,
        "annotations_truncated": len(selected) > 5
        or any((c.get("output") or {}).get("annotations_count", 0) > 20 for c in selected[:5]),
        "stop_requested": any(n["classification"] == "STOP" for n in notes),
    }


def recommend_follow_up(status: str, failed: list[str], extra: Record) -> Record:
    """Classify next safe operator action from monitoring results without mutating remotes."""
    if status == "STOP_REQUESTED":
        return {"action": "stop", "reason": "Maintainer requested automation to stop"}
    if status == "CLOSED":
        return {"action": "stop", "reason": "Pull request is closed"}
    if status == "CHECKS_COMPLETE":
        return {"action": "none", "reason": "All reported checks completed cleanly"}
    if status == "WAITING":
        return {"action": "wait", "reason": "Checks are still pending"}
    labels = {
        *(n["classification"] for n in extra.get("annotations", [])),
        *(n["classification"] for n in extra.get("comments", [])),
    }
    labels.discard("UNCLASSIFIED")
    if failed and labels == {"INFRASTRUCTURE"}:
        return {
            "action": "investigate_infra",
            "reason": "Failures appear infrastructure-related; avoid speculative code edits",
            "categories": sorted(labels),
        }
    if labels & {"TEST", "QUALITY", "DOCUMENTATION", "DEPRECATION"}:
        return {
            "action": "prepare_follow_up",
            "reason": "Review findings and prepare a verified follow-up patch in isolation",
            "categories": sorted(labels),
        }
    return {
        "action": "manual_review",
        "reason": "Insufficient automated classification for follow-up action",
        "categories": sorted(labels),
    }


def monitor(repo: str, number: int, *, details: bool = False) -> Record:
    if number < 1:
        raise ValueError("Invalid pull request")
    pr = api(repo, f"pulls/{number}")
    sha = pr["head"]["sha"]
    checks = pages(repo, f"commits/{sha}/check-runs", "check_runs")
    reviews = pages(repo, f"pulls/{number}/reviews")
    failed = [
        r["name"]
        for r in checks
        if r["status"] == "completed" and r["conclusion"] not in ("success", "neutral", "skipped")
    ]
    pending = [r["name"] for r in checks if r["status"] != "completed"]
    decisions = {}
    for review in reviews:
        if review["state"] in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
            decisions[review["user"]["login"]] = review["state"]
    requested = sorted(user for user, state in decisions.items() if state == "CHANGES_REQUESTED")
    if pr["state"] != "open":
        status = "CLOSED"
    elif requested or failed:
        status = "REVIEW_REQUIRED"
    elif pending or not checks:
        status = "WAITING"
    else:
        status = "CHECKS_COMPLETE"
    extra: Record = {}
    if details and pr["state"] == "open":
        extra = feedback(repo, number, checks, reviews)
        if extra["stop_requested"]:
            status = "STOP_REQUESTED"
        extra["follow_up"] = recommend_follow_up(status, failed, extra)
    elif details:
        extra["follow_up"] = recommend_follow_up(status, failed, {})
    return {
        **extra,
        "url": pr["html_url"],
        "state": pr["state"],
        "head": sha,
        "status": status,
        "failed": failed,
        "pending": pending,
        "changes_requested": requested,
        "checks": [[r["name"], r["status"], r["conclusion"]] for r in checks],
        "reviews": [[r["user"]["login"], r["state"]] for r in reviews],
    }


def check_guidance(result: Record, tree: Record) -> None:
    paths = {
        "contributing.md",
        ".github/contributing.md",
        "docs/contributing.md",
        ".github/pull_request_template.md",
        "code_of_conduct.md",
    }
    remote = {f["path"]: f["sha"] for f in tree["tree"] if f["path"].lower() in paths}
    local = {f["path"]: f.get("blob") for f in result.get("policies", [])}
    if tree["truncated"] or remote != local:
        raise ValueError("Incomplete or changed contribution guidance. Review a fresh checkout.")
    if any(item.get("blocked") for item in result.get("policies", [])):
        raise ValueError("Contribution guidance restricts automated changes")


def context(result: Record, meta: Record, tree: Record) -> Record:
    templates = sorted(
        f["path"]
        for f in tree["tree"]
        if "issue_template" in f["path"].lower() or "pull_request_template" in f["path"].lower()
    )
    return {
        "license": (meta.get("license") or {}).get("spdx_id"),
        "templates": templates[:30],
        "owner": (meta.get("owner") or {}).get("login"),
        "policies": result.get("policies", []),
        "evidence": result.get("explanation"),
        "structural_review": result.get("structural_review"),
        "checks": {name: value["code"] for name, value in result.get("checks", {}).items()},
        "limitations": [
            "Python snapshot only",
            "Human review of license, CLA, DCO and automation rules required",
        ],
    }


def preview(result: Record, repo: str, branch: str, fork: str | None = None) -> Record:
    if result["state"] != "PATCH_VERIFIED" or not result["base"]:
        raise ValueError("Need verified patch and known Git base")
    if not re.fullmatch(r"reponaut/[a-zA-Z0-9_-]+", branch):
        raise ValueError("Expected existing reponaut/<name> branch")
    meta = api(repo, "")
    target = meta["default_branch"]
    if meta["archived"] or target == branch:
        raise ValueError("Invalid destination")
    base = api(repo, "commits/" + urllib.parse.quote(target, safe=""))["sha"]
    if base != result["base"]:
        raise ValueError("Base no longer matches")
    source_repo = fork or repo
    source_id = meta["id"]
    head_ref = branch
    if fork:
        source = api(fork, "")
        if (
            not source.get("fork")
            or source.get("parent", {}).get("id") != meta["id"]
            or source["archived"]
            or source["full_name"].lower() != fork.lower()
        ):
            raise ValueError("Expected a direct active fork of the destination")
        source_id = source["id"]
        head_ref = source["owner"]["login"] + ":" + branch
    head = api(source_repo, "commits/" + branch)["sha"]
    compare = api(source_repo, f"compare/{base}...{head}")
    files = compare["files"]
    if (
        compare["status"] != "ahead"
        or len(files) != 2
        or {f["filename"]: f["status"] for f in files}
        != {result["file"]: "modified", "test_reponaut_regression.py": "added"}
    ):
        raise ValueError("Unrelated remote changes")
    for sha, expected in [(base, result["source_hashes"]), (head, result["patched_hashes"])]:
        tree = api(repo if sha == base else source_repo, "git/trees/" + sha + "?recursive=1")
        check_guidance(result, tree)
        actual = {f["path"]: f["sha"] for f in tree["tree"] if f["path"].endswith(".py")}
        if tree["truncated"] or actual != expected:
            raise ValueError("Remote Python snapshot differs")
        if any(
            f["mode"] not in ("100644", "100755") for f in tree["tree"] if f["path"] in expected
        ):
            raise ValueError("Non-regular Python file")
    title = f"Fix {result['function']} {result.get('family', 'boundary')} calculation"
    existing = pages(repo, "pulls?state=open")
    if any(p["title"] == title or p["head"]["sha"] == head for p in existing):
        raise ValueError("Duplicate or incomplete PR listing")
    issues = pages(repo, "issues?state=open")
    related = [i["html_url"] for i in issues if result["function"].lower() in i["title"].lower()]
    body = (
        f"## Problem\n\n{result['explanation']}\n\n## Change\n\n"
        f"Correct the calculation in {result['file']} and add a contract regression test. "
        "\n\n## Verification\n\n"
        "Recorded the baseline, reproduced the mismatch and checked the patched Python unittest suite. "
        "Verification used a Python-only snapshot.\n\n"
        "RepoNaut generated this change automatically. Please review the examples and assumptions.\n\n"
        "Patch SHA-256 " + result["patch"]
    )
    return {
        **context(result, meta, tree),
        "action": "create-draft-pr",
        "fork": fork,
        "source_id": source_id,
        "source_branch": branch,
        "repository": repo,
        "repository_id": meta["id"],
        "base_sha": base,
        "head_sha": head,
        "patch": result["patch"],
        "related": related,
        "guidelines": f"https://github.com/{repo}/community",
        "request": {"title": title, "body": body, "base": target, "head": head_ref, "draft": True},
    }


def pending(store: Store, result: Record, plan: Record) -> str:
    approval = store.put(encode(plan))
    payload = dict(result, authorization_scope=plan["action"], preview=approval)
    store.record(result["run"], "AWAITING_APPROVAL", payload)
    return approval


def prepare(
    store: Store, result: Record, repo: str, branch: str, fork: str | None = None
) -> Record:
    plan = preview(result, repo, branch, fork)
    plan.update(expires=int(time.time()) + 600, run=result["run"])
    return {"plan": plan, "approval": pending(store, result, plan), "diff": result["diff"]}


def fork_plan(result: Record, repo: str, destination: str) -> Record:
    if result["state"] != "PATCH_VERIFIED" or not result["base"]:
        raise ValueError("Need a verified repair at a known commit")
    meta = api(repo, "")
    if meta.get("private", True) or meta["archived"] or meta.get("allow_forking") is False:
        raise ValueError("Only active public repositories that allow forks are supported")
    identity = subprocess.run(
        ["gh", "api", "--hostname", "github.com", "user", "--jq", ".login"],
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    ).stdout.strip()
    expected = identity + "/" + meta["name"]
    if destination.lower() != expected.lower() or expected.lower() == repo.lower():
        raise ValueError("Expected the signed-in user's fork destination")
    branch = meta["default_branch"]
    base = api(repo, "commits/" + urllib.parse.quote(branch, safe=""))["sha"]
    if base != result["base"]:
        raise ValueError("Fork source changed")
    tree = api(repo, "git/trees/" + base + "?recursive=1")
    check_guidance(result, tree)
    if {f["path"]: f["sha"] for f in tree["tree"] if f["path"].endswith(".py")} != result[
        "source_hashes"
    ]:
        raise ValueError("Fork snapshot differs")
    return {
        **context(result, meta, tree),
        "action": "create-fork",
        "repository": repo,
        "repository_id": meta["id"],
        "destination": expected,
        "branch": branch,
        "base_sha": base,
        "patch": result["patch"],
        "request": {"default_branch_only": True, "name": meta["name"]},
    }


def prepare_fork(store: Store, result: Record, repo: str, destination: str) -> Record:
    plan = fork_plan(result, repo, destination)
    plan.update(expires=int(time.time()) + 600, run=result["run"])
    return {"plan": plan, "approval": pending(store, result, plan), "diff": result["diff"]}


def revoke(store: Store, approval: str) -> Record:
    plan = json.loads(store.get(approval))
    if not isinstance(plan, dict) or plan.get("action") not in {
        "create-fork",
        "create-branch",
        "create-draft-pr",
    }:
        raise ValueError("Expected a preview identifier")
    prior = store.latest(plan["run"])
    with store.db:
        store.db.execute("INSERT INTO used VALUES (?)", (approval,))
    store.record(plan["run"], "REVOKED", dict(prior, approval=approval))
    return {"state": "REVOKED", "run": plan["run"]}


def publish(store: Store, approval: str) -> Record:
    plan = json.loads(store.get(approval))
    if isinstance(plan, dict) and plan.get("action") == "create-fork":
        result = store.latest(plan["run"])
        fresh = fork_plan(result, plan["repository"], plan["destination"])
        fresh.update(run=plan["run"], expires=plan["expires"])
        if fresh != plan or time.time() >= plan["expires"]:
            raise ValueError("Changed or expired fork preview")
        with store.db:
            store.db.execute("INSERT INTO used VALUES (?)", (approval,))
        store.record(plan["run"], "FORK_ATTEMPT", dict(result, approval=approval))
        remote = api(plan["repository"], "forks", plan["request"])
        if remote["full_name"].lower() != plan["destination"].lower():
            raise ValueError("Unexpected fork destination. Inspect the result before proceeding.")
        store.record(plan["run"], "FORK_REQUESTED", dict(result, fork=remote["full_name"]))
        return {
            "state": "FORK_REQUESTED",
            "destination": remote["full_name"],
            "url": remote["html_url"],
        }
    if isinstance(plan, dict) and plan.get("action") == "create-branch":
        return push_branch(store, plan, approval)
    if not isinstance(plan, dict) or plan.get("action") != "create-draft-pr":
        raise ValueError("Expected a draft PR preview")
    result = store.latest(plan["run"])
    fresh = preview(
        result,
        plan["repository"],
        plan.get("source_branch", plan["request"]["head"]),
        plan.get("fork"),
    )
    fresh.update(expires=plan["expires"], run=plan["run"])
    if fresh != plan or time.time() >= plan["expires"]:
        raise ValueError("Expired or changed preview")
    with store.db:
        store.db.execute("INSERT INTO used VALUES (?)", (approval,))
    store.record(plan["run"], "PUBLISH_ATTEMPT", dict(result, approval=approval))
    pr = api(plan["repository"], "pulls", plan["request"])
    store.record(plan["run"], "PUBLISHED", dict(result, url=pr["html_url"]))
    return {"url": pr["html_url"], "head_matches": pr["head"]["sha"] == plan["head_sha"]}


def staging_plan(store: Store, result: Record, repo: str, branch: str) -> Record:
    if result["state"] != "PATCH_VERIFIED" or not result["base"]:
        raise ValueError("A verified Git-based run is required")
    if not re.fullmatch(r"reponaut/[a-zA-Z0-9_-]+", branch):
        raise ValueError("Use a new reponaut/<name> branch")
    meta = api(repo, "")
    if not meta["permissions"].get("push") or meta["archived"] or meta["default_branch"] == branch:
        raise ValueError("Destination is not writable")
    base = api(repo, "commits/" + urllib.parse.quote(meta["default_branch"], safe=""))
    if base["sha"] != result["base"]:
        raise ValueError("Base mismatch")
    tree = api(repo, "git/trees/" + base["sha"] + "?recursive=1")
    check_guidance(result, tree)
    actual = {f["path"]: f for f in tree["tree"] if f["path"].endswith(".py")}
    if tree["truncated"] or {p: f["sha"] for p, f in actual.items()} != result["source_hashes"]:
        raise ValueError("Remote Python snapshot differs")
    if any(f["mode"] not in ("100644", "100755") for f in actual.values()):
        raise ValueError("Unsupported Python tree entry")
    if api(repo, "git/matching-refs/heads/" + branch):
        raise ValueError("Branch name already used")
    changes = []
    for path in [result["file"], "test_reponaut_regression.py"]:
        data = store.get(result["artifacts"][path]).decode()
        changes.append(
            {
                "path": path,
                "mode": actual.get(path, {}).get("mode", "100644"),
                "type": "blob",
                "content": data,
            }
        )
    return {
        **context(result, meta, tree),
        "action": "create-branch",
        "repository": repo,
        "repository_id": meta["id"],
        "branch": branch,
        "base_sha": base["sha"],
        "base_tree": base["commit"]["tree"]["sha"],
        "patch": result["patch"],
        "message": f"fix: correct {result['function']} behaviour and add regression test",
        "changes": changes,
    }


def stage(store: Store, result: Record, repo: str, branch: str) -> Record:
    plan = staging_plan(store, result, repo, branch)
    plan.update(expires=int(time.time()) + 600, run=result["run"])
    return {
        "plan": plan,
        "approval": pending(store, result, plan),
        "diff": result["diff"],
        "warning": "Creating a remote branch can trigger GitHub workflows. Review workflow permissions first.",
    }


def push_branch(store: Store, plan: Record, approval: str) -> Record:
    result = store.latest(plan["run"])
    repo = plan["repository"]
    checked = staging_plan(store, result, repo, plan["branch"])
    checked.update(run=plan["run"], expires=plan["expires"])
    if plan != checked or time.time() >= plan["expires"]:
        raise ValueError("Changed or expired branch approval")
    with store.db:
        store.db.execute("INSERT INTO used VALUES (?)", (approval,))
    store.record(plan["run"], "BRANCH_ATTEMPT", dict(result, approval=approval))
    tree = api(repo, "git/trees", {"base_tree": plan["base_tree"], "tree": plan["changes"]})
    commit = api(
        repo,
        "git/commits",
        {"message": plan["message"], "tree": tree["sha"], "parents": [plan["base_sha"]]},
    )
    if time.time() >= plan["expires"]:
        raise ValueError("Approval expired before branch creation")
    ref = api(repo, "git/refs", {"ref": "refs/heads/" + plan["branch"], "sha": commit["sha"]})
    store.record(plan["run"], "BRANCH_CREATED", dict(result, branch=ref["ref"], head=commit["sha"]))
    return {"branch": ref["ref"], "head": commit["sha"]}
