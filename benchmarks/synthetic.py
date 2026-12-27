"""Small paired threshold benchmark. No code from analyzed repositories is run."""
import json
import time
import tracemalloc

from reponaut.repair import propose


def benchmark():
    start = time.perf_counter()
    tracemalloc.start()
    counts = {"PATCH_GENERATED": 0, "NO_MISMATCH": 0, "INCONCLUSIVE": 0}
    correct = 0
    for threshold in range(-12, 13):
        for op, expected, flipped in [
            (">", [False, False, True], ">="), (">=", [False, True, True], ">"),
            ("<", [True, False, False], "<="), ("<=", [True, True, False], "<"),
        ]:
            spec = dict(file="predicate.py", function="f", cases=list(zip(range(threshold-1, threshold+2), expected)))
            target = f"def f(x): return x {op} {threshold}\n".encode()
            for tested in [op, flipped]:
                source = f"def f(x): return x {tested} {threshold}\n".encode()
                result, changes = propose({"predicate.py": source}, spec)
                counts[result["state"]] += 1
                if tested == op:
                    correct += result["state"] == "NO_MISMATCH"
                else:
                    correct += bool(changes and changes["predicate.py"] == target)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return dict(cases=sum(counts.values()), expected_outcomes=correct, counts=counts,
                seconds=time.perf_counter()-start, peak_python_bytes=peak)


if __name__ == "__main__":
    output = benchmark()
    print(json.dumps(output, indent=2))
    raise SystemExit(int(output["cases"] != output["expected_outcomes"]))
