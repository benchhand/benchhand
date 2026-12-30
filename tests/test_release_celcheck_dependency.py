# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""benchhand's dependency on benchhand-celcheck (bead bhn-1nxul): the pin follows the tool's version, and the marker
applies exactly where release.yml publishes a wheel of the tool.

Where no wheel ships (Windows, Intel macOS, other Linux architectures) a plain dependency would make an installer fall
back to the sdist, which needs Go, so benchhand wouldn't install. The marker leaves the dependency out there: benchhand
installs, and a project's own rules give ``infra.celcheck.missing`` with its fix (the wheel test of
tests/test_celcheck_install.py runs that refusal in an installed environment).

The marker also holds the macOS floor of the wheel (``macosx_13_0_arm64``, Darwin 22): on macOS 12 the installer would
not take that wheel and would try the sdist, which needs Go. The Linux floors of the wheel (glibc 2.17, musl 1.1) can't
be written as a marker; benchhand-core's own dependency on ``cel-expr-python`` already puts the Linux floor higher
(``test_the_linux_floor_of_the_tool_is_below_what_cel_expr_python_already_needs``)."""

from __future__ import annotations

import io
import re
import shutil
import subprocess
import tarfile
import tomllib
import zipfile
from pathlib import Path

import pytest
from _rc_wheels import celcheck_wheel, supplied_constraints
from packaging.markers import Marker
from packaging.requirements import Requirement
from packaging.tags import sys_tags
from packaging.utils import parse_wheel_filename
from release_gate.pypi import WHEEL_PLATFORMS

ROOT = Path(__file__).resolve().parents[1]
DISTRIBUTION = "benchhand-celcheck"
DARWIN_OF_MACOS = 9
"""Darwin's major version is macOS's plus 9 from macOS 11 on (macOS 13 is Darwin 22, macOS 12 is Darwin 21)."""


def _requirement() -> Requirement:
    document = tomllib.loads((ROOT / "packages" / "benchhand" / "pyproject.toml").read_text(encoding="utf-8"))
    found = [Requirement(text) for text in document["project"]["dependencies"]]
    ours = [requirement for requirement in found if requirement.name == DISTRIBUTION]
    assert len(ours) == 1, f"benchhand declares {len(ours)} requirements on {DISTRIBUTION}"
    return ours[0]


def _environment(platform: str, macos_release: int | None = None) -> dict[str, str]:
    """The marker variables of a ``sysconfig.get_platform()``-form platform of ``WHEEL_PLATFORMS``: on macOS, the
    release of ``macos_release`` (a Darwin major version) or else the platform's own minimum."""
    machine = platform.rsplit("-", 1)[1]
    system = {"linux": "linux", "macosx": "darwin"}[platform.split("-", 1)[0]]
    environment = {"sys_platform": system, "platform_machine": machine, "platform_release": "6.8.0"}
    if system == "darwin":
        darwin = macos_release if macos_release is not None else _darwin_floor(platform)
        environment["platform_release"] = f"{darwin}.1.0"
    return environment


def _darwin_floor(platform: str) -> int:
    """The Darwin major version of the macOS version a ``macosx-13.0-arm64``-form platform names."""
    return int(platform.split("-")[1].split(".")[0]) + DARWIN_OF_MACOS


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


def test_the_marker_holds_from_the_macos_the_wheel_is_tagged_for_and_not_before() -> None:
    """macosx_13_0_arm64 needs macOS 13 (Darwin 22): the wheel's tag and the marker give one floor, so macOS 12
    (Darwin 21) installs benchhand without the tool, not by an attempt to build its sdist."""
    marker = _requirement().marker
    assert marker is not None
    [platform] = [name for name in WHEEL_PLATFORMS[DISTRIBUTION] if name.startswith("macosx-")]
    floor = _darwin_floor(platform)
    assert floor == 22
    assert marker.evaluate(_environment(platform, floor))
    assert marker.evaluate(_environment(platform, floor + 1))
    assert not marker.evaluate(_environment(platform, floor - 1))


def test_the_linux_floor_of_the_tool_is_below_what_cel_expr_python_already_needs() -> None:
    """The wheel is tagged manylinux_2_17 and musllinux_1_1, which a marker can't express. benchhand-core's
    ``cel-expr-python`` has no musllinux wheel and none below glibc 2.26, so a host under the tool's floor can't install
    benchhand at all, and the tool adds no host that fails only on it (docs/release/candidates.md)."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    [package] = [entry for entry in lock["package"] if entry["name"] == "cel-expr-python"]
    tags = [parse_wheel_filename(Path(wheel["url"]).name)[3] for wheel in package["wheels"]]
    linux = sorted({str(tag) for group in tags for tag in group if "linux" in tag.platform})
    assert linux, "cel-expr-python has no Linux wheel"
    assert not [tag for tag in linux if "musllinux" in tag]
    floors = [
        tuple(map(int, found.groups()))
        for tag in linux
        if (found := re.search(r"manylinux_(\d+)_(\d+)", tag))
    ]
    assert floors
    assert min(floors) >= (2, 17), linux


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
    """The marker's two clauses, as the brief states them: Linux on x86_64 and aarch64, macOS on arm64 from Darwin 22 (macOS 13)."""
    marker = _requirement().marker
    assert marker == Marker(
        "(sys_platform == 'linux' and platform_machine in 'x86_64 aarch64')"
        " or (sys_platform == 'darwin' and platform_machine == 'arm64' and platform_release >= '22')"
    )


# --- an installer on a host with no wheel never looks at the sdist ---


