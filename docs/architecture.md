# Architecture

The CLI routes read-only indexing, advisory review, repair, verification and explicit remote actions.
Each module owns one boundary.

| Module | Responsibility |
|---|---|
| config | Explicit TOML and environment settings with bounded execution limits |
| security | Shared secret redaction, credential env checks, path traversal and archive safety guards |
| worktree | Disposable detached Git worktree creation, validated writes, diffing, and cleanup |
| lifecycle | Validate allowed checkpoint transitions |
| metadata | Bounded project, build-system, dependency, entry-point, workflow, and doc inspection |
| languages | Experimental regex-based symbol and import adapters for JS/TS/Go/Rust/Java/C/C++ |
| lsp | Installed LSP server discovery and bounded JSON-RPC 2.0 stdio framing |
| multi_arg | Bounded 2-4 argument and sequence `len(...)` operator repair |
| dashboard | Read-only loopback HTTP dashboard (`127.0.0.1`) with strict CSP and HTML escaping |
| rules | Extended deterministic defect rules (RN006-RN012) and security-disclosure rules (RNS001-RNS004) |
| index | Bounded traversal, approximate ignore matching, AST analysis, symbols, deps, reverse deps, and call graph |
| store | SQLite cache, FTS5, immutable event triggers, SHA-256 artifacts and event chain |
| repair | Literal example extraction, contract validation, operator and off-by-one modelling, root cause, explainable ranking, and unified diff |
| advisor | Optional bounded model requests (incl. openai_compatible), secret redaction, validated output and cache |
| runner | Disposable Docker processes and four-stage unittest comparison |
| github | Remote previews, approval revalidation, draft creation, monitoring and follow-up classification |
| cli | Orchestration, persisted checkpoints, snapshot checks, security-scan, summary, and exit status |

An analysis records STARTED and INDEXED. Discovery may record SUSPECTED or NO_SUPPORTED_FINDINGS.
Repair records the input contract and snapshot before proposing a patch. Verification checkpoints
each successful stage. Failed isolation blocks progress. A mismatched result is INCONCLUSIVE.
Only PATCH_VERIFIED runs with a matching Git base can enter publication previews.

Artifact names are SHA-256 digests. Git blob identities use Git's traditional SHA-1 format for
interoperability. SQLite transactions serialize event append and single-use approval consumption.
Local storage is trusted. A crash after a remote write requires reconciliation by the operator.

The CLI uses the standard library so installation and tests work offline. The workflow is
synchronous and runs at most one worker per invocation. No daemon, queue or continuous watcher.

The management module owns diagnostics, discovery lookups and cancellation requests.
The expressions module uses a bounded AST interpreter, with no eval, imports or dynamic
calls into the target. The independent reviewer checks both the allowed source operator
change and the exact regression test structure. The policy module supplies a fixed
preflight check that runs before each worker loads its payload. The reporting module
renders Markdown from audited records and computes per-attempt metrics. A linked retry
counts as a separate attempt. Rates with no observations are represented by JSON null.
