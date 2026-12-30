# Roadmap

Stable release `1.1.0` (Python-first bounded analysis, verified repair, read-only local dashboard, LSP framing, and Windows/Linux/macOS CI). See [measured results](docs/evaluation.md) for exact verified outcomes and honest scope limits.

| Phase | Implemented | Remaining |
|---|---|---|
| 1 Foundation | src package, settings, event logs, wheel, tests, CI definition | Branch rules and release review |
| 2 Intelligence | Python AST, syntactic calls, resolved local call graph, imports, reverse deps, metadata/docs inventory, experimental JS/TS/Go/Rust/Java/C/C++ adapters, LSP discovery & JSON-RPC framing, FTS, cache | Full Git semantics, tree-sitter AST parsers |
| 3 AI | Seven advisory adapters (incl. openai_compatible), role routing, secret redaction, local-only controls and estimated budget reservations | Live validation and billing reconciliation |
| 4 Discovery | Twelve static defect rules (RN001-RN012), four security-disclosure rules (RNS001-RNS004), doctest and literal test contracts | Broader defect families and triage |
| 5 Evidence | Chained records, optional external anchor check, explainable candidate ranking with score breakdowns | Managed anchor storage and richer severity modelling |
| 6 Execution | Worker policy (verified on Linux CI & macOS ARM64 Docker Desktop cgroup v2), kernel interface/route checks, Docker security acceptance tests, five Docker exercises, disposable Git worktree helper, archive/path safety checks | Stronger containment and independent review |
| 7 Root cause | Comparison, arithmetic, off-by-one, and branch witnesses with structured root cause and dependent impact | General execution path analysis |
| 8 Repair | Boundary, equality, arithmetic, off-by-one constant (+/-1), bounded conditional, numeric-loop precision, and 2-4 arg / sequence `len(...)` repairs | Arbitrary loops, concurrency and general multi-file algorithms |
| 9 Verification | Structural diff review (operators, +/-1 constants, and multi-arg) and four test stages | Broader regression and review gates |
| 10 Orchestration | Guarded checkpoints, cancellation, replay and three advisory roles | Full recovery and independent repair agents |
| 11 GitHub | Tree comparison, guidance excerpts, paginated duplicate heuristics | Complete policy interpretation beyond explicit bans |
| 12 Authorization | Fork, branch and draft previews, separate revocable approvals | Live write validation |
| 13 CI review | Live PR polling, warning/failure triage, comment stop signals and follow-up action classification | Automated follow-up repair and authorized updates |
| 14 Evaluation | Five fixtures, off-by-one Docker test, installed packages and four historical examples | Independent real-world patch verification |
| 15 Hardening | Limits, refusal tests, centralized secret redaction, zip/tar/path guards, host+in-worker path traversal rejection, non-root Dockerfile, dependency checks | Independent security review and more platforms |
| 16 Release | Clean installs, 20-gate release preflight, non-root CLI container image, CLI guide, `--compact` / `summary` / `storage` / `security-scan` / `languages` commands, Linux/macOS/Windows CI | External real-world PR authorization and third-party audit |
| 17 Expansion | Read-only local loopback web dashboard (`127.0.0.1`), LSP framing, Windows CI matrix | Distributed workers, IDE plugins, tree-sitter parsers |

Release gates remain repository intelligence, verified repair, authorized contribution, continuous
engineering and finally stable release. Do not promote based solely on synthetic performance.
