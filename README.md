# RepoNaut

[![Release](https://img.shields.io/github/v/release/fermiion/Repo_Naut)](https://github.com/fermiion/Repo_Naut/releases)
[![CI](https://github.com/fermiion/Repo_Naut/actions/workflows/ci.yml/badge.svg)](https://github.com/fermiion/Repo_Naut/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**Release `1.1.0` · Python 3.12+ · Zero third-party runtime dependencies**

[Operator guide](docs/operations.md) · [Measured results](docs/evaluation.md) · [Architecture](docs/architecture.md) · [Security](SECURITY.md) · [Roadmap](ROADMAP.md)

RepoNaut indexes Python repositories (plus experimental JS/TS/Go/Rust/Java/C/C++ adapters and
LSP discovery), detects deterministic bugs and security-disclosure findings, models bounded
functions against their examples, generates minimal patches with regression tests, and verifies
them inside disposable digest-pinned Docker workers.

For example, when the rule says orders of 100 or more qualify, RepoNaut can identify the
single failing input and propose this change:

```diff
-    return total > 100
+    return total >= 100
```

Supported repairs cover strict versus inclusive comparisons, reversed equality checks,
literal off-by-one (`±1`) constant adjustments, single-operator substitutions in bounded
single-arg and 2–4 arg integer/boolean functions (including sequence `len(...)` checks,
assignments, early returns, conditional expressions and range checks), and integer-precision
true-division repairs in bounded numeric loops.
General algorithm synthesis and unattended publishing are intentionally out of scope.

The working tree stays untouched. The engine stores reports and proposed changes separately.

## Try it

From the project root, without downloads or credentials:

```sh
python3 -m reponaut --help
export REPONAUT_HOME="$(mktemp -d)"
python3 -m reponaut init
python3 -m reponaut doctor
python3 -m reponaut analyze examples/shop
python3 -m reponaut search examples/shop qualifies
python3 -m reponaut discover examples/shop
python3 -m reponaut repair examples/shop
python3 -m reponaut repair examples/fees
python3 -m reponaut repair examples/parcel
python3 -m reponaut repair examples/cart
python3 -m reponaut repair examples/tariff
```

The shop promises that orders of 100 or more qualify. Its function returns false at exactly 100.
RepoNaut combines three literal examples from the docstring with two existing assertions, models the comparison, proposes
changing > to >=, and generates a unittest. No target module is imported. Check the intended
behaviour before accepting a doctest as authoritative.

When discovery lists multiple candidates, use the ID of the one you reviewed with
`python3 -m reponaut repair PATH --candidate ID`. The list is ordered by the number
of failing evidence locations and then the number of distinct cases. Ranking does not
measure severity. Any change to the indexed Python snapshot invalidates old candidate IDs.

Use the returned run identifier in place of RUN_ID. Preserve REPONAUT_HOME across commands.
The default location is ~/.reponaut. Keep it outside the inspected project.

```sh
python3 -m reponaut status RUN_ID
python3 -m reponaut report RUN_ID
python3 -m reponaut report RUN_ID --markdown
python3 -m reponaut patch RUN_ID > /tmp/reponaut-review.patch
python3 -m reponaut audit
```

Use --json before the command for compact output. Exit 0 indicates a completed operation,
1 indicates blocked, cancelled or inconclusive work, and 2 indicates a usage or input error.
Always inspect state before taking further action. PATCH_GENERATED is a proposal only.

## Verified results

- **Upstream historical defect (`TheAlgorithms/Python`, `maths/trailing_zeroes.py` at `0751a5ac`)**:
  reproduced and repaired live inside Docker Desktop (`python@sha256:8ecf205d...`) with
  `state: PATCH_VERIFIED`, `exact_source_match: true`, and `checks: {baseline: 0, reproduction: 1, regression: 0, suite: 0}`.
- **Bundled fixtures**: all five examples (`shop`, `fees`, `parcel`, `cart`, `tariff`) passed
  clean offline installation and live Docker verification (`PATCH_VERIFIED`).
- **Synthetic & manifest benchmarks**: 100/100 exact corrections and 100/100 correct abstentions
  on the synthetic threshold suite; precision 1.0, recall 1.0, FPR 0.0 on `examples/manifest.json`.
- **Installed source indexing**: 229 Python files (`packaging`, `pytest`, `hypothesis`),
  0 parse errors, 229/229 warm cache hits.
- **Historical detection**: ANGLE tuple assertion warning disappeared after the upstream fix;
  missed cases are honestly documented in [measured results](docs/evaluation.md).
- **Real-world repository scan (`pallets/click` at `fb0a8e1a`)**: indexed 145 Python files and
  2,118 symbols with 0 parse errors; `--compact discover` completes in ~0.56s with 11 genuine
  findings (after fixing `RN010` and `RN008` false positives in `1.0.1`).
- **Release & security gates**: all 20/20 `scripts/check_release.py` gates passed on macOS ARM64
  Docker Desktop 29.10.2, `pip-audit` reported zero known vulnerabilities across 43 locked
  dev packages, and `scripts/check_secrets.py` reported zero tracked credentials.

## Offline & container installation

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --no-index --no-build-isolation .
.venv/bin/reponaut --version
```

Or build the non-root container image offline:

```sh
docker build -f docker/Dockerfile -t reponaut:1.1.0 .
docker run --rm --read-only --network=none --cap-drop=ALL --security-opt=no-new-privileges \
  --tmpfs=/data/reponaut:rw,uid=65534,gid=65534,size=32m reponaut:1.1.0 --version
```

The small PEP 517 backend builds a pure Python wheel. No third-party runtime dependencies.
Reinstall after local changes or use python3 -m reponaut from the source directory.

## Scope

- Inventory languages (Python `complete`; JS/TS/Go/Rust/Java/C/C++ `experimental`), inspect project metadata/workflows/docs, infer frameworks, parse Python modules, build reverse dependency & unambiguous local call graphs, and search symbols with SQLite FTS5.
- Cache parsing by source digest. Detect static defect rules `RN001`–`RN012` (mutable defaults, literal zero divisors, tuple assertions, duplicate dict keys, enumerate wraparound, swallowed exceptions, literal `is` comparisons, unreachable code, duplicate `if`/`elif`, `return`/`break`/`continue` in `finally`, always-truthy `or` literal, unclosed `open()`).
- Detect security-disclosure findings `RNS001`–`RNS004` (`eval`/`exec`, `pickle`/`marshal` load, `subprocess` `shell=True`, unsafe `yaml.load`) separately via `reponaut security-scan PATH` — never auto-published as public PRs.
- Use `reponaut --compact discover PATH` / `defects list` for concise terminal output, `reponaut summary RUN_ID` for run summaries, `reponaut report RUN_ID --markdown` for shareable reports, `reponaut languages` for LSP/tier status, `reponaut dashboard --port 8765` for a read-only local web dashboard, and `reponaut storage status` to inspect disk usage.
- Resolve simple local imports and show syntactic call names, including calls inside nested definitions. Surface contribution guidance as untrusted text for review. Dynamic imports, namespace ambiguity and full Git ignore semantics are unsupported.
- Model a single simple integer threshold predicate in a root-level module or package with explicit __init__.py files. Select one candidate automatically or supply a reviewed contract. See examples/contract.json.
- Require expected boolean outcomes for the threshold and adjacent integers. Toggle strict versus inclusive comparison. For single integer arithmetic expressions, compare addition, subtraction and multiplication by a literal against at least three distinct integer cases. Reject ambiguous alternatives. Reject inconsistent cases.
- Unsupported patterns and missing evidence do not establish the absence of defects.
- Analyze up to 3,000 Python files, 256 KiB per file and 16 MiB in total. Check skipped and parse_errors. Ignored files and non-Python resources do not enter the test snapshot.

## Verification

Use a trusted, preloaded official Python image with a reviewed immutable digest and a local Docker daemon.
Replace IMAGE with a reference such as python@sha256 followed by a colon and the 64 digest characters.
No images are pulled by the CLI.

```sh
python3 -m reponaut run examples/shop --image IMAGE
python3 -m reponaut run examples/shop --contract examples/contract.json --image IMAGE
python3 -m reponaut resume RUN_ID --image IMAGE
```

The four required outcomes are a passing baseline or only the predicted assertion failures at discovered test lines, the expected regression failure,
a passing repaired regression, and a passing combined suite with one additional test. Requires
standard-library unittest discovery from the project root. Empty or skipped suites are inconclusive.
Resume checks snapshot and base, creates a linked run and repeats validation. Ctrl-C requests cancellation.
There is no host fallback. Read SECURITY.md before running any unfamiliar code.

## Optional review

```sh
python3 -m reponaut repair examples/shop --provider ollama --model MODEL
python3 -m reponaut repair examples/shop --provider openai --model MODEL
```

Ollama uses loopback port 11434. OpenAI uses OPENAI_API_KEY and may incur charges.
Only comparison facts and case values are sent. These may be sensitive. The response is advisory,
schema-checked and cached. No model can authorize publication or override test results.

## GitHub

Requires a gh session, a verified run on a Git checkout with a readable loose or packed HEAD ref or detached SHA,
and a matching remote Python tree. Review project rules, relevant issues, and workflow triggers manually.
Use only a repository you control or have permission to write to. These commands use the same repository
for the feature and target branches. Replace the example arguments before use.

```sh
reponaut stage RUN_ID --github OWNER/REPO --branch reponaut/fix-boundary
reponaut publish --approve BRANCH_APPROVAL
reponaut contribute RUN_ID --github OWNER/REPO --branch reponaut/fix-boundary
reponaut publish --approve PR_APPROVAL
reponaut monitor OWNER/REPO 123 --details
```

Stage and contribute perform remote reads and display separate plans. Only publish performs remote
writes. Review each preview before using its one-time identifier. Approvals expire after ten minutes.
The branch operation writes a tree, commit and new ref. The PR operation creates a draft only.
Never retry a failed write without checking the remote first. There is no automatic merge.
Monitor is a point-in-time read. It reports failed or pending checks and review decisions, and blocks on listings that reach the 1,000-item pagination limit.

## Development

```sh
python3 -m unittest discover -s tests -v
python3 -m benchmarks.synthetic
# After uv sync --locked, use uv run python -m benchmarks.installed for indexing benchmarks.
python3 -m benchmarks.evaluate examples/manifest.json
python3 scripts/check_release.py
```

The benchmark measures paired correct and faulty predicates across 25 thresholds and four operators.
It measures exact generated source and correct abstention on synthetic input only.
See [architecture](docs/architecture.md), [roadmap](ROADMAP.md) and [security](SECURITY.md).


## Operator settings

Use --config before the command to load an explicitly selected TOML file. The target cannot
select the file. Core keys include home, image, model, timeout (1–120 seconds) and max_output
(1024–262144 bytes). See the operator guide for review and budget controls. REPONAUT_HOME, REPONAUT_MODEL and REPONAUT_IMAGE override the file.
Explicit CLI options take precedence. A configured image applies to run. Repair remains static
unless given --image. Use --verbose for JSON event records on stderr.

Additional optional advisor adapters are `groq`, `openrouter`, `deepseek`, `gemini`, and
`openai_compatible` (configured via `openai_base_url` in operator TOML — HTTPS or loopback HTTP
only). They read `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `DEEPSEEK_API_KEY`, `GEMINI_API_KEY`,
and `OPENAI_COMPATIBLE_API_KEY` respectively. Model support varies and hosted adapters have
only been exercised using simulated responses. Secret redaction is applied to outbound and
inbound advisor text. The usage command reports token counts returned with accepted responses.
Missing counts remain unknown. This is not a billing ledger and does not include rejected responses.

The paired evaluator scores labelled file/function targets. Keep expected source outside the
input checkout. Its manifest format is illustrated by examples/manifest.json. Both supplied
pairs are authored examples. Historical detection and misses are recorded in [evaluation](docs/evaluation.md).

The local release preflight exits unsuccessfully if any required local prerequisite is missing.
It does not attest remote CI, a live PR, or production readiness. Use uv sync --locked to install the checked-in development dependencies.


## Review and release checks

The parcel example uses an imported alias in unittest assertions. Discovery reads direct literal
test assertions and docstrings, without executing them. It ignores conflicting evidence.
The structural reviewer checks the allowed operator change and the generated regression test.
These checks do not establish correctness outside the supplied examples.

Use --panel alongside an explicit --provider and --model to request three separate model
assessments for cause, repair and test coverage. This can increase charges. Set cause_model, repair_model and tests_model in the operator TOML file to override the default model by role. An unsure result stops the workflow. Model output never authorizes writes.
Contribution previews compare selected remote guidance files against the inspected snapshot
and reject several explicit bans on automated submissions. Review all policies manually.

Store the head from the audit command independently. Running audit --anchor HEAD_HASH later
requires that event to remain in the chain, allowing subsequent appends.

Run python3 scripts/check_install.py for an offline installation, patch application and fixture
test in a temporary environment. Only the five authored samples are executed by this script.
For release preflight set REPONAUT_IMAGE to a locally available pinned Python image.
The live Docker tests remain separate from the offline fixtures.


## Extended workflows

- The cart example models up to eight local integer assignments and a return statement.
  Supported operators include addition, subtraction, multiplication, floor division and remainder.
  The search changes a single token and rejects multiple equally good corrections. Inspect
  the before and after variable traces in the local report. Traces stay out of model requests.
- Use the TOML setting daily_requests to limit attempts per UTC day and state directory
  (default 30, zero disables requests). Retries count, cache hits do not. This is a request
  limit. Actual fees depend on the provider.
- Set REPONAUT_IMAGE to the pinned Python image and run `reponaut check-sandbox` to exercise
  Linux cgroup v2, resource limits, restricted privileges, read-only storage and network isolation.
  Every worker also checks these controls before reading target files. This cannot certify a hostile workload.
- For an existing direct fork, stage against the fork after syncing it to the upstream base.
  Use `contribute RUN_ID --github OWNER/UPSTREAM --fork USER/FORK --branch reponaut/NAME`.
  Review the source and destination IDs before authorizing. A new fork requires its own preview and explicit authorization.
- Monitor accepts `--polls 5` for up to five checks spaced 30 seconds apart. It stops on
  a head change or any outcome other than WAITING. It never edits a branch.
- RN005 flags potential first-iteration wraparound in zero-based enumerate comparisons.
  See the [historical evaluation](docs/evaluation.md) for the missed defects and limitations.
