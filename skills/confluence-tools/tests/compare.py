"""Compare agent E2E runs across SKILL.md variants and models.

    python3 tests/compare.py tests/results/<dir> [tests/results/<dir> ...]

Groups every run in the given summary.json files by (model, variant) and
prints pass rate plus mean cost, turns, tool calls, tool errors and output
tokens: per group overall, then per case.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

METRICS = ("cost_usd", "turns", "tool_calls", "tool_errors", "output_tokens")


def load(dirs: list[str]) -> list[dict]:
    runs = []
    for d in dirs:
        runs += json.loads((Path(d) / "summary.json").read_text(encoding="utf-8"))
    return runs


def row(label: str, runs: list[dict]) -> str:
    passed = sum(r["passed"] for r in runs)
    means = [sum(r[m] for r in runs) / len(runs) for m in METRICS]
    return (
        f"{label:<52}{passed:>3}/{len(runs):<3}{means[0]:>8.3f}{means[1]:>7.1f}"
        f"{means[2]:>7.1f}{means[3]:>6.2f}{means[4]:>8.0f}"
    )


def main(dirs: list[str]) -> None:
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in load(dirs):
        groups[(r["model"], r["variant"])].append(r)
    header = f"{'':<52}{'pass':>7}{'cost$':>8}{'turns':>7}{'tools':>7}{'err':>6}{'out_tok':>8}"
    print(header)
    for (model, variant), runs in sorted(groups.items()):
        print(row(f"{model} {variant}", runs))
    for (model, variant), runs in sorted(groups.items()):
        print(f"\n{model} {variant}")
        by_case: dict[str, list[dict]] = defaultdict(list)
        for r in runs:
            by_case[r["case"]].append(r)
        for case, case_runs in by_case.items():
            print(row(f"  {case}", case_runs))


if __name__ == "__main__":
    main(sys.argv[1:])
