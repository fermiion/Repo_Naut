# Historical evaluation

The input set consists of three pre-fix modules from TheAlgorithms/Python. Each was
selected from a search for incorrect behaviour using commit descriptions. The scanner
received a single source file per case and no corrected source. No external code ran.

| Pre-fix module | Original result | After RN005 | Repair |
|---|---|---|---|
| [binary_count_trailing_zeros.py](https://github.com/TheAlgorithms/Python/commit/683856c3b7a381403b0ad33df89516b3b0dcd67a) | Missed | Missed | None |
| [wiggle_sort.py](https://github.com/TheAlgorithms/Python/commit/b0e607a1b27c480cbb694be63282ab765811a490) | Missed | Suspected wraparound on line 26 | None |
| [missing_number.py](https://github.com/TheAlgorithms/Python/commit/3ecad36f92d26676cc73276553cd99763b025b33) | Missed | Missed | None |

The first pass found no candidates. RN005 was developed after inspecting the sorting
case, so that result is a regression check and cannot establish performance on unseen
code. Negative indexing can be intentional. The other two defects remain unsupported.
No general performance claim follows from these three cases.

To reproduce from a local clone of TheAlgorithms/Python with the relevant history,
set ALGORITHMS to its absolute path and run from RepoNaut's root:

```sh
export ALGORITHMS
export CASES="$(mktemp -d)"
python3 - <<'PY'
import json, os, subprocess
from pathlib import Path
for fix, path, blob in json.loads(Path("benchmarks/historical.json").read_text()):
    raw = subprocess.check_output(["git", "-C", os.environ["ALGORITHMS"], "show", fix + "^:" + path])
    (Path(os.environ["CASES"]) / Path(path).name).write_bytes(raw)
PY
python3 -m benchmarks.historical "$CASES"
```

The evaluator checks the Git blob identity of each file. No upstream source is distributed here.

## Pre-fix and post-fix comparison

The existing RN003 rule flagged a nonempty tuple used as an assertion at line 43 of
[ANGLE's Android test helper](https://github.com/google/angle/commit/3cabe8c25ad30b0761ee74bc4d9f455cb5ba84c7).
The flag disappeared after the upstream correction. This case was selected by searching
commit descriptions for tuple assertions. It checks detection of a known defect type.
RepoNaut did not execute the external file, produce the upstream fix or submit a PR.

From a local clone of google/angle containing both revisions, export ANGLE as the clone
path. Run these commands from the RepoNaut checkout.

```sh
export CASES="$(mktemp -d)"
git -C "$ANGLE" show 44a8184ba48c064c7a767742f737670657984d50:src/tests/py_utils/android_helper.py > "$CASES/old_android_helper.py"
git -C "$ANGLE" show 3cabe8c25ad30b0761ee74bc4d9f455cb5ba84c7:src/tests/py_utils/android_helper.py > "$CASES/new_android_helper.py"
python3 -m benchmarks.upstream "$CASES"
```

## Local acceptance record

| Check | Observed outcome |
|---|---|
| CPython 3.12.16 and 3.13.15 | Offline installation and five fixture regressions passed on both interpreters |
| Synthetic threshold pairs | 100 exact proposals and 100 correct abstentions |
| Labelled manifest | Two exact proposals, two correct controls |
| Installed source indexing | 229 Python files from packaging, pytest and hypothesis. All 229 cache hits on the second scan |
| Historical sources | One matched assertion defect before a fix, one potential wraparound, two misses. No verified upstream repair |
| GitHub and AI | The CLI read live checks and comments from draft PR #1. Provider and publication tests used simulated responses. |
| Worker policy and end-to-end Docker matrix | [Run 52374332665](https://github.com/fermiion/Repo_Naut/actions/runs/52374332665) passed both Linux worker jobs at f0d9985, including all five examples and the policy probe |
| macOS ARM64 Docker Desktop 29.10.2 (`linux/aarch64`, cgroup v2) | All 20/20 `scripts/check_release.py` gates passed using `python@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f`, including `policy`, `docker_security` (network/RO/noexec/UID/traversal/off-by-one `PATCH_VERIFIED`), and all five bundled examples (`shop`, `parcel`, `fees`, `cart`, `tariff`). Non-root `docker/Dockerfile` image built offline and passed `--version` and `doctor` under `--read-only --network=none --cap-drop=ALL`. |
| Upstream `TheAlgorithms/Python` (`maths/trailing_zeroes.py` at `0751a5ac`) | Verified live inside Docker Desktop (`python@sha256:8ecf205d...`): `state: PATCH_VERIFIED`, `exact_source_match: true`, `checks: {baseline: 0, reproduction: 1, regression: 0, suite: 0}`, 3 failing precision witnesses (`10^23-10`, `10^23+10`, `10^24`). |
| Real-world repository scan (`pallets/click` at `fb0a8e1a`) | Indexed 145 Python files and 2,118 symbols with 0 parse errors and 0 skipped. Caught and fixed two false positives (`RN010` nested-loop `break` in `finally`, `RN008` generator `yield` after `raise`); remaining 11 static findings are 7 `RN006`, 2 `RN012`, and 2 `RNS002` (`pickle.loads` in `test_Sentinel.py`). |

The clean install script applies only the generated test to each disposable fixture, requires
an assertion failure and then applies the proposed source change and runs the suite.
This validates regression behavior on authored data independently of the Docker adapter.
