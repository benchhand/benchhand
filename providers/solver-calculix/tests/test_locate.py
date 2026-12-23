# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lookup of gmsh and ccx: the managed folder, then PATH, and only the versions the provider accepts."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from benchhand_solver_calculix import locate as locate_module
from benchhand_solver_calculix import provider as provider_module
from benchhand_solver_calculix.locate import Found, NotFound, Place, locate
from benchhand_solver_calculix.runs import RunBounds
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


def test_a_tool_of_an_unlisted_version_is_refused_and_the_reason_names_both_versions(
    folders: Folders,
) -> None:
    path, root, work = folders
    put_tools(path, gmsh="4.13.1\n")
    located = locate(environment(path, root), work)
    assert not located.ready
    gmsh, ccx = located.results
    assert isinstance(ccx, Found)
    assert gmsh == NotFound(gmsh.tool, "the gmsh on PATH is version 4.13.1, and the provider accepts 5.0.0")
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
    path, root, work = folders
    put_tools(path)
    stand_in(path, "ccx", "import time\ntime.sleep(60)\n")
    located = locate(environment(path, root), work, bounds=RunBounds(timeout_s=0.2, max_output_bytes=1024))
    assert isinstance(located.results[1], NotFound)  # gmsh's own run may also pass the bound on a loaded host


def test_a_tool_that_reports_a_longer_version_than_the_one_accepted_is_refused(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path, ccx="\n  This is Version 2.24.1\n", gmsh="5.0.0.1\n")
    gmsh, ccx = locate(environment(path, root), work).results
    assert isinstance(gmsh, NotFound)
    assert ccx == NotFound(ccx.tool, "the CalculiX on PATH is version 2.24.1, and the provider accepts 2.24")


