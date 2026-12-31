# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a wheel-only install of benchhand resolves on (bhn-vlro3).

The install page's "Supported platforms" table states the operating systems, architectures, glibc floors and CPython
versions that ``uv tool install benchhand`` can install from wheels alone. It is not the build matrix of
``benchhand-celcheck`` (``release_gate.pypi.WHEEL_PLATFORMS``), which is a separate distribution that benchhand doesn't
require. The source of truth is a wheel-only resolve of benchhand's runtime closure at the versions ``uv.lock`` locks:
``uv pip compile --only-binary :all: --python-platform <target> --python-version <version>``, per target and version.
The workspace packages (``benchhand-core`` and the rest, stamped to the release's version) are pure Python and left
out, as ``uv export --no-emit-workspace`` leaves them out; their third-party requirements are in the closure.

``tests/fixtures/install_platforms/resolved.json`` holds the answer of the last run. The default test reads it and
compares it with the page and with ``uv.lock``; ``pytest -m pypi_resolve`` re-resolves against PyPI and compares it
with the fixture. After a lock change, or when a package publishes a wheel, regenerate it::

    uv run python tools/release/install_platforms.py --write       # rewrites the fixture
    uv run python tools/release/install_platforms.py --table       # prints the table the page must hold
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/fixtures/install_platforms/resolved.json"
PYTHONS = ("3.12", "3.13", "3.14", "3.15")
"""The CPython versions to resolve for: ``requires-python`` starts at 3.12, and 3.15 is the newest uv knows."""
TIMEOUT_S = 300
"""A resolve talks to PyPI for 48 packages, a few seconds warm; a hung one is killed after this long."""
EXPORT = ("export", "--package", "benchhand", "--no-dev", "--no-emit-workspace", "--no-hashes", "--frozen",
          "--no-header", "--no-annotate")  # fmt: skip
BLOCKER = re.compile(r"Because (\S+?)==\S+ has no ")


@dataclass(frozen=True)
class Family:
    """One row of the page: an operating system and architecture, and the uv targets that stand for its floors, oldest
    first. ``floor`` names each target's floor in the page's words."""

    name: str
    targets: tuple[tuple[str, str], ...]  # (uv --python-platform, floor in the page's words)


FAMILIES = (
    Family(
        "Linux on x86-64, with glibc",
        (("x86_64-manylinux_2_17", "glibc 2.17"), ("x86_64-manylinux_2_28", "glibc 2.28")),
    ),
    Family(
        "Linux on arm64, with glibc",
        (("aarch64-manylinux_2_17", "glibc 2.17"), ("aarch64-manylinux_2_28", "glibc 2.28")),
    ),
    Family("macOS on Apple silicon", (("aarch64-apple-darwin", "macOS 13"),)),
    Family("Windows on x64", (("x86_64-pc-windows-msvc", "not checked"),)),
)
EXTRA_TARGETS = (
    # Resolved so the page can say what it doesn't support, and why.
    "x86_64-unknown-linux-musl",
    "aarch64-unknown-linux-musl",
    "x86_64-apple-darwin",
    "aarch64-pc-windows-msvc",
)
"""Targets that aren't rows of the page: Alpine on both architectures, Intel macOS and Windows on arm64."""
TARGETS = tuple(target for family in FAMILIES for target, _ in family.targets) + EXTRA_TARGETS


def uv(*args: str) -> str:
    """Run uv in the workspace and return its standard output; a failure raises with uv's message."""
    done = subprocess.run(  # noqa: S603 - a fixed argv, no shell
        ["uv", *args],  # noqa: S607 - uv is the repo's own tool, found on PATH like the Taskfile does
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=TIMEOUT_S,
    )
    if done.returncode:
        raise RuntimeError(done.stderr.strip() or f"uv {args[0]} failed with exit code {done.returncode}")
    return done.stdout


def locked_requirements() -> str:
    """benchhand's locked runtime closure, third-party only, as ``name==version ; marker`` lines. Offline."""
    return uv(*EXPORT)


def blocked_by(error: str) -> str:
    """The package whose missing wheel stops a resolve, from uv's message; ``unresolved`` if it names none."""
    found = BLOCKER.search(error)
    return found[1] if found else "unresolved"


def resolve(requirements: str, target: str, python: str) -> str | None:
    """``None`` if every requirement has a wheel for ``target`` and CPython ``python``, else the package without one."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "requirements.txt")
        path.write_text(requirements, encoding="utf-8")
        try:
            uv("pip", "compile", str(path), "--only-binary", ":all:", "--python-platform", target,
               "--python-version", python, "--no-header", "--no-annotate", "--quiet", "--output-file", str(path.with_name("out.txt")))  # fmt: skip
        except RuntimeError as error:
            return blocked_by(str(error))
    return None


def resolve_all() -> dict[str, object]:
    """The fixture's content: for each target and CPython version, ``None`` or the package without a wheel."""
    requirements = locked_requirements()
    return {
        "uv": uv("--version").split()[1],
        "requirements_sha256": requirements_sha256(requirements),
        "resolves": {target: {python: resolve(requirements, target, python) for python in PYTHONS} for target in TARGETS},
    }  # fmt: skip


def requirements_sha256(requirements: str) -> str:
    return hashlib.sha256(requirements.encode()).hexdigest()


def load() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def installable(resolved: dict, family: Family) -> tuple[str, list[str]] | None:
    """The floor of ``family``'s oldest target that resolves for some CPython, with the versions that do there."""
    for target, floor in family.targets:
        row = resolved["resolves"][target]
        if versions := [python for python in PYTHONS if row[python] is None]:
            return floor, versions
    return None


def span(versions: list[str]) -> str:
    """``3.12 to 3.14``, or ``3.12`` alone."""
    return versions[0] if len(versions) == 1 else f"{versions[0]} to {versions[-1]}"


def table(resolved: dict) -> list[str]:
    """The rows the page's table must hold, header and separator included."""
    rows = ["| Platform | Minimum | CPython |", "|---|---|---|"]
    for family in FAMILIES:
        if found := installable(resolved, family):
            floor, versions = found
            rows.append(f"| {family.name} | {floor} | {span(versions)} |")
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument(
        "--write", action="store_true", help="re-resolve against PyPI and rewrite the fixture"
    )
    parser.add_argument("--table", action="store_true", help="print the page's table from the fixture")
    args = parser.parse_args()
    if args.write:
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(json.dumps(resolve_all(), indent=2) + "\n", encoding="utf-8")
        print(f"wrote {FIXTURE.relative_to(ROOT)}")
    if args.table or not args.write:
        print("\n".join(table(load())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
