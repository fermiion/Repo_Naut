"""Check local workflow transitions independently of any AI response."""

from typing import Final

NEXT: Final[dict[str, set[str]]] = {
    "STARTED": {"INDEXED", "NO_SUPPORTED_FINDINGS", "SUSPECTED"},
    "INDEXED": {"NO_MISMATCH", "INCONCLUSIVE", "PATCH_GENERATED"},
    "PATCH_GENERATED": {"BASELINE"},
    "BASELINE": {"REPRODUCTION"},
    "REPRODUCTION": {"REGRESSION"},
    "REGRESSION": {"SUITE"},
    "SUITE": {"PATCH_VERIFIED"},
}


def validate(previous: str | None, stage: str) -> None:
    if previous is None and stage in {"STARTED", "BLOCKED", "CANCELLED"}:
        return
    if previous in NEXT and (
        stage in NEXT[previous] or stage in {"BLOCKED", "CANCELLED", "INCONCLUSIVE"}
    ):
        return
    raise ValueError(f"Invalid transition from {previous} to {stage}")
