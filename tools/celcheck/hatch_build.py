# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Builds the compile tool for the wheel (ADR-0020; spec 009, research R9).

Hatch runs this hook for the wheel target. It compiles ``tools/celcheck/`` with the Go toolchain of the building host,
as ``task cel-tool`` does (``CGO_ENABLED=0``, ``-trimpath``, ``GOTOOLCHAIN=local``), into a scratch folder, and ships
the executable as the wheel's script ``benchhand-celcheck``, so an installer puts it in the environment's ``bin/``
and lists it in the distribution's ``RECORD``, where spec 002's lookup reads it. The wheel is a platform wheel:
``py3-none-<platform>``, since the binary is static and links no Python. It builds for the host's platform, or for
the one ``BENCHHAND_WHEEL_PLATFORM`` names: the tool is pure Go (``CGO_ENABLED=0``), so any host cross-compiles it, and
release.yml's build makes one wheel per platform of ``release_gate.pypi.WHEEL_PLATFORMS`` on Linux. An editable build
ships no files.

One validated target gives both the wheel's tag and Go's ``GOOS`` and ``GOARCH``: ``BENCHHAND_WHEEL_PLATFORM`` or the
building interpreter's platform (``sysconfig.get_platform()``), in the same form, with a ``universal2`` macOS interpreter narrowed to the machine it runs on, since the
binary holds one architecture. Every Go setting that picks the target or the bytes is set here, never inherited, so
an inherited ``GOARCH`` can't put another architecture's binary under this tag, and a platform outside the supported
targets is refused. The Go must be ``GO_VERSION``, the version ``mise.toml`` pins, so a build from a checkout and from
its sdist give the same bytes; ``-buildvcs=false`` keeps the checkout's Git state out of them, and an empty build ID
keeps a rebuild on another host byte for byte the same (``release_gate check-published`` compares it with PyPI's).
"""

from __future__ import annotations

import os
import platform as host
import re
import shutil
import struct
import subprocess
import sysconfig
import tempfile
from pathlib import Path
from typing import Any, NamedTuple

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

EXECUTABLE = "benchhand-celcheck"
"""The script's name: the distribution's, which ``find_celcheck`` looks for in the distribution's files."""
GO_VERSION = "1.27.5"
"""The Go that builds the wheel: the one ``mise.toml`` pins (tests/test_celcheck_build_hook.py holds the two equal)."""
BUILD_SECONDS = 900
VERSION_SECONDS = 60
LINUX_ARCHES = {"x86_64": "amd64", "aarch64": "arm64"}
DARWIN_ARCHES = {"x86_64": "amd64", "arm64": "arm64"}
"""The supported targets: each architecture of the building interpreter's platform, with Go's name for it."""
GO_KEPT = frozenset(
    {"GOPATH", "GOROOT", "GOCACHE", "GOMODCACHE", "GOTMPDIR", "GOPROXY", "GONOPROXY", "GOPRIVATE", "GOSUMDB"}
    | {"GONOSUMDB", "GOINSECURE", "GOAUTH"}
)
"""The Go settings a build keeps from its environment: where Go and its files are (``check_go`` holds that Go to
``GO_VERSION``), and where modules come from, which ``go.sum`` checks. None of them changes the binary."""
PLATFORM_ENV = "BENCHHAND_WHEEL_PLATFORM"
"""Names the platform to build for, in ``sysconfig.get_platform()``'s form; release_gate.pypi.WHEEL_PLATFORM_ENV."""
DARWIN_MINIMUM = (13, 0)
"""The oldest macOS the binary runs on, whatever the interpreter was built for: the one Go 1.27's linker writes into
the executable's ``LC_BUILD_VERSION``. The hook reads it back from each macOS build and refuses a binary whose
minimum isn't this one, so a Go that raises it can't ship under an older tag."""
MACHO_MAGIC_64 = 0xFEEDFACF
"""A 64-bit little-endian Mach-O header's magic number."""
MACHO_HEADER_SIZE = 32
LC_BUILD_VERSION = 0x32
_MACOS_RELEASE = re.compile(r"[0-9]+\.[0-9]+")


class TargetError(RuntimeError):
    """The building host's platform or Go can't build a wheel whose tag says what its binary is."""


class Target(NamedTuple):
    """One platform: the wheel's platform tag and the ``GOOS`` and ``GOARCH`` that build its binary. A named tuple,
    not a dataclass: hatchling loads this file without registering it as a module, which a dataclass needs."""

    tag: str
    goos: str
    goarch: str

    def environment(self, inherited: dict[str, str]) -> dict[str, str]:
        """``inherited`` without its Go settings, but where modules come from and where Go keeps its files, and with
        this target's. ``GOENV=off`` keeps the user's ``go env -w`` file out too, since it can set any of them."""
        environment = {
            key: value
            for key, value in inherited.items()
            if not key.startswith(("GO", "CGO_")) or key in GO_KEPT
        }
        environment |= {
            "GOOS": self.goos,
            "GOARCH": self.goarch,
            "CGO_ENABLED": "0",
            "GOTOOLCHAIN": "local",
            "GOENV": "off",
        }
        return environment


def target(platform: str | None = None, machine: str | None = None) -> Target:
    """The target of ``platform`` (``sysconfig.get_platform()``'s form, such as ``linux-x86_64`` or
    ``macosx-11.0-arm64``; by default PLATFORM_ENV's value, else the building interpreter's), with ``machine``
    (``platform.machine()``) choosing the architecture of a ``universal2`` one. Raises TargetError for any other
    platform."""
    raw = platform
    if raw is None:
        raw = os.environ.get(PLATFORM_ENV)
        if raw == "":
            raise TargetError(
                f"{PLATFORM_ENV} is set but empty: name a platform such as linux-x86_64, or unset it"
            )
    if raw is None:
        raw = sysconfig.get_platform()
    if raw.startswith("linux-"):
        return _linux(raw)
    parts = raw.split("-")
    if len(parts) != len(("macosx", "version", "arch")) or parts[0] != "macosx":
        raise TargetError(f"benchhand-celcheck builds no wheel for {raw}: Linux and macOS only")
    return _darwin(raw, parts[1], (machine or host.machine()) if parts[2] == "universal2" else parts[2])


def _linux(raw: str) -> Target:
    """A static Go binary links no libc, so one wheel serves glibc and musl: it is tagged ``manylinux_2_17`` (with its
    legacy alias ``manylinux2014``) and ``musllinux_1_1``, tags PyPI accepts, where a plain ``linux_*`` one is refused."""
    arch = raw.removeprefix("linux-")
    if arch not in LINUX_ARCHES:
        raise TargetError(
            f"benchhand-celcheck builds no wheel for {raw}: Linux on {', '.join(LINUX_ARCHES)} only"
        )
    tag = f"manylinux_2_17_{arch}.manylinux2014_{arch}.musllinux_1_1_{arch}"
    return Target(tag, "linux", LINUX_ARCHES[arch])


def _darwin(raw: str, release: str, arch: str) -> Target:
    """macOS on ``arch``, tagged with the later of the interpreter's deployment target and ``DARWIN_MINIMUM``."""
    if arch not in DARWIN_ARCHES:
        raise TargetError(
            f"benchhand-celcheck builds no wheel for {raw} on {arch}: {', '.join(DARWIN_ARCHES)} only"
        )
    if _MACOS_RELEASE.fullmatch(release) is None:
        raise TargetError(
            f"benchhand-celcheck can't read the macOS version of {raw}: it isn't N.N in ASCII digits"
        )
    major, _, minor = release.partition(".")
    version = max((int(major), int(minor)), DARWIN_MINIMUM)
    return Target(f"macosx_{version[0]}_{version[1]}_{arch}", "darwin", DARWIN_ARCHES[arch])


def macho_minimum(binary: bytes) -> tuple[int, int, int]:
    """The oldest macOS a 64-bit Mach-O executable runs on, as ``(major, minor, patch)``: its ``LC_BUILD_VERSION`` load
    command's ``minos``, which packs X.Y.Z as ``xxxx.yy.zz``. Raises TargetError for any other file, or one without
    that command."""
    if len(binary) < MACHO_HEADER_SIZE or struct.unpack_from("<I", binary)[0] != MACHO_MAGIC_64:
        raise TargetError("the macOS build of benchhand-celcheck is not a 64-bit Mach-O executable")
    (commands,) = struct.unpack_from("<I", binary, 16)
    offset = MACHO_HEADER_SIZE
    for _ in range(commands):
        if offset + 16 > len(binary):
            break
        command, size, _platform, minos = struct.unpack_from("<IIII", binary, offset)
        if command == LC_BUILD_VERSION:
            return minos >> 16, (minos >> 8) & 0xFF, minos & 0xFF
        if size < 8:
            break
        offset += size
    raise TargetError("the macOS build of benchhand-celcheck has no LC_BUILD_VERSION load command")


def check_macos_minimum(binary: bytes, tag: str) -> None:
    """Refuse a macOS binary whose minimum isn't DARWIN_MINIMUM, or is later than the one its wheel's ``tag``
    (``macosx_<major>_<minor>_<arch>``) promises: an installer on the tag's oldest macOS would take a wheel whose
    executable doesn't start there. The comparison keeps the patch number: a 13.0.1 minimum is later than 13.0."""
    found = macho_minimum(binary)
    _, major, minor, _ = tag.split("_", 3)
    tagged = (int(major), int(minor), 0)
    floor = (*DARWIN_MINIMUM, 0)
    if found != floor or found > tagged:
        raise TargetError(
            f"the benchhand-celcheck binary needs macOS {'.'.join(map(str, found))}, but the hook's floor is "
            f"{'.'.join(map(str, floor))} and the wheel's tag {tag}"
        )


def check_go(go: str, environment: dict[str, str], cwd: str) -> None:
    """Refuse a Go that isn't ``GO_VERSION``."""
    found = subprocess.run(  # noqa: S603  (the Go toolchain found on PATH)
        [go, "env", "GOVERSION"],
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        check=True,
        timeout=VERSION_SECONDS,
    ).stdout.strip()
    if found != f"go{GO_VERSION}":
        raise TargetError(
            f"benchhand-celcheck is built with go{GO_VERSION}, as mise.toml pins it, not {found!r}"
        )


class BuildToolHook(BuildHookInterface):
    """Compiles the tool and adds it to the wheel as its script."""

    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if self.target_name != "wheel" or version == "editable":
            return
        go = shutil.which("go")
        if go is None:
            msg = "the Go toolchain is needed to build benchhand-celcheck, and `go` isn't on PATH"
            raise RuntimeError(msg)
        chosen = target()
        environment = chosen.environment(dict(os.environ))
        check_go(go, environment, self.root)
        self._scratch = Path(tempfile.mkdtemp(prefix="benchhand-celcheck-build-"))
        binary = self._scratch / EXECUTABLE
        subprocess.run(  # noqa: S603  (the Go toolchain found on PATH, building this folder)
            [go, "build", "-trimpath", "-buildvcs=false", "-ldflags=-buildid=", "-o", str(binary), "."],
            cwd=self.root,
            env=environment,
            check=True,
            timeout=BUILD_SECONDS,
        )
        if chosen.goos == "darwin":
            check_macos_minimum(binary.read_bytes(), chosen.tag)
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-{chosen.tag}"
        build_data["shared_scripts"][str(binary)] = EXECUTABLE

    def finalize(self, version: str, build_data: dict[str, Any], artifact_path: str) -> None:
        del version, build_data, artifact_path
        scratch = getattr(self, "_scratch", None)
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
