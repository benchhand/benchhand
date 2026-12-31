# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The prototype inventory: what it counts in a prototype, and the committed inventory against the map and the pinned
prototype."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from prototype_inventory.build import (
    SCHEMA_VERSION,
    build_inventory,
)
from prototype_inventory.cli import REFERENCE_ENV, REPO_ROOT, run
from reference_map.entries import load_map

BUILD_PY = '''\
"""Build a part.

More about building.
"""

import sys


def build(part: str, *, count: int=1) -> dict[str, int]:
    """Build ``part`` ``count`` times.

    Longer text.
    """
    return {part: count}


async def fetch(url: str) -> bytes:
    return b""


def _private_helper() -> None:
    """Skipped: private."""


def undocumented(a, b=2, *rest, **options):
    def nested() -> None:
        """Skipped: nested."""


class Part(Base, metaclass=Meta):
    """A part."""

    def volume(self) -> float:
        """Its volume."""
        return 0.0

    def _hidden(self) -> None:
        """Skipped."""

    @property
    def mass(self) -> float:
        return 1.0


class _Internal:
    def visible_but_inside_private_class(self) -> None:
        pass


try:
    import fast
except ImportError:

    def fallback() -> None:
        """Defined in an import fallback."""


if __name__ == "__main__":
    sys.exit(build("x"))
'''

TOOL_PY = '''\
"""Run the tool."""

import argparse
from pathlib import Path

TABLE = (("--alpha", "a"), ("--beta", "b"))


def add_common(command: argparse.ArgumentParser) -> None:
    command.add_argument("--session", help="session name")


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = root.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check a record")
    check.add_argument("hw", type=Path)
    check.add_argument("--stage", choices=("a", "b"), help="the stage")
    add_common(check)
    for name in ("init", "build"):
        command = sub.add_parser(name)
        command.add_argument("--unit", required=True, help="unit id")
        if name == "init":
            command.add_argument("--reset", action="store_true")
        for flag in ("--x", "--y"):
            command.add_argument(flag, type=int)
    sub.add_parser("hidden", help=argparse.SUPPRESS)
    sub.add_parser("chained", help="chained").add_argument("path")
    run = sub.add_parser("run")
    group = run.add_mutually_exclusive_group()
    group.add_argument("--case")
    for option, field in TABLE:
        run.add_argument(option, dest=field)
    run.add_argument(compute(), help="computed")
    return root


if __name__ == "__main__":
    parser().parse_args()
'''

CLICK_PY = '''\
"""Click commands."""

import click

HW = click.argument("hw")
OUT = click.option("--out", "out_path", help="write here")


@click.group(help="Work on versions")
def cli() -> None:
    pass


@cli.command(help="build a version")
@HW
@click.option("--label", required=True, help="the label")
@click.option("--kernel", type=click.Choice(("auto", "cq")), default="auto")
@click.option("--attach", multiple=True)
def run_build(**params: object) -> int:
    return 0


@cli.command(name="diff")
@OUT
def compare() -> int:
    """Compare two versions."""
    return 0


@cli.group()
def store() -> None:
    pass


@store.command()
def gc() -> int:
    return 0
'''

MAP = """\
reference_commit: abc1234
entries:
  - path: skills/cad-x/scripts/build.py
    home: packages/benchhand-core/src/benchhand_core/jobs/build.py
    phase: 4
    status: ported
  - path: skills/cad-x/scripts/tool.py
    home: providers/kernel-cadquery/
    phase: 2
    status: planned
  - path: skills/cad-x/scripts/click_tool.py
    status: dropped
    reason: replaced
  - path: skills/cad-x/scripts/pkg/
    home: flow/
    phase: null
    status: planned
    note: waits on a question
  - path: harness/install.py
    home: harness/
    phase: 6
    status: planned
"""


def _tree(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def _prototype(tmp_path: Path) -> Path:
    return _tree(
        tmp_path / "proto",
        {
            "skills/cad-x/scripts/build.py": BUILD_PY,
            "skills/cad-x/scripts/tool.py": TOOL_PY,
            "skills/cad-x/scripts/click_tool.py": CLICK_PY,
            "skills/cad-x/scripts/pkg/__init__.py": '"""A package."""\n',
            "skills/cad-x/scripts/test_build.py": "def test_x():\n    pass\n",
            "skills/cad-x/SKILL.md": "skill",
            "harness/install.py": "def install() -> None:\n    pass\n",
        },
    )


def _repo(tmp_path: Path) -> Path:
    return _tree(
        tmp_path / "repo",
        {
            "release.toml": 'reference_commit = "abc1234"\n',
            "docs/architecture/reference-map.yaml": MAP,
        },
    )


def _inventory(tmp_path: Path):
    reference = load_map(_repo(tmp_path) / "docs/architecture/reference-map.yaml")
    return build_inventory(_prototype(tmp_path), reference), reference


def test_summary_counts_files_commands_classes_functions_and_methods_per_area(tmp_path: Path) -> None:
    data, _ = _inventory(tmp_path)
    assert data["summary"]["by_area"]["cad-x"] == {
        "files": 4,
        "commands": 9,
        "classes": 1,
        "functions": 11,
        "methods": 2,
    }
    assert data["summary"]["by_area"]["agents-and-harness"]["functions"] == 1
    assert list(data["summary"]["by_area"]) == ["cad-x", "agents-and-harness"]
    assert data["summary"]["files"] == 5
    assert data["schema_version"] == SCHEMA_VERSION


def test_the_committed_inventory_agrees_with_the_map_and_renders_to_the_markdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a prototype copy this checks the committed JSON against the map and the Markdown against the JSON."""
    monkeypatch.delenv("CI", raising=False)
    assert "not re-read" in run(REPO_ROOT, None, write=False)


def test_the_committed_inventory_matches_the_pinned_prototype() -> None:
    """Mandatory in CI, which fetches the pinned copy; skipped locally without one."""
    if REFERENCE_ENV not in os.environ:
        if os.environ.get("CI") == "true":
            pytest.fail(f"CI=true needs a prototype copy in ${REFERENCE_ENV}")
        pytest.skip(f"needs a prototype copy in ${REFERENCE_ENV}")
    assert "read from" in run(REPO_ROOT, Path(os.environ[REFERENCE_ENV]), write=False)
