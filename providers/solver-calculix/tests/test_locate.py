# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lookup of gmsh and ccx: the managed folder, then PATH, and only the versions the provider accepts."""

from __future__ import annotations

import hashlib
from pathlib import Path

from benchhand_solver_calculix.locate import Found, NotFound, Place, locate
from conftest import CCX_VERSION_OUTPUT, GMSH_VERSION_OUTPUT, environment, printing, put_tools, stand_in

Folders = tuple[Path, Path, Path]


def test_stand_ins_on_path_at_the_accepted_versions_are_selected_with_no_download(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path)
    located = locate(environment(path, root), work)
    assert located.ready
    assert [(f.tool.name, f.version, f.place, f.executable) for f in located.found] == [
        ("gmsh", "5.0.0", Place.path, path / "gmsh"),
        ("ccx", "2.24", Place.path, path / "ccx"),
    ]
    assert located.found[0].sha256 == hashlib.sha256((path / "gmsh").read_bytes()).hexdigest()


def test_a_tool_of_an_unlisted_version_is_refused_and_the_reason_names_both_versions(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path, gmsh="4.13.1\n")
    located = locate(environment(path, root), work)
    assert not located.ready
    gmsh, ccx = located.results
    assert isinstance(ccx, Found)
    assert gmsh == NotFound(
        gmsh.tool, "the gmsh on PATH is version 4.13.1, and the provider accepts 5.0.0"
    )
    assert located.reason() == (
        "fea.solver_missing: the gmsh on PATH is version 4.13.1, and the provider accepts 5.0.0"
    )


def test_a_tool_that_prints_no_version_the_provider_reads_is_refused(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path, ccx="usage: ccx jobname\n")
    ccx = locate(environment(path, root), work).results[1]
    assert ccx == NotFound(
        ccx.tool, "the CalculiX on PATH reports no version the provider reads (it accepts 2.24)"
    )


def test_a_tool_that_exits_non_zero_is_not_taken_though_it_printed_a_listed_version(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path)
    stand_in(path, "ccx", f"import sys\nsys.stdout.write({CCX_VERSION_OUTPUT!r})\nsys.exit(1)\n")
    assert isinstance(locate(environment(path, root), work).results[1], NotFound)


def test_nothing_on_path_and_nothing_managed_names_the_tool_as_missing(folders: Folders) -> None:
    path, root, work = folders
    located = locate(environment(path, root), work)
    assert [item.reason for item in located.missing] == [
        "no gmsh (gmsh) in the managed folder or on PATH",
        "no CalculiX (ccx) in the managed folder or on PATH",
    ]


def test_a_managed_tool_is_taken_before_the_one_on_path(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path)
    stand_in(root / "gmsh-5.0.0" / "bin", "gmsh", printing(GMSH_VERSION_OUTPUT))
    found = locate(environment(path, root), work).found
    assert [(f.tool.name, f.place) for f in found] == [("gmsh", Place.managed), ("ccx", Place.path)]
    assert found[0].executable == root / "gmsh-5.0.0" / "bin" / "gmsh"


def test_a_managed_folder_is_taken_by_what_its_tool_reports_not_by_its_name(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path)
    stand_in(root / "gmsh-5.0.0" / "bin", "gmsh", printing("4.13.1\n"))
    gmsh = locate(environment(path, root), work).results[0]
    assert isinstance(gmsh, Found)
    assert gmsh.place is Place.path


def test_a_tool_that_hangs_is_refused_within_its_bound_and_never_taken(folders: Folders) -> None:
    from benchhand_solver_calculix.runs import RunBounds

    path, root, work = folders
    put_tools(path)
    stand_in(path, "ccx", "import time\ntime.sleep(60)\n")
    located = locate(environment(path, root), work, bounds=RunBounds(timeout_s=0.2, max_output_bytes=1024))
    assert isinstance(located.results[0], Found)
    assert isinstance(located.results[1], NotFound)
