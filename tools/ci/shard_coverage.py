# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fail unless the test shards together run exactly the tests a full run collects, each in one shard
(`task test-shards-complete -- SPLITS`).

One collection in one process. A plugin registered where pytest-split registers its own, after the run's `-m` and
conftest filters, runs the shards' algorithm, which returns every group at once, and deselects nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import pytest
from pytest_split.algorithms import Algorithms
from pytest_split.plugin import Base

# The values the `test-shard` tasks of Taskfile.yml pass to pytest; the task passes their seed.
ALGORITHM = "least_duration"
DURATIONS_PATH = "tests/.test_durations"


class SplitRecorder(Base):
    """The items pytest-split's own plugin would get, and every group of their split."""

    def __init__(self, config: pytest.Config, splits: int) -> None:
        super().__init__(config)
        self.splits = splits
        self.collected: list[str] = []
        self.groups: list[list[str]] = []

    # `trylast`, as pytest-split's hook: it splits what `-m` leaves.
    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        self.collected = [item.nodeid for item in items]
        groups = Algorithms[ALGORITHM].value(self.splits, items, self.cached_durations)
        self.groups = [[item.nodeid for item in group.selected] for group in groups]


class ShardRecorder:
    """Registers the `SplitRecorder` of one collection."""

    def __init__(self, splits: int) -> None:
        self.splits = splits
        self.split: SplitRecorder | None = None

    def pytest_configure(self, config: pytest.Config) -> None:
        self.split = SplitRecorder(config, self.splits)
        config.pluginmanager.register(self.split, "shard-coverage-split")


def coverage_errors(collected: list[str], shards: list[list[str]]) -> list[str]:
    """One line for each collected test that the shards don't run exactly once."""
    full = Counter(collected)
    runs = Counter(nodeid for shard in shards for nodeid in shard)
    return [f"in no shard: {nodeid}" for nodeid in sorted(full - runs)] + [
        f"in more than one shard: {nodeid}" for nodeid in sorted(runs - full)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="Check that the test shards run every test once.")
    parser.add_argument("splits", type=int)
    parser.add_argument(
        "--randomly-seed", type=int, required=True, help="the seed the `test-shard` tasks pass"
    )
    arguments = parser.parse_args()
    splits = arguments.splits

    recorder = ShardRecorder(splits)
    output = StringIO()
    with redirect_stdout(output):
        status = pytest.main(
            [
                "--collect-only",
                f"--randomly-seed={arguments.randomly_seed}",
                f"--durations-path={DURATIONS_PATH}",
            ],
            plugins=[recorder],
        )
    split = recorder.split
    if status != pytest.ExitCode.OK or split is None or not split.collected:
        print(output.getvalue()[-20000:], file=sys.stderr)
        print(f"shards: the collection failed or found no test (pytest exit {int(status)})", file=sys.stderr)
        return 1

    errors = coverage_errors(split.collected, split.groups)
    if len(split.groups) != splits or errors:
        print(
            f"shards: {len(split.groups)} shards don't run each of the {len(split.collected)} tests of the full run once",
            file=sys.stderr,
        )
        print("\n".join(errors[:20]), file=sys.stderr)
        return 1

    durations: dict[str, float] = json.loads(Path(DURATIONS_PATH).read_text(encoding="utf-8"))
    for number, shard in enumerate(split.groups, start=1):
        seconds = sum(durations.get(nodeid, 0) for nodeid in shard)
        print(f"shard {number}/{splits}: {len(shard)} tests, {seconds:.1f} recorded s")
    print(f"shards: {splits} shards run the {len(split.collected)} tests of the full run, each once")
    return 0


if __name__ == "__main__":
    sys.exit(main())
