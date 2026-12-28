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
