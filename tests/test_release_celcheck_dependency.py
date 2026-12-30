# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand's dependency on benchhand-celcheck (bead bhn-1nxul): the pin follows the tool's version, and the marker
applies exactly where release.yml publishes a wheel of the tool.

Where no wheel ships (Windows, Intel macOS, other Linux architectures) a plain dependency would make an installer fall
back to the sdist, which needs Go, so benchhand wouldn't install. The marker leaves the dependency out there: benchhand
installs, and a project's own rules give ``infra.celcheck.missing`` with its fix (the wheel test of
tests/test_celcheck_install.py runs that refusal in an installed environment)."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from packaging.markers import Marker
from packaging.requirements import Requirement
from release_gate.pypi import WHEEL_PLATFORMS

ROOT = Path(__file__).resolve().parents[1]
DISTRIBUTION = "benchhand-celcheck"


def _requirement() -> Requirement:
    document = tomllib.loads((ROOT / "packages" / "benchhand" / "pyproject.toml").read_text(encoding="utf-8"))
    found = [Requirement(text) for text in document["project"]["dependencies"]]
    ours = [requirement for requirement in found if requirement.name == DISTRIBUTION]
    assert len(ours) == 1, f"benchhand declares {len(ours)} requirements on {DISTRIBUTION}"
    return ours[0]


def _environment(platform: str) -> dict[str, str]:
    """The marker variables of a ``sysconfig.get_platform()``-form platform of ``WHEEL_PLATFORMS``."""
    machine = platform.rsplit("-", 1)[1]
    system = {"linux": "linux", "macosx": "darwin"}[platform.split("-", 1)[0]]
    return {"sys_platform": system, "platform_machine": machine}


def test_the_pin_is_the_version_of_the_tool_in_tools_celcheck() -> None:
    tool = tomllib.loads((ROOT / "tools" / "celcheck" / "pyproject.toml").read_text(encoding="utf-8"))
    pinned = [specifier for specifier in _requirement().specifier]
    assert [(specifier.operator, specifier.version) for specifier in pinned] == [
        ("==", tool["project"]["version"])
    ]


def test_the_marker_holds_on_each_platform_that_has_a_wheel() -> None:
    marker = _requirement().marker
    assert marker is not None
    platforms = WHEEL_PLATFORMS[DISTRIBUTION]
    assert platforms, "the tool has no platforms"
    for platform in platforms:
        assert marker.evaluate(_environment(platform)), platform


@pytest.mark.parametrize(
    ("system", "machine"),
    [
        ("win32", "AMD64"),
        ("win32", "ARM64"),
        ("darwin", "x86_64"),
        ("linux", "armv7l"),
        ("linux", "i686"),
        ("linux", "ppc64le"),
        ("linux", "s390x"),
        ("freebsd", "amd64"),
        ("cygwin", "x86_64"),
    ],
)
def test_the_marker_fails_where_no_wheel_ships(system: str, machine: str) -> None:
    marker = _requirement().marker
    assert marker is not None
    assert not marker.evaluate({"sys_platform": system, "platform_machine": machine})


def test_the_marker_is_only_the_platforms_the_wheels_name() -> None:
    """The marker's two clauses, as the brief states them: Linux on x86_64 and aarch64, macOS on arm64."""
    marker = _requirement().marker
    assert marker == Marker(
        "(sys_platform == 'linux' and platform_machine in 'x86_64 aarch64')"
        " or (sys_platform == 'darwin' and platform_machine == 'arm64')"
    )
