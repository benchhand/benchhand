# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The Python tags of the FreeCAD in use, read by running its interpreter (spec 015, FR-046, FR-061; research R6).

The interpreter runs a short script, which writes its implementation, version, ABI flags, platform, C library
version and running macOS version to a file named in the script: ``freecadcmd`` opens every argument after the script as a document, and its
console output carries FreeCAD's own lines. Spec 010's ``run_tool`` runs it under the build's bounds.

The tags pick the installer's target (``uv pip install --python-version --python-platform``), so the installer
chooses, for each pinned distribution, a wheel FreeCAD's Python accepts: an exact ``cp311`` wheel, an ``abi3`` one or
a universal ``py3-none-any`` one (FR-061). The target keeps the interpreter's own platform range, never a narrower
default: on macOS the running macOS version goes to the installer as ``MACOSX_DEPLOYMENT_TARGET``, and on Linux the
target names the interpreter's glibc. A glibc newer than uv's newest named target is the host's own, since FreeCAD's
Python on Linux runs on the host's C library, so the installer then reads the platform from benchhand's interpreter
(``--python``), which runs on the same one.
"""

from __future__ import annotations

import json
import os
import sys
import sysconfig
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_core.providers.environments.builder import EnvironmentBuildFailure
from benchhand_core.providers.environments.runner import Bounds, run_tool

TAGS_MAX_BYTES = 4096
"""The most the tag file may hold; the script writes about 200 bytes."""
OUTPUT_TAIL_BYTES = 4096
MANYLINUX_MIN = 17
MANYLINUX_MAX = 40
"""The glibc minor versions that uv names as ``<arch>-manylinux_2_<minor>`` targets. A newer glibc is the host's,
and the installer reads it from benchhand's own interpreter."""
MACOS_MIN = 11
"""The first macOS on arm64; from it on a macOS wheel tag names only the major version."""
_SCRIPT = """\
import json, os, platform, sys, sysconfig
libc = os.confstr("CS_GNU_LIBC_VERSION") if "CS_GNU_LIBC_VERSION" in getattr(os, "confstr_names", {{}}) else None
tags = {{
    "implementation": sys.implementation.name,
    "version": list(sys.version_info[:2]),
    "abiflags": getattr(sys, "abiflags", ""),
    "platform": sysconfig.get_platform(),
    "libc": libc if libc and libc.startswith("glibc ") else None,
    "macos": platform.mac_ver()[0] or None,
}}
with open({out!r}, "w", encoding="utf-8") as handle:
    json.dump(tags, handle)
"""
_ARCHES = {"x86_64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}


@dataclass(frozen=True)
class InstallerTarget:
    """The installer's platform options and the environment it runs with, for one FreeCAD Python."""

    options: tuple[str, ...]
    env: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class PythonTags:
    """What FreeCAD's Python reports about itself: ``cp`` and its version, such as (3, 11), and where it runs: its
    platform, its glibc on Linux and the running macOS version on macOS."""

    implementation: str
    version: tuple[int, int]
    platform: str
    glibc: tuple[int, int] | None = None
    macos: tuple[int, int] | None = None

    @property
    def tag(self) -> str:
        """The interpreter and ABI tag, such as ``cp311``."""
        return f"{self.implementation}{self.version[0]}{self.version[1]}"

    @property
    def python_version(self) -> str:
        return f"{self.version[0]}.{self.version[1]}"

    def installer_target(self) -> InstallerTarget:
        """The installer's target for this interpreter, such as ``--python-platform x86_64-manylinux_2_35``, with
        the interpreter's whole platform range: its running macOS version or its glibc, never a narrower default."""
        system, _, rest = self.platform.partition("-")
        arch = _ARCHES.get(rest.rpartition("-")[2] if system == "macosx" else rest)
        if system == "macosx" and arch == "aarch64" and self.macos is not None and self.macos[0] >= MACOS_MIN:
            return InstallerTarget(
                ("--python-platform", "aarch64-apple-darwin"),
                {"MACOSX_DEPLOYMENT_TARGET": f"{self.macos[0]}.0"},
            )
        if system == "linux" and arch is not None and self.glibc is not None:
            target = self._linux_target(arch, self.glibc)
            if target is not None:
                return target
        raise EnvironmentBuildFailure(
            f"FreeCAD's Python runs on {self.platform}{_libc_text(self.glibc)}{_macos_text(self.macos)}, which has "
            "no installer target: only macOS 11 or later on arm64, and Linux on x86_64 or aarch64 with glibc 2.17 "
            f"to 2.{MANYLINUX_MAX} or the host's own glibc, are supported",
            state="finished",
        )

    def _linux_target(self, arch: str, glibc: tuple[int, int]) -> InstallerTarget | None:
        major, minor = glibc
        if major != 2 or minor < MANYLINUX_MIN:
            return None
        if minor <= MANYLINUX_MAX:
            return InstallerTarget(("--python-platform", f"{arch}-manylinux_2_{minor}"))
        if (host_platform(), host_glibc()) == (self.platform, glibc):
            return InstallerTarget(("--python", sys.executable))
        return None


def host_platform() -> str:
    """The platform benchhand's own interpreter runs on, as ``sysconfig`` names it."""
    return sysconfig.get_platform()


def host_glibc() -> tuple[int, int] | None:
    """The glibc benchhand's own interpreter runs on, or None off glibc."""
    known = "CS_GNU_LIBC_VERSION" in getattr(os, "confstr_names", {})
    return _glibc(os.confstr("CS_GNU_LIBC_VERSION") if known else None)


def read_python_tags(interpreter: Path, *, bounds: Bounds, cwd: Path) -> PythonTags:
    """Run ``interpreter``, FreeCAD's ``freecadcmd`` or its Python, on the tag script, and read what it wrote."""
    with tempfile.TemporaryDirectory(prefix="benchhand-freecad-tags-") as scratch:
        out, script = Path(scratch, "tags.json"), Path(scratch, "tags.py")
        script.write_text(_SCRIPT.format(out=str(out)), encoding="utf-8")
        try:
            code, output = run_tool(
                [str(interpreter), str(script)], cwd=cwd, bounds=bounds, tail_bytes=OUTPUT_TAIL_BYTES
            )
        except OSError as error:
            raise EnvironmentBuildFailure(
                f"can't run FreeCAD's Python {interpreter}: {error}", state="finished"
            ) from None
        if code != 0:
            raise EnvironmentBuildFailure(
                f"FreeCAD's Python {interpreter} ended with status {code} while its tags were read",
                state="finished",
                output=output,
            )
        return _parse(_read(out, interpreter))


def _read(out: Path, interpreter: Path) -> Any:
    try:
        with out.open("rb") as handle:
            data = handle.read(TAGS_MAX_BYTES + 1)
    except OSError:
        data = b""
    if not data or len(data) > TAGS_MAX_BYTES:
        raise EnvironmentBuildFailure(f"FreeCAD's Python {interpreter} reported no tags", state="finished")
    try:
        return json.loads(data)
    except ValueError:
        raise EnvironmentBuildFailure(
            f"FreeCAD's Python {interpreter} reported tags that aren't JSON", state="finished"
        ) from None


def _parse(raw: Any) -> PythonTags:
    """The tags of a CPython without ABI flags: anything else gets no wheel pick, and is refused."""
    try:
        implementation, version, abiflags = raw["implementation"], raw["version"], raw["abiflags"]
        platform, libc, macos = raw["platform"], raw["libc"], raw.get("macos")
        major, minor = (int(part) for part in version)
    except (KeyError, TypeError, ValueError):
        raise EnvironmentBuildFailure(
            "FreeCAD's Python reported tags in another shape", state="finished"
        ) from None
    if implementation != "cpython" or abiflags or not isinstance(platform, str):
        raise EnvironmentBuildFailure(
            f"FreeCAD's Python is {implementation} {major}.{minor} with ABI flags {abiflags!r}; "
            "only a CPython without ABI flags is supported",
            state="finished",
        )
    return PythonTags("cp", (major, minor), platform, _glibc(libc), _macos(macos))


def _glibc(libc: Any) -> tuple[int, int] | None:
    if not isinstance(libc, str):
        return None
    major, _, minor = libc.removeprefix("glibc ").partition(".")
    try:
        return int(major), int(minor.partition(".")[0])
    except ValueError:
        return None


def _macos(version: Any) -> tuple[int, int] | None:
    if not isinstance(version, str):
        return None
    major, _, minor = version.partition(".")
    try:
        return int(major), int(minor.partition(".")[0] or "0")
    except ValueError:
        return None


def _macos_text(macos: tuple[int, int] | None) -> str:
    return f" on macOS {macos[0]}.{macos[1]}" if macos else ""


def _libc_text(glibc: tuple[int, int] | None) -> str:
    return f" with glibc {glibc[0]}.{glibc[1]}" if glibc else ""