def test_a_relative_path_entry_is_skipped_so_the_file_run_and_the_file_hashed_are_one_file(
    tmp_path: Path, folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, root, work = folders
    here = tmp_path / "project"
    put_tools(here / "rel")
    put_tools(work / "rel", gmsh="4.13.1\n")  # the file that a relative entry names in the working folder
    monkeypatch.chdir(here)
    located = locate({"PATH": "rel", "BENCHHAND_SOLVER_ROOT": str(root)}, work)
    assert [item.reason for item in located.missing] == [
        "no gmsh (gmsh) in the managed folder or on PATH",
        "no CalculiX (ccx) in the managed folder or on PATH",
    ]


def test_the_digest_is_that_of_the_file_that_reported_the_version(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path)
    found = locate(environment(path, root), work).found
    assert all(item.executable.is_absolute() for item in found)
    assert [item.sha256 for item in found] == [
        hashlib.sha256(item.executable.read_bytes()).hexdigest() for item in found
    ]


def test_a_managed_tool_that_links_out_of_the_managed_folder_is_not_taken(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, work = folders
    put_tools(tmp_path / "elsewhere")
    (root / "gmsh-5.0.0" / "bin").mkdir(parents=True)
    (root / "gmsh-5.0.0" / "bin" / "gmsh").symlink_to(tmp_path / "elsewhere" / "gmsh")
    gmsh = locate(environment(path, root), work).results[0]
    assert gmsh == NotFound(gmsh.tool, "no gmsh (gmsh) in the managed folder or on PATH")


def test_a_link_to_the_managed_folder_is_resolved_and_a_relative_override_is_not_used(
    tmp_path: Path, folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, root, work = folders
    (tmp_path / "link").symlink_to(root)
    stand_in(root / "gmsh-5.0.0" / "bin", "gmsh", printing(GMSH_VERSION_OUTPUT))
    environ = {"PATH": str(path), "BENCHHAND_SOLVER_ROOT": str(tmp_path / "link")}
    assert locate(environ, work).found[0].executable == root.resolve() / "gmsh-5.0.0" / "bin" / "gmsh"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    relative = {"PATH": str(path), "BENCHHAND_SOLVER_ROOT": "managed"}
    assert locate_module.managed_root(relative) != (tmp_path / "managed").resolve()
    assert locate_module.managed_root(relative).name == "solvers"


def test_a_candidate_that_vanishes_after_its_version_is_read_is_refused_and_not_an_error(
    folders: Folders,
) -> None:
    path, root, work = folders
    put_tools(path)
    stand_in(
        path, "gmsh", f"import os, sys\nos.unlink(__file__)\nsys.stdout.write({GMSH_VERSION_OUTPUT!r})\n"
    )
    gmsh = locate(environment(path, root), work).results[0]
    assert isinstance(gmsh, NotFound)
    assert "can't be read" in gmsh.reason


def test_a_candidate_replaced_while_its_version_is_read_is_refused_and_gives_no_key(folders: Folders) -> None:
    """The file that ran printed the version, and another file is in its place by the time it would be hashed: its
    digest would key a solver that never ran."""
    path, root, work = folders
    put_tools(path)
    replacement = f"#!/bin/sh\nprintf {GMSH_VERSION_OUTPUT!r}\n"
    stand_in(
        path,
        "gmsh",
        "import os, sys\n"
        f"open(__file__ + '.new', 'w').write({replacement!r})\n"
        "os.chmod(__file__ + '.new', 0o755)\n"
        "os.replace(__file__ + '.new', __file__)\n"
        f"sys.stdout.write({GMSH_VERSION_OUTPUT!r})\n",
    )
    located = locate(environment(path, root), work)
    gmsh = located.results[0]
    assert gmsh == NotFound(
        gmsh.tool,
        "the bytes of the gmsh on PATH changed while its version was read, so the file that ran isn't known and "
        "can't be keyed",
    )
    assert not located.ready
    assert "environmentKey" not in provider_module.report(located)


def test_an_executable_over_the_hash_cap_is_refused_and_never_hashed_in_full(
    folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, root, work = folders
    put_tools(path)
    monkeypatch.setattr(locate_module, "MAX_EXECUTABLE_BYTES", 10)
    located = locate(environment(path, root), work)
    assert [type(item) for item in located.results] == [NotFound, NotFound]
    assert "larger than 10 bytes" in located.missing[0].reason


def test_a_tool_that_passes_its_time_bound_is_fea_timeout_and_not_a_missing_version(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path)
    (path / "gmsh").unlink()  # a bound this short could fail a working stand-in on a loaded host
    stand_in(path, "ccx", "import time\ntime.sleep(60)\n")
    located = locate(environment(path, root), work, bounds=RunBounds(timeout_s=0.3, max_output_bytes=1024))
    ccx = located.results[1]
    assert isinstance(ccx, NotFound)
    assert (ccx.code, ccx.reason) == (
        "fea.timeout",
        "the CalculiX on PATH didn't print its version within 0.3 s",
    )


def test_the_codes_of_a_missing_tool_and_a_timed_out_one_are_each_named_in_the_reason(
    folders: Folders,
) -> None:
    path, root, work = folders
    put_tools(path)
    (path / "gmsh").unlink()
    stand_in(path, "ccx", "import time\ntime.sleep(60)\n")
    located = locate(environment(path, root), work, bounds=RunBounds(timeout_s=0.3, max_output_bytes=1024))
    assert located.reason() == (
        "fea.solver_missing: no gmsh (gmsh) in the managed folder or on PATH; "
        "fea.timeout: the CalculiX on PATH didn't print its version within 0.3 s"
    )


def test_a_tool_sees_none_of_the_provider_environment_but_what_it_needs(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, work = folders
    put_tools(path)
    seen = tmp_path / "seen.json"
    stand_in(
        path,
        "gmsh",
        f"import json, os, sys\nopen({str(seen)!r}, 'w').write(json.dumps(sorted(os.environ)))\n"
        f"sys.stdout.write({GMSH_VERSION_OUTPUT!r})\n",
    )
    environ = environment(path, root) | {
        "AWS_SECRET_ACCESS_KEY": "s3cr3t",
        "GITHUB_TOKEN": "t0ken",
        "HOME": "/h",
    }
    assert isinstance(locate(environ, work).results[0], Found)
    names = json.loads(seen.read_text())
    assert {"AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "BENCHHAND_SOLVER_ROOT"}.isdisjoint(names)
    assert {"PATH", "HOME", "OMP_NUM_THREADS"} <= set(names)