def _index(folder: Path) -> Path:
    """A folder an installer reads as ``--find-links``: a stand-in ``benchhand`` wheel whose only requirement is the
    committed one on the tool, and the tool's sdist alone, with no wheel. The sdist's metadata is static and its build
    backend doesn't exist, so a build of it can't succeed, as the real one can't without Go."""
    folder.mkdir()
    metadata = f"Metadata-Version: 2.1\nName: benchhand\nVersion: 0.3.0\nRequires-Dist: {_requirement()}\n"
    wheel = "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    with zipfile.ZipFile(folder / "benchhand-0.3.0-py3-none-any.whl", "w") as archive:
        archive.writestr("benchhand-0.3.0.dist-info/METADATA", metadata)
        archive.writestr("benchhand-0.3.0.dist-info/WHEEL", wheel)
        archive.writestr("benchhand-0.3.0.dist-info/RECORD", "")
    members = {
        "benchhand_celcheck-0.1.0/PKG-INFO": "Metadata-Version: 2.4\nName: benchhand-celcheck\nVersion: 0.1.0\n",
        "benchhand_celcheck-0.1.0/pyproject.toml": (
            '[build-system]\nrequires = ["no-such-backend-for-the-test"]\nbuild-backend = "no_such_backend"\n'
            '[project]\nname = "benchhand-celcheck"\nversion = "0.1.0"\n'
        ),
    }
    with tarfile.open(folder / "benchhand_celcheck-0.1.0.tar.gz", "w:gz") as archive:
        for name, text in members.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return folder


def _resolve(index: Path, platform: str, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """``uv pip compile`` of ``benchhand==0.3.0`` for ``platform`` from ``index`` alone, with every wheel required of
    the tool, so a resolution that needs the tool fails and one that doesn't has it left out."""
    uv = shutil.which("uv")
    assert uv is not None
    requirements = tmp_path / "requirements.in"
    requirements.write_text("benchhand==0.3.0\n", encoding="utf-8")
    command = [
        uv, "pip", "compile", requirements, "--no-index", "--find-links", index, "--no-cache", "--quiet",
        "--python-version", "3.12", "--python-platform", platform, "--only-binary", DISTRIBUTION, "--no-header",
    ]  # fmt: skip
    env = {"PATH": str(Path(uv).parent), "UV_NO_CONFIG": "1", "HOME": str(tmp_path)}
    return subprocess.run(command, env=env, capture_output=True, text=True, check=False, timeout=120)


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
@pytest.mark.parametrize(
    "platform",
    ["x86_64-apple-darwin", "x86_64-pc-windows-msvc", "aarch64-pc-windows-msvc", "riscv64-unknown-linux"],
)
def test_a_platform_without_a_wheel_resolves_benchhand_without_looking_for_the_tool(
    tmp_path: Path, platform: str
) -> None:
    done = _resolve(_index(tmp_path / "index"), platform, tmp_path)
    assert done.returncode == 0, done.stderr
    assert "benchhand==0.3.0" in done.stdout
    assert DISTRIBUTION not in done.stdout


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
@pytest.mark.parametrize("platform", ["x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu"])
def test_the_same_index_needs_the_tool_where_the_marker_holds(tmp_path: Path, platform: str) -> None:
    """The control of the test above: with the tool's wheel absent, the resolution that is meant to need it fails
    on it, so the test above passes because of the marker and not for want of a wheel anywhere. uv can't set a
    macOS release, so macOS 12 and 13 are held by the marker tests above and not resolved here."""
    done = _resolve(_index(tmp_path / "index"), platform, tmp_path)
    assert done.returncode != 0
    assert DISTRIBUTION in done.stderr


# --- a wheel test installs the tool from the release's wheels, never from an index ---


def _dist(folder: Path, *, with_host_tool: bool) -> Path:
    """A folder of empty files named as a release's wheels: benchhand-core and the tool's wheel of every platform of
    ``WHEEL_PLATFORMS`` this host's installer doesn't take, and with `with_host_tool` one it does."""
    folder.mkdir()
    supported = set(sys_tags())
    (folder / "benchhand_core-0.3.0-py3-none-any.whl").touch()
    for tag in WHEEL_PLATFORMS[DISTRIBUTION].values():
        name = f"benchhand_celcheck-0.1.0-py3-none-{tag}.whl"
        if not any(found in supported for found in parse_wheel_filename(name)[3]):
            (folder / name).touch()
    if with_host_tool:
        (folder / "benchhand_celcheck-0.1.0-py3-none-any.whl").touch()
    return folder


def test_the_constraints_pin_each_wheel_of_the_release_and_refuse_a_release_without_the_hosts_tool(
    tmp_path: Path,
) -> None:
    """PR-justified: without this check, a release that lacks the tool's wheel for the host would still install in
    tests/test_celcheck_install.py, with the tool taken from an index that holds a copy of its version."""
    whole = _dist(tmp_path / "whole", with_host_tool=True)
    lines = supplied_constraints(whole, tmp_path / "whole.txt", tool_required=True).read_text().splitlines()
    assert sorted(line.split(" @ ")[0] for line in lines) == ["benchhand-celcheck", "benchhand-core"]
    assert all(line.split(" @ ")[1].startswith("file:///") for line in lines)

    short = _dist(tmp_path / "short", with_host_tool=False)
    assert celcheck_wheel(short) is None
    with pytest.raises(AssertionError, match="no benchhand-celcheck wheel that fits this host"):
        supplied_constraints(short, tmp_path / "short.txt", tool_required=True)
    # Where the marker doesn't hold the tool isn't wanted: no wheel of it is required.
    supplied_constraints(short, tmp_path / "short-ok.txt", tool_required=False)
