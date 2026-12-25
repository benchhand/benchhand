# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Where the checkout is, found by a marker file and not by how deep a test file sits.

mutmut runs the suite from a copy, packages/benchhand-core/mutants/tests, one level deeper than the tests'
own folder, so a test that counts `parents[N]` up to the checkout root reads the wrong folder there. Every test that
reads a workspace fixture, the reference or another package takes its path from here, and the ast-grep rule
rules/test-parents-from-file.yml (`task lint-ast`) flags a test module that counts `parents[N]` (N of 2 or more) up
from its own file.

The same file sits beside the tests of each package and provider that reads the checkout (packages/benchhand,
providers/freecad, providers/kernel and the rest): their suites run from their own folders and share no tests folder
with the core. A pytest run over several of them imports whichever copy is first on `sys.path` under the one name.
The copies may differ in what they add, and each must reach the checkout: CHECKOUT and PACKAGES come from the marker
file, whichever copy is loaded."""

from __future__ import annotations

from pathlib import Path

# Only the checkout root holds it: the packages and providers carry a pyproject.toml and a uv.lock, not a Taskfile.
MARKER = "Taskfile.yml"


def find_checkout(start: Path) -> Path:
    """The nearest folder at or above `start` that holds the marker file."""
    for folder in (start.resolve(), *start.resolve().parents):
        if (folder / MARKER).is_file():
            return folder
    raise FileNotFoundError(f"no folder above {start} holds {MARKER}")


CHECKOUT = find_checkout(Path(__file__))
PACKAGES = CHECKOUT / "packages"
# The folder of this file: the tests' own, which a test reaches its fixtures by.
TESTS = Path(__file__).resolve().parent
