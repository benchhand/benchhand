# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The install page's supported-platforms table holds what a wheel-only install resolves on (bhn-vlro3).

The table is held to a wheel-only resolve of benchhand's locked runtime closure (tools/release/install_platforms.py),
not to the platforms `benchhand-celcheck` builds wheels for: a missing compiler wheel isn't evidence that benchhand
can't install, and a compiler wheel isn't evidence that it can.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import install_platforms as resolver
import pytest
from benchhand_core.providers.environments.python_range import (
    NEWEST_MINOR,
    OLDEST_MINOR,
    SUPPORTED_PYTHON,
    SUPPORTED_PYTHON_NAMES,
)

ROOT = Path(__file__).resolve().parents[1]
INSTALL_PAGE = ROOT / "site/src/content/docs/getting-started/install.md"


def _page_section() -> str:
    return (
        INSTALL_PAGE.read_text(encoding="utf-8")
        .split("\n## Supported platforms\n", 1)[1]
        .split("\n## ", 1)[0]
    )


def _documented_table() -> list[str]:
    """The lines of the section's table, header and separator included."""
    return [line for line in _page_section().splitlines() if line.startswith("|")]


def test_the_documented_table_is_what_the_resolve_found() -> None:
    assert _documented_table() == resolver.table(resolver.load())


def test_the_runtime_supported_pythons_are_the_ones_the_table_documents() -> None:
    """Provider environments are built within ``SUPPORTED_PYTHON`` and its recovery text says ``3.12 to 3.14``: both
    are the span every row of the install page's table holds, and the newest supported CPython is the newest one the
    resolve found installable (bhn-yy42e)."""
    rows = [line.split("|")[3].strip() for line in _documented_table()[2:]]
    assert rows
    assert set(rows) == {SUPPORTED_PYTHON_NAMES}
    installable = [
        python
        for python in resolver.PYTHONS
        if any(row[python] is None for row in resolver.load()["resolves"].values())
    ]
    assert installable == [f"3.{minor}" for minor in range(OLDEST_MINOR, NEWEST_MINOR + 1)]
    assert SUPPORTED_PYTHON == f">=3.{OLDEST_MINOR},<3.{NEWEST_MINOR + 1}"


def test_glibc_2_17_is_not_documented_as_installable() -> None:
    """The wheel of `cel-expr-python==0.1.4` that benchhand-core pins needs glibc 2.26 or 2.27: nothing resolves
    on glibc 2.17, for any CPython, on either architecture."""
    resolved = resolver.load()
    for arch in ("x86_64", "aarch64"):
        row = resolved["resolves"][f"{arch}-manylinux_2_17"]
        assert row["3.12"] == "cel-expr-python"
        assert all(blocker is not None for blocker in row.values())
    assert not any("glibc 2.17" in line for line in _documented_table())


def test_windows_x64_resolves_and_the_page_says_what_it_lacks() -> None:
    """Windows x64 installs, so it is a row; its compile tool has no wheel, so the page names the finding."""
    assert all(
        blocker is None
        for python, blocker in resolver.load()["resolves"]["x86_64-pc-windows-msvc"].items()
        if python != "3.15"
    )
    section = _page_section()
    assert "| Windows on x64 |" in section
    assert "infra.celcheck.missing" in section


def test_python_3_15_and_the_targets_that_do_not_resolve_are_not_documented() -> None:
    assert not any("3.15" in line for line in _documented_table())
    assert not any(
        blocker is None
        for target in (
            "x86_64-unknown-linux-musl",
            "aarch64-unknown-linux-musl",
            "x86_64-apple-darwin",
            "aarch64-pc-windows-msvc",
        )
        for blocker in resolver.load()["resolves"][target].values()
    )


def test_the_fixture_is_of_the_locked_requirements() -> None:
    """A lock change makes the fixture stale: regenerate it with tools/release/install_platforms.py --write."""
    assert shutil.which("uv") is not None
    assert resolver.load()["requirements_sha256"] == resolver.requirements_sha256(
        resolver.locked_requirements()
    )


@pytest.mark.pypi_resolve
@pytest.mark.enable_socket  # uv asks PyPI for each wheel list: runs only when selected with -m pypi_resolve
def test_the_fixture_is_what_pypi_resolves_to_today() -> None:
    assert resolver.resolve_all()["resolves"] == resolver.load()["resolves"]
