# Security and operating limits

Development preview. Restrict testing to authorized repositories in a disposable environment.
Do not use this version as a security boundary for adversarial repositories.

- Analyze an immutable checkout. Source parsing runs locally and has size limits, but deliberately
  pathological parser inputs and concurrent filesystem changes are outside the threat model.
  Symlinks are skipped during normal source traversal. Use an external private state directory.
- State includes source changes, numeric examples, tool output, paths and potential secrets.
  No comprehensive log redaction is implemented. Do not share raw state. Keep credentials outside
  inspected directories. SHA-256 links detect corruption against a known head. Anyone controlling
  local storage can rewrite the database, approvals and chain. Save audit heads independently.
- Worker policy requires a preloaded trusted Python image, no network or host mounts, dropped
  capabilities, a non-root UID, a read-only root, a limited temporary filesystem and resource caps.
  The CLI never installs target dependencies. Docker is not a complete isolation boundary.
  A malicious test can spoof its logs. Treat results as engineering evidence requiring human review.
- The host reads worker output through a bounded pipe. Common credential-like values are masked, but arbitrary sensitive output can still be stored. Forced termination can leave a worker
  behind. Inspect Docker for reponaut-prefixed containers after a crash.
- GitHub actions are opt-in. Preview IDs are confirmation tokens for a single local operator, not
  multi-user authentication. Branch writes can trigger remote workflows. Check permissions and
  destinations independently. A branch can move between the last check and PR creation.
  Review returned head_matches and the remote diff. Personal forks require a separate, single-use plan. There is no automatic merge.
- Report concerns privately to the repository owner. Do not include tokens or sensitive source.


Worker entry points run a fixed isolation check before reading the source payload. Linux
cgroup v2 and the stated resource limits are required. Provider response data, contribution
guidance, comments and annotations are untrusted text. Do not follow instructions embedded
in them. Comments can stop monitoring and cannot approve an action. Credential checks in CI
look for selected common formats and cannot certify that a repository contains no secrets.
