# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Shared setup: stand-in ``gmsh`` and ``ccx`` programs and the provider as the host starts it."""

from __future__ import annotations

import stat
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance import load_manifest
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment

FOLDER = Path(__file__).resolve().parents[1]
MANIFEST = FOLDER / "benchhand-provider.toml"

GMSH_VERSION_OUTPUT = "5.0.0\n"
CCX_VERSION_OUTPUT = "\n  This is Version 2.24\n"


def launch_command(manifest: dict[str, Any]) -> list[str]:
    """The manifest's own ``command``, with this interpreter, which has the provider installed, for ``python``."""
    command = list(manifest["command"])
    if command[0] == "python":
        command[0] = sys.executable
    return command


COMMAND = launch_command(load_manifest(MANIFEST))


def stand_in(folder: Path, name: str, body: str) -> Path:
    """An executable ``name`` in ``folder`` that runs the Python ``body`` under this interpreter."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(f"#!{sys.executable}\n{textwrap.dedent(body)}", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def printing(output: str) -> str:
    """The body of a stand-in that prints ``output`` whatever it is asked."""
    return f"import sys\nsys.stdout.write({output!r})\n"


def put_tools(folder: Path, *, gmsh: str = GMSH_VERSION_OUTPUT, ccx: str = CCX_VERSION_OUTPUT) -> None:
    """Stand-in ``gmsh`` and ``ccx`` in ``folder`` that print the given version text."""
    stand_in(folder, "gmsh", printing(gmsh))
    stand_in(folder, "ccx", printing(ccx))


def environment(path: Path, root: Path) -> dict[str, str]:
    """The environment of a lookup: ``path`` as the whole of PATH, ``root`` as the managed folder."""
    return {"PATH": str(path), "BENCHHAND_SOLVER_ROOT": str(root)}


@pytest.fixture
def folders(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A PATH folder, an empty managed folder and a working folder."""
    path, root, work = tmp_path / "bin", tmp_path / "managed", tmp_path / "work"
    for folder in (path, root, work):
        folder.mkdir()
    return path, root, work


def provider_kit(tmp_path: Path, path: Path, root: Path) -> Kit:
    """A kit that starts the provider with ``path`` as its PATH and ``root`` as its managed folder."""
    scratch = tmp_path / "kit"
    scratch.mkdir()
    env = {**provider_environment([]), **environment(path, root), "HOME": str(tmp_path)}
    return Kit(command=COMMAND, scratch=scratch, env=env, manifest=load_manifest(MANIFEST))


