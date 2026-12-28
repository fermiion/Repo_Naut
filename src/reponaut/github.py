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


def monitor(repo: str, number: int) -> Record:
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
    return {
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
        result["explanation"] + "\n\nAdded a contract regression test. "
        "Recorded the baseline, reproduced the mismatch and checked the patched Python unittest suite. "
        "Verification used a Python-only snapshot.\n\nPatch SHA-256: " + result["patch"]
    )
    return {
        "policies": result.get("policies", []),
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


def prepare(
    store: Store, result: Record, repo: str, branch: str, fork: str | None = None
) -> Record:
    plan = preview(result, repo, branch, fork)
    plan.update(expires=int(time.time()) + 600, run=result["run"])
    return {"plan": plan, "approval": store.put(encode(plan)), "diff": result["diff"]}


def publish(store: Store, approval: str) -> Record:
    plan = json.loads(store.get(approval))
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
        "policies": result.get("policies", []),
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
        "approval": store.put(encode(plan)),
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
