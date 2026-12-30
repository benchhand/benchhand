# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fail unless the test shards together run exactly the tests a full run collects, each in one shard
(`task test-shards-complete -- SPLITS`).

`shard_coverage.py SPLITS PYTEST_OPTION...` runs one full collection and one `--splits SPLITS --group N` collection
per shard, as the `test-shard` tasks select their tests, side by side, and compares the node ids they list. The
options go to every collection.
"""

from __future__ import annotations

import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# The pytest of this interpreter's environment, which `uv run pytest` runs.
PYTEST = Path(sys.executable).parent / "pytest"


def collect(options: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(PYTEST), "--collect-only", *options], capture_output=True, text=True, check=False
    )


def node_ids(run: subprocess.CompletedProcess[str]) -> list[str]:
    """The lines of a `-q` collection (pyproject.toml's `addopts`) that name a test."""
    return [line for line in run.stdout.splitlines() if "::" in line]


def coverage_errors(full: list[str], shards: list[list[str]]) -> list[str]:
    """One line for each test of the full run that the shards don't run exactly once."""
    expected = Counter(full)
    runs = Counter(nodeid for shard in shards for nodeid in shard)
    return [f"in no shard: {nodeid}" for nodeid in sorted(expected - runs)] + [
        f"in more than one shard, or not in the full run: {nodeid}" for nodeid in sorted(runs - expected)
    ]


def main() -> int:
    if len(sys.argv) < 2 or not sys.argv[1].isdigit() or int(sys.argv[1]) < 1:
        print("usage: shard_coverage.py SPLITS PYTEST_OPTION...", file=sys.stderr)
        return 2
    splits, options = int(sys.argv[1]), sys.argv[2:]

    selections = [[]] + [["--splits", str(splits), "--group", str(group)] for group in range(1, splits + 1)]
    with ThreadPoolExecutor(len(selections)) as pool:
        runs = list(pool.map(lambda selection: collect([*options, *selection]), selections))
    for selection, run in zip(selections, runs, strict=True):
        if run.returncode:
            print((run.stdout + run.stderr)[-20000:], file=sys.stderr)
            name = " ".join(selection) or "the full run"
            print(f"shards: the collection of {name} failed (pytest exit {run.returncode})", file=sys.stderr)
            return 1

    full, *shards = [node_ids(run) for run in runs]
    if not full:
        print("shards: the full collection lists no test id", file=sys.stderr)
        return 1
    errors = coverage_errors(full, shards)
    if errors:
        print(
            f"shards: {splits} shards don't run each of the {len(full)} tests of the full run once",
            file=sys.stderr,
        )
        print("\n".join(errors[:20]), file=sys.stderr)
        return 1

    for group, shard in enumerate(shards, start=1):
        print(f"shard {group}/{splits}: {len(shard)} tests")
    print(f"shards: {splits} shards run the {len(full)} tests of the full run, each once")
    return 0


if __name__ == "__main__":
    sys.exit(main())
