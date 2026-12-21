# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which tests a pull request runs (`just affected`), from the files it changes.

The `changes` job of ci.yml runs this on a pull request with the standard library only (the job has no uv). It prints
one JSON object: `full`, the `paths` to hand to pytest, the shard count `splits`, and a `reason`.

The packages form the layers that `[tool.importlinter]` enforces, lowest first: benchhand_contracts, then
benchhand_provider, then benchhand_core, then benchhand. A change to a layer runs that layer's tests and the tests of
every layer above it, because each imports the one below. Provider directories and the SDK stand alone. The tests
under `tests/` and `tools/eval/tests` run every time: they check the repository as a whole (the committed contracts,
catalogue, specs and docs). A change to a shared input runs everything; so does every event but a pull request.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

# Lowest layer first; a change to one runs its tests and those of every later one.
LAYERS = ("benchhand-contracts", "benchhand-provider", "benchhand-core", "benchhand")
# Stand-alone test directories: a change under the key runs the value.
STANDALONE = {
    "packages/benchhand-sdk/": "packages/benchhand-sdk/tests",
    "providers/freecad/": "providers/freecad/tests",
    "providers/kernel/": "providers/kernel/tests/unit",
    "tools/eval/": "tools/eval/tests",
}
# Every test run checks the repository as a whole, so these always run.
ALWAYS = ("tests", "tools/eval/tests")
# A change to one of these can break any test, so it runs the full suite.
SHARED = re.compile(
    r"^(\.github/|contracts/|justfile$|uv\.lock$|pyproject\.toml$|mise\.(toml|lock)$|\.pre-commit-config\.yaml$"
    r"|tools/pytest_env/|tools/ci/|tests/\.test_durations$|(.*/)?conftest\.py$)"
)
# Recorded seconds of tests per shard, so a small selection takes fewer shards than the full suite's six.
SECONDS_PER_SHARD = 900
# A path that reaches a runner's command line has no space or shell character; any other changed test file runs its
# package's whole test directory instead.
SAFE_PATH = re.compile(r"^[A-Za-z0-9_./-]+$")
MAX_SPLITS = 6


def is_test_file(path: str) -> bool:
    return (
        "/tests/" in path
        and Path(path).name.startswith("test_")
        and path.endswith(".py")
        and bool(SAFE_PATH.match(path))
    )


def layer_paths(name: str) -> list[str]:
    """The test directories of `name` and of every layer above it."""
    return [f"packages/{layer}/tests" for layer in LAYERS[LAYERS.index(name) :]]


def select(changed: list[str]) -> tuple[bool, list[str], str]:
    """(full, paths, reason) for the changed files, relative to the repository root."""
    paths: set[str] = set(ALWAYS)
    for path in changed:
        if SHARED.match(path):
            return True, [], f"{path} is a shared input"
        package = re.match(r"^packages/([^/]+)/", path)
        if package and package.group(1) in LAYERS:
            if is_test_file(path):
                # A changed test runs itself; a helper, fixture or conftest runs its package's tests.
                paths.add(path)
            else:
                paths.update(layer_paths(package.group(1)))
            continue
        for prefix, tests in STANDALONE.items():
            if path.startswith(prefix):
                paths.add(path if is_test_file(path) else tests)
    return False, sorted(paths), f"{len(changed)} changed files"


def splits_for(paths: list[str], durations: dict[str, float]) -> int:
    """The shard count for `paths`: the recorded seconds of their tests over one shard's share, at most six."""
    seconds = sum(
        v for k, v in durations.items() if any(k == p or k.startswith((p + "/", p + "::")) for p in paths)
    )
    return max(1, min(MAX_SPLITS, math.ceil(seconds / SECONDS_PER_SHARD)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--changed", help="a file with one NUL-separated changed path per entry; '-' is stdin"
    )
    parser.add_argument(
        "--format",
        choices=("json", "output"),
        default="json",
        help="output: key=value lines for $GITHUB_OUTPUT",
    )
    parser.add_argument("--durations", default="tests/.test_durations", type=Path)
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.buffer.read() if args.changed == "-" else Path(args.changed).read_bytes()
    except OSError as error:
        parser.error(f"cannot read the changed files: {error}")
    changed = [p for p in raw.decode("utf-8").split("\0") if p]
    full, paths, reason = select(changed)
    durations = json.loads(args.durations.read_text(encoding="utf-8")) if args.durations.exists() else {}
    splits = MAX_SPLITS if full or not durations else splits_for(paths, durations)
    if args.format == "json":
        print(json.dumps({"full": full, "paths": paths, "splits": splits, "reason": reason}))
    else:
        print(f"full={str(full).lower()}\npaths={' '.join(paths)}\nsplits={splits}\nreason={reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
