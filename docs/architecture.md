# Architecture

The CLI routes read-only indexing, advisory review, repair, verification and explicit remote actions.
Each module owns one boundary.

| Module | Responsibility |
|---|---|
| config | Explicit TOML and environment settings with bounded execution limits |
| lifecycle | Validate allowed checkpoint transitions |
| index | Bounded traversal, approximate ignore matching, AST analysis, symbols and import edges |
| store | SQLite cache, FTS5, immutable event triggers, SHA-256 artifacts and event chain |
| repair | Literal example extraction, contract validation, comparison and arithmetic candidate modelling and unified diff |
| advisor | Optional bounded model requests, validated output and cache |
| runner | Disposable Docker processes and four-stage unittest comparison |
| github | Remote previews, approval revalidation, draft creation and monitoring |
| cli | Orchestration, persisted checkpoints, snapshot checks and exit status |

An analysis records STARTED and INDEXED. Discovery may record SUSPECTED or NO_SUPPORTED_FINDINGS.
Repair records the input contract and snapshot before proposing a patch. Verification checkpoints
each successful stage. Failed isolation blocks progress. A mismatched result is INCONCLUSIVE.
Only PATCH_VERIFIED runs with a matching Git base can enter publication previews.

Artifact names are SHA-256 digests. Git blob identities use Git's traditional SHA-1 format for
interoperability. SQLite transactions serialize event append and single-use approval consumption.
Local storage is trusted. A crash after a remote write requires reconciliation by the operator.

The CLI uses the standard library so installation and tests work offline. The workflow is
synchronous and runs at most one worker per invocation. No daemon, queue or continuous watcher.
