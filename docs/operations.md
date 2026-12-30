# Operator guide

RepoNaut inspects a local directory and writes its state elsewhere. All examples assume
the console command from a Python 3.12 or 3.13 installation is on PATH. Commands also
work with python3 -m reponaut from a trusted checkout.

## Getting started

```sh
export REPONAUT_HOME="$(mktemp -d)"
reponaut init
reponaut doctor
reponaut analyze examples/tariff
reponaut search examples/tariff charge
reponaut discover examples/tariff
reponaut defects list
reponaut repair examples/tariff
```

The tariff example charges 20 at 10 units despite an example requiring zero. The proposed
operator change makes that branch inclusive. Inspect the failing input, both branch traces,
the complete patch and the generated test. A prediction from the static model is a proposal.

Use a reviewed local image from Docker Desktop or another trusted local Linux Docker daemon.
For an already downloaded official image, resolve the digest before testing.

```sh
export REPONAUT_IMAGE="$(docker image inspect python:3.13-slim --format '{{index .RepoDigests 0}}')"
reponaut sandbox check
reponaut --verbose ./examples/tariff
```

Check the terminal state. Only PATCH_VERIFIED satisfies the worker gate. A missing image,
failed policy check or incomplete Python snapshot stops the workflow. RepoNaut never
executes an inspected repository directly on the host. The separate installation script
executes the five trusted project fixtures. Only run that script from a trusted RepoNaut checkout.

## Command reference

Supply global options before the command. --json produces compact JSON, --compact prints a
concise human-readable summary for analyze/discover/security-scan, and --verbose
emits progress to stderr. --config FILE reads explicit operator settings. --home DIR
overrides the state location. --version and --help work without initializing storage.

| Command | Result |
|---|---|
| init, config, doctor | Create state and an example TOML file, inspect settings or check local tools. Doctor checks executable presence and audit integrity. |
| analyze PATH, search PATH QUERY | Index modules, then search symbols in that index. |
| discover PATH | Collect static suspicions and evidence-backed correction candidates. |
| defects list, defects inspect ID | Read the most recent discovery. Add --run ID to select an earlier one. |
| repair PATH | Generate a patch. Supply --contract FILE or --candidate ID to choose the evidence. Add --image IMAGE for worker verification. |
| run PATH --mode autonomous | Select the first ranked candidate and attempt verification. Explicit relative or absolute paths also support the short form. |
| status ID, cancel ID | Read checkpoint history or request cancellation from another terminal. Workers finish the current bounded step before cancellation. |
| resume ID, verify ID | Recompute in a linked run. Supply --image or use the saved or configured image. Changes to the base, snapshot, policy files or patch require a fresh run. |
| report ID, report ID --markdown, summary ID | Full JSON record, shareable Markdown summary, or compact terminal summary. Review for sensitive data before sharing. |
| security-scan PATH | List security-sensitive findings tagged for responsible disclosure (never auto-published). |
| storage status | Inspect SQLite size, artifact count, disk usage, cache entries, and audit event count. |
| languages | Show language support tiers and installed LSP servers detected on PATH. |
| dashboard --port 8765 | Serve a read-only loopback dashboard on `http://127.0.0.1:PORT` for audited runs and metrics. |
| patch ID | Write the proposed unified diff to stdout. |
| models list, models test --provider NAME --model NAME | Inspect configured adapters or send a fresh synthetic request. A hosted test can incur charges. |
| usage, budget, metrics | Inspect reported tokens, daily reservations or aggregate workflow outcomes. |
| audit, audit --anchor HASH | Verify the chain and artifacts. An externally saved head detects removal of anchored history. |
| cache clear | Clear parsed files, model cache and indexed symbols. Preserve run data, plans, usage and budgets. Re-run analyze to restore search. |
| sandbox check, check-sandbox | Run a fixed diagnostic in the pinned worker image. |
| contribute PATH | Verify locally and summarize the next step. Adding --github and --branch prepares a branch preview. |
| fork ID --github UPSTREAM --destination USER/REPO | Preview a personal fork of a public upstream repository. |
| stage ID --github REPO --branch reponaut/NAME | Preview a new branch and commit on a writable matching base. |
| contribute ID --github REPO --branch reponaut/NAME | Preview a draft PR. Add --fork USER/REPO for a verified direct fork. |
| publish --approve HASH, revoke HASH | Consume a single plan to publish or permanently invalidate it. |
| monitor REPO NUMBER --details --polls 3 | Read checks, reviews, issue and inline comments, and check annotations, including warnings on passing jobs. Failures take priority, with up to 20 annotations for each of five checks. Stop on a stop request, changed head, closed PR or a completed decision. |

## Configuration and recovery

```toml
local_only = true
daily_requests = 10
response_tokens = 256
timeout = 60
max_output = 262144
daily_budget_microusd = 0
```

The sample disables hosted requests. The default invokes no model. Choose an adapter
explicitly. Ollama uses the local loopback interface. Select models you have reviewed for
local execution. Hosted credentials come from environment variables listed in the README.
Role-specific overrides use cause_model, repair_model and tests_model. Setting
local_fallback_model permits one switch to Ollama on a transport failure. It cannot route
a request to another hosted service. Rate limits and transient HTTP gateway failures
receive at most two retries. A live models test bypasses the response cache.

Budget reservations apply per state directory and UTC day. Set hosted_request_microusd to
a conservative integer estimate per hosted attempt and daily_budget_microusd to a daily
limit in millionths of a US dollar. An enabled limit refuses requests with no reservation.
The default -1 disables the cost gate. Failed attempts consume reservations. Cache hits
do not. These are operator estimates. Check provider billing separately.

Capture a run ID from --verbose at startup. If work is interrupted after indexing, resume
rechecks the original files and starts a linked attempt without trusting incomplete test
results. An incomplete model review requires a new reviewed run. A crash before evidence
was saved requires a new scan. After an interrupted remote write, inspect the remote branch,
fork or PR before requesting any new preview. Publication is never retried automatically.

SQLite schema version 1 extends earlier unversioned state in place. Newer databases are refused.
Keep a private backup of the entire state directory. Artifact and audit history grow over time.
There is no automatic history deletion.

## Troubleshooting

- A missing Docker command or daemon blocks verification. Start Docker Desktop, check docker info,
  confirm the pinned image exists locally and run the sandbox check. Never disable policy checks.
- NO_SUPPORTED_FINDINGS means no supported correction was found. Review parse failures,
  skipped files, evidence and unsupported constructs before drawing conclusions.
- An unexpected baseline failure, skipped test, inconsistent output or ambiguous repair requires
  human review. Correct the evidence or investigate the test environment before trying again.
- GitHub requires a signed-in gh session with access to the intended repository. Check gh auth
  status in Terminal. Exclude credentials from reports and never publish a state directory.
- Keep the state directory outside any target. Cache clearing leaves audit and approval data intact.
