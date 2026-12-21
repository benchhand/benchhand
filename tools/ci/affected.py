# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which tests a pull request runs (`just affected`), from the files it changes.

The `changes` job of ci.yml runs this on a pull request with the standard library only (the job has no uv). It prints
one JSON object: `full`, the `paths` to hand to pytest, the shard count `splits`, and a `reason`.

The selection names test directories, never changed files: a renamed or deleted test would not exist, and a test file
can import a helper from another. A change to a package runs the test directories of that package and of every
consumer in `DEPENDENTS`, which follows the import-linter layers (benchhand_contracts, then benchhand_provider, then
benchhand_core, then benchhand) and the other imports between the test suites. The tests under `tests/` and
`tools/eval/tests` run every time: they check the repository as a whole (the committed contracts, catalogue, specs
and docs). A path this table does not know runs everything, so a new directory is safe until someone lists it. Only
the paths in `INDEPENDENT` select nothing beyond those always-run tests. Every event but a pull request runs everything
too (ci.yml).
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path

# A change under the key runs these test directories (and, through `ALWAYS`, the two directories below). A change to
# the contracts package runs everything: every other package imports it.
DEPENDENTS: dict[str, tuple[str, ...]] = {
    "packages/benchhand-provider/": (
        "packages/benchhand-provider/tests",
        "packages/benchhand-core/tests",
        "packages/benchhand/tests",
        "providers/freecad/tests",
    ),
    # providers/freecad/tests/test_runtime_report.py compares its constants with core's.
    "packages/benchhand-core/": (
        "packages/benchhand-core/tests",
        "packages/benchhand/tests",
        "providers/freecad/tests",
    ),
    "packages/benchhand/": ("packages/benchhand/tests",),
    # packages/benchhand-core/tests/api/test_model_tools.py exercises the SDK's `describe`.
    "packages/benchhand-sdk/": (
        "packages/benchhand-sdk/tests",
        "packages/benchhand-core/tests",
        "packages/benchhand/tests",
    ),
    "providers/freecad/": ("providers/freecad/tests",),
    "providers/kernel/": ("providers/kernel/tests/unit",),
    "providers/sheet-flatmat/": (),
    "tools/eval/": ("tools/eval/tests",),
}
# Every test run checks the repository as a whole, so these always run.
ALWAYS = ("tests", "tools/eval/tests")
# A change here selects no test directory beyond `ALWAYS`: nothing in a package's tests reads it.
INDEPENDENT = re.compile(
    r"^(docs/|reference/|research/|site/|ui/|specs/|LICENSES/|.*\.md$|tests/(?!fixtures/).+\.py$)"
)
# Recorded seconds of tests per shard, so a small selection takes fewer shards than the full suite's six.
SECONDS_PER_SHARD = 900
MAX_SPLITS = 6
# A conftest.py can change any test in its tree, and tests/fixtures feed tests in the packages, so both run everything.
FULL_REASON = "{path} has no entry in tools/ci/affected.py, or is a shared input"


def select(changed: list[str]) -> tuple[bool, list[str], str]:
    """(full, paths, reason) for the changed files, relative to the repository root."""
    paths: set[str] = set(ALWAYS)
    for path in changed:
        if path.endswith("conftest.py") or path.startswith("tests/fixtures/"):
            return True, [], FULL_REASON.format(path=path)
        for prefix, tests in DEPENDENTS.items():
            if path.startswith(prefix):
                paths.update(tests)
                break
        else:
            if not INDEPENDENT.match(path):
                return True, [], FULL_REASON.format(path=path)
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
    changed = [p for p in raw.decode("utf-8", "surrogateescape").split("\0") if p]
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
