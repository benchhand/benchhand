# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Neither benchhand's wheel nor its sdist carries gmsh or ccx: they come from upstream, never from us."""

from __future__ import annotations

import tarfile
import zipfile
from pathlib import Path

from conftest import FOLDER
from hatchling.build import build_sdist, build_wheel

EXECUTABLE_MAGIC = (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"MZ")
"""The first bytes of an ELF, a Mach-O, a universal Mach-O and a Windows executable."""
SOURCE_FILES = {
    "benchhand_solver_calculix/__init__.py",
    "benchhand_solver_calculix/__main__.py",
    "benchhand_solver_calculix/catalogue.py",
    "benchhand_solver_calculix/deck.py",
    "benchhand_solver_calculix/destinations.py",
    "benchhand_solver_calculix/faces.py",
    "benchhand_solver_calculix/identity.py",
    "benchhand_solver_calculix/inputs.py",
    "benchhand_solver_calculix/key.py",
    "benchhand_solver_calculix/locate.py",
    "benchhand_solver_calculix/meshing.py",
    "benchhand_solver_calculix/msh.py",
    "benchhand_solver_calculix/notice.py",
    "benchhand_solver_calculix/provider.py",
    "benchhand_solver_calculix/render.py",
    "benchhand_solver_calculix/results.py",
    "benchhand_solver_calculix/runs.py",
    "benchhand_solver_calculix/sections.py",
    "benchhand_solver_calculix/solving.py",
    "benchhand_solver_calculix/watchdog.py",
    "benchhand_solver_calculix/zone.py",
}


def _wheel_files(tmp_path: Path, monkeypatch) -> dict[str, bytes]:  # noqa: ANN001
    monkeypatch.chdir(FOLDER)
    with zipfile.ZipFile(tmp_path / build_wheel(str(tmp_path))) as wheel:
        return {name: wheel.read(name) for name in wheel.namelist()}


def test_the_wheel_holds_the_provider_source_and_no_binary(tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
    files = _wheel_files(tmp_path, monkeypatch)
    sources = {name for name in files if "dist-info" not in name}
    assert sources == SOURCE_FILES
    assert [name for name, body in files.items() if body.startswith(EXECUTABLE_MAGIC)] == []


def test_the_sdist_holds_no_file_named_gmsh_or_ccx_and_no_binary(tmp_path: Path, monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.chdir(FOLDER)
    with tarfile.open(tmp_path / build_sdist(str(tmp_path))) as sdist:
        members = [member for member in sdist.getmembers() if member.isfile()]
        heads = {member.name: sdist.extractfile(member).read(4) for member in members}  # type: ignore[union-attr]
    assert [name for name in heads if Path(name).name in {"gmsh", "ccx"}] == []
    assert [name for name, head in heads.items() if head.startswith(EXECUTABLE_MAGIC)] == []
