# Changelog

## 1.1.0 (2026-12-30)

- Added bounded multi-argument (2–4 args) and sequence `len(...)` repair support (`multi_arg.py`)
  with independent structural review (`MultiArgRegression`) in `reviewer.py`.
- Added read-only loopback web dashboard (`dashboard.py`, `reponaut dashboard [--port PORT]`)
  with strict CSP, XSS HTML escaping, `/api/status`, and `/run/<id>` patch/root-cause views.
- Added LSP server discovery and bounded JSON-RPC 2.0 `Content-Length` framing (`lsp.py`,
  `reponaut languages`).
- Added `--compact` output support for `reponaut defects list`.
- Added `windows-latest` Python 3.13 matrix entry and `concurrency` cancel-in-progress to CI.

## 1.0.1 (2026-12-30)

- Fixed `RN010` false positive on `break`/`continue` inside loops nested within `finally` blocks
  (discovered by dogfooding on `pallets/click`).
- Fixed `RN008` false positive on idiomatic unreachable `yield` / `yield from` statements after
  `raise`/`return` used to keep a function as a generator.
- Bumped AST cache prefix to `ast6-` so previously scanned repositories reflect the updated rules.
- Removed duplicate raw JSON `root_cause` row from Markdown reports.
- Added `--compact` human-readable summary output for `analyze`, `discover`, and `security-scan`.

## 1.0.0 (2026-12-30)

First stable release covering the complete local Python repository intelligence, evidence-driven
repair, Docker sandbox isolation, GitHub approval workflow, and CI monitoring engine.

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
- Added bounded numeric-loop integer precision repair (`numeric_loops.py`) verified live against
  `TheAlgorithms/Python` `maths/trailing_zeroes.py` at `0751a5ac` (`PATCH_VERIFIED`, exact match).
- Passed all 20/20 `scripts/check_release.py` gates on macOS ARM64 Docker Desktop 29.10.2,
  with zero known vulnerabilities from `pip-audit` and zero tracked credentials.
