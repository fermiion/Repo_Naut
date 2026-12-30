# Development preview

## Unreleased

- Added discovery history, status, cooperative cancellation, verified replay, Markdown
  reports, metrics, local diagnostics and a path-based workflow.
- Extended single-operator repairs to bounded assignments and conditional expressions.
  Added disposable before-and-after regression checks for five project examples.
- Added per-worker isolation checks, advisory request and cost reservations, a local-only
  setting and explicit local fallback.
- Added fork previews, revocation, draft contribution context, feedback classification
  and check annotation triage.
- Recorded historical evaluation including missed defects and a before-and-after detection.
- Added a macOS CI job, a wheel build, a dependency audit and a tracked credential check.
- Added centralized secret redaction, path traversal checks, and zip/tar archive validation (`security.py`).
- Added a disposable Git worktree helper (`worktree.py`) preserving the original working tree.
- Expanded repository intelligence (`metadata.py`, `index.py`) with build/package/doc/workflow inventory,
  reverse dependency graph, and unambiguous local call graph resolution.
- Added static defect rules RN006-RN012 and security-disclosure rules RNS001-RNS004 (`rules.py`),
  plus the `security-scan` CLI command.
- Added literal off-by-one (`±1`) constant repair, structured `root_cause` diagnosis with affected
  dependents, and explainable candidate ranking breakdowns.
- Added `openai_compatible` gateway adapter with validated base URL, outbound/inbound secret redaction,
  CI follow-up action classification, `summary`, and `storage status` commands.
- Hardened worker network isolation verification (`policy.py`) to inspect active (`IFF_UP`)
  interfaces and IPv4/IPv6 routes directly, supporting macOS ARM64 Docker Desktop cgroup v2 kernels.
- Added host-side and in-worker path traversal rejection (exit code 79) in `runner.py`.
- Added live Docker security and end-to-end acceptance tests (`tests/test_docker_security.py`),
  experimental multi-language adapters (`languages.py`), and non-root CLI `docker/Dockerfile`.

The package remains at 0.1.0.dev0 pending live integration validation and review.
