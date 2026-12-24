# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Builds the compile tool for the wheel (ADR-0020; spec 009, research R9).

Hatch runs this hook for the wheel target. It compiles ``tools/celcheck/`` with the Go toolchain of the building host,
as ``task cel-tool`` does (``CGO_ENABLED=0``, ``-trimpath``, ``GOTOOLCHAIN=local``), into a scratch folder, and ships
the executable as the wheel's script ``benchhand-celcheck``, so an installer puts it in the environment's ``bin/``
and lists it in the distribution's ``RECORD``, where spec 002's lookup reads it. The wheel is a platform wheel:
``py3-none-<platform>``, since the binary is static and links no Python. It builds for the host's platform only; the
release's wheel matrix (Phase 7) builds one per target on a host of each. An editable build ships no files.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sysconfig
import tempfile
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

EXECUTABLE = "benchhand-celcheck"
"""The script's name: the distribution's, which ``find_celcheck`` looks for in the distribution's files."""
BUILD_SECONDS = 900


def platform_tag(platform: str | None = None) -> str:
    """The wheel platform tag of ``platform`` (``sysconfig.get_platform()``'s form, such as ``linux-x86_64`` or
    ``macosx-11.0-arm64``). A static Go binary needs only glibc's oldest baseline on Linux, so Linux is tagged
    ``manylinux2014``; macOS keeps the host's deployment target."""
    raw = platform or sysconfig.get_platform()
    if raw.startswith("linux-"):
        return "manylinux2014_" + raw.removeprefix("linux-").replace("-", "_")
    return raw.replace("-", "_").replace(".", "_")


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
        self._scratch = Path(tempfile.mkdtemp(prefix="benchhand-celcheck-build-"))
        binary = self._scratch / EXECUTABLE
        environment = {**os.environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0"}
        subprocess.run(  # noqa: S603  (the Go toolchain found on PATH, building this folder)
            [go, "build", "-trimpath", "-o", str(binary), "."],
            cwd=self.root,
            env=environment,
            check=True,
            timeout=BUILD_SECONDS,
        )
        build_data["pure_python"] = False
        build_data["tag"] = f"py3-none-{platform_tag()}"
        build_data["shared_scripts"][str(binary)] = EXECUTABLE

    def finalize(self, version: str, build_data: dict[str, Any], artifact_path: str) -> None:
        del version, build_data, artifact_path
        scratch = getattr(self, "_scratch", None)
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
