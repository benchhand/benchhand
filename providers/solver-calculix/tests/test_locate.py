# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lookup of gmsh and ccx: the managed FreeCAD installs, then PATH, and only the versions the provider accepts."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from benchhand_solver_calculix import locate as locate_module
from benchhand_solver_calculix import provider as provider_module
from benchhand_solver_calculix import runs as runs_module
from benchhand_solver_calculix.catalogue import BUNDLES
from benchhand_solver_calculix.locate import Found, Located, NotFound, Place, locate
from benchhand_solver_calculix.runs import RunBounds
from conftest import (
    CCX_VERSION_OUTPUT,
    GMSH_VERSION_OUTPUT,
    environment,
    pinned_record,
    put_install,
    put_tools,
    stand_in,
)

Folders = tuple[Path, Path, Path]
BUNDLE_NOTE = (
    "install FreeCAD 1.1.4 (about 1 GB), which carries it; its bundled tools have run on Linux aarch64 only, and not "
    "yet on Linux x86-64 or macOS arm64"
)
NO_GMSH = (
    f"no gmsh (gmsh) in a FreeCAD install or on PATH: put gmsh 4.15.0 or 5.0.0 on PATH, or {BUNDLE_NOTE}"
)
NO_CCX = f"no CalculiX (ccx) in a FreeCAD install or on PATH: put ccx 2.23 or 2.24 on PATH, or {BUNDLE_NOTE}"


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
    assert gmsh == NotFound(
        gmsh.tool, "the gmsh on PATH is version 4.13.1, and the provider accepts 5.0.0, 4.15.0"
    )
    assert located.reason() == (
        "fea.solver_missing: the gmsh on PATH is version 4.13.1, and the provider accepts 5.0.0, 4.15.0"
    )


def test_a_tool_that_prints_no_version_the_provider_reads_is_refused(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path, ccx="usage: ccx jobname\n")
    ccx = locate(environment(path, root), work).results[1]
    assert ccx == NotFound(
        ccx.tool, "the CalculiX on PATH reports no version the provider reads (it accepts 2.24, 2.23)"
    )


def test_a_tool_that_exits_non_zero_is_not_taken_though_it_printed_a_listed_version(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path)
    stand_in(path, "ccx", f"import sys\nsys.stdout.write({CCX_VERSION_OUTPUT!r})\nsys.exit(1)\n")
    assert isinstance(locate(environment(path, root), work).results[1], NotFound)


def test_a_ccx_that_exits_201_after_its_banner_is_taken_as_the_real_one_does_and_a_gmsh_that_does_is_not(
    folders: Folders,
) -> None:
    """CalculiX exits with 201 after it prints its banner for ``-v``: measured on FreeCAD 1.1.4's ccx 2.23."""
    path, root, work = folders
    put_tools(path)
    stand_in(path, "ccx", f"import sys\nsys.stdout.write({CCX_VERSION_OUTPUT!r})\nsys.exit(201)\n")
    stand_in(path, "gmsh", f"import sys\nsys.stdout.write({GMSH_VERSION_OUTPUT!r})\nsys.exit(201)\n")
    gmsh, ccx = locate(environment(path, root), work).results
    assert isinstance(ccx, Found)
    assert ccx.version == "2.24"
    assert isinstance(gmsh, NotFound)


def test_nothing_on_path_and_no_install_names_the_tool_as_missing(folders: Folders) -> None:
    path, root, work = folders
    located = locate(environment(path, root), work)
    assert [item.reason for item in located.missing] == [
        NO_GMSH,
        NO_CCX,
    ]


def test_the_tools_of_a_pinned_freecad_install_are_taken_before_those_on_path(folders: Folders) -> None:
    """The control of the skipped installs below: a record that the download step writes for the pinned FreeCAD
    wins over valid tools on PATH."""
    path, root, work = folders
    put_tools(path)
    bin_folder = put_install(root)
    located = locate(environment(path, root), work)
    assert [(f.tool.name, f.version, f.place, f.executable) for f in located.found] == [
        ("gmsh", "4.15.0", Place.freecad, bin_folder / "gmsh"),
        ("ccx", "2.23", Place.freecad, bin_folder / "ccx"),
    ]


def _marking(folder: Path, marks: Path) -> None:
    """Stand-in ``gmsh`` and ``ccx`` in ``folder`` that print an accepted version and leave a file in ``marks``,
    so a test can tell whether either ever ran."""
    for name, output in (("gmsh", "4.15.0\n"), ("ccx", "\n  This is Version 2.23\n")):
        stand_in(
            folder,
            name,
            f"import pathlib, sys\npathlib.Path({str(marks)!r}, {name!r}).touch()\nsys.stdout.write({output!r})\n",
        )


def _skipped_for_path(
    tmp_path: Path, folders: Folders, record: dict[str, object], *, freecadcmd: bool = True
) -> Located:
    """A lookup with valid tools on PATH and a managed install with ``record``, and with no ``freecadcmd`` unless
    ``freecadcmd``, whose own tools must never run."""
    path, root, work = folders
    put_tools(path)
    bin_folder = put_install(root, record=record)
    if not freecadcmd:
        (bin_folder / "freecadcmd").unlink()
    marks = tmp_path / "marks"
    marks.mkdir()
    _marking(bin_folder, marks)
    located = locate(environment(path, root), work)
    assert [(f.tool.name, f.place, f.executable) for f in located.found] == [
        ("gmsh", Place.path, path / "gmsh"),
        ("ccx", Place.path, path / "ccx"),
    ]
    assert list(marks.iterdir()) == []
    assert [item.folder for item in located.skipped] == [root / "1.1.4"]
    return located


def test_an_install_whose_record_is_incomplete_and_has_no_freecadcmd_is_skipped_and_path_wins(
    tmp_path: Path, folders: Folders
) -> None:
    """The record names a ``freecadcmd`` that isn't there and none of where the install came from."""
    record = {"version": "1.1.4", "freecadcmd": "usr/bin/freecadcmd"}
    located = _skipped_for_path(tmp_path, folders, record, freecadcmd=False)
    assert located.skipped[0].reason.startswith("its install.json breaks the env/freecad-install contract at")


def test_an_install_whose_valid_record_names_an_unpinned_freecad_is_skipped_and_path_wins(
    tmp_path: Path, folders: Folders
) -> None:
    record = pinned_record() | {
        "version": "1.2.0",
        "url": "https://github.com/FreeCAD/FreeCAD/releases/download/1.2.0/FreeCAD_1.2.0.AppImage",
        "sha256": "1" * 64,
    }
    located = _skipped_for_path(tmp_path, folders, record)
    assert located.skipped[0].reason == "it is FreeCAD 1.2.0, and the tools are taken only from FreeCAD 1.1.4"


def test_an_install_of_the_pinned_version_from_another_archive_is_skipped(
    tmp_path: Path, folders: Folders
) -> None:
    located = _skipped_for_path(tmp_path, folders, pinned_record() | {"sha256": "1" * 64})
    assert "sha256 isn't the one pinned for FreeCAD 1.1.4" in located.skipped[0].reason


def test_an_install_for_another_platform_is_skipped(tmp_path: Path, folders: Folders) -> None:
    other = next(b for b in BUNDLES if b.platform != pinned_record()["platform"])
    record = pinned_record() | {
        "platform": other.platform,
        "kind": other.kind,
        "url": other.url,
        "sha256": other.sha256,
    }
    located = _skipped_for_path(tmp_path, folders, record)
    assert located.skipped[0].reason.startswith(f"it is FreeCAD for {other.platform}, and this machine is ")


def test_a_pinned_record_whose_freecadcmd_is_missing_is_skipped(tmp_path: Path, folders: Folders) -> None:
    located = _skipped_for_path(tmp_path, folders, pinned_record() | {"freecadcmd": "usr/bin/nothing"})
    assert located.skipped[0].reason == "its freecadcmd usr/bin/nothing isn't an executable file inside it"


def test_a_skipped_install_is_named_in_the_reason_of_a_lookup_that_found_nothing(folders: Folders) -> None:
    path, root, work = folders
    put_install(root, record=pinned_record() | {"version": "1.2.0"})
    located = locate(environment(path, root), work)
    assert located.reason().endswith(
        f"(skipped the FreeCAD install {root / '1.1.4'}: it is FreeCAD 1.2.0, and the tools are taken only from "
        "FreeCAD 1.1.4)"
    )


LOCATE_IN_A_CHILD = """
import json, sys
from pathlib import Path
from benchhand_solver_calculix.locate import locate
located = locate(json.loads(sys.argv[1]), Path(sys.argv[2]))
print(json.dumps([[f.tool.name, f.place.value, str(f.executable)] for f in located.found]))
"""


def test_a_fifo_with_no_writer_as_the_record_is_skipped_at_once_and_path_wins(folders: Folders) -> None:
    """Opening a FIFO that no process writes to waits for a writer: a lookup that did would never reach PATH."""
    path, root, work = folders
    put_tools(path)
    put_install(root)
    record = root / "1.1.4" / "install.json"
    record.unlink()
    os.mkfifo(record)
    finished = subprocess.run(
        [sys.executable, "-c", LOCATE_IN_A_CHILD, json.dumps(environment(path, root)), str(work)],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert json.loads(finished.stdout) == [
        ["gmsh", "path", str(path / "gmsh")],
        ["ccx", "path", str(path / "ccx")],
    ]
    assert locate(environment(path, root), work).skipped[0].reason == "its install.json isn't a regular file"


def _library_paths(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """The ``LD_LIBRARY_PATH`` and every ``DYLD_*`` value of each Python watchdog the runs start, as it starts."""
    seen: list[str | None] = []
    real = runs_module.subprocess.Popen

    def recording(argv, **kwargs):  # noqa: ANN001, ANN202
        env = kwargs.get("env") or {}
        seen.append(env.get("LD_LIBRARY_PATH"))
        seen.extend(value for name, value in env.items() if name.startswith("DYLD_"))
        return real(argv, **kwargs)

    monkeypatch.setattr(runs_module.subprocess, "Popen", recording)
    return seen


def _recording_its_library_path(folder: Path, name: str, output: str, seen: Path) -> None:
    stand_in(
        folder,
        name,
        f"import os, sys\nopen({str(seen)!r}, 'a').write(os.environ.get('LD_LIBRARY_PATH', '-') + '\\n')\n"
        f"sys.stdout.write({output!r})\n",
    )


def test_neither_the_watchdog_nor_the_tool_gets_the_bundles_lib_folder_in_its_library_path(
    tmp_path: Path, folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FreeCAD's bundled tools find their libraries through their own RPATH, so no library path is set: one set
    for the tool would reach the Python watchdog, which the loader starts first."""
    path, root, work = folders
    bin_folder = put_install(root)
    seen = tmp_path / "seen.txt"
    _recording_its_library_path(bin_folder, "gmsh", "4.15.0\n", seen)
    watchdogs = _library_paths(monkeypatch)
    environ = environment(path, root) | {"LD_LIBRARY_PATH": "/host/lib"}
    located = locate(environ, work)
    assert [f.place for f in located.found] == [Place.freecad, Place.freecad]
    assert watchdogs == ["/host/lib", "/host/lib"]
    assert seen.read_text() == "/host/lib\n"
    assert located.found[0].environment(environ)["LD_LIBRARY_PATH"] == "/host/lib"


def test_a_tool_on_path_after_a_refused_bundle_tool_gets_no_bundle_library_path(
    tmp_path: Path, folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    path, root, work = folders
    put_install(root, gmsh="4.13.1\n")
    put_tools(path)
    seen = tmp_path / "seen.txt"
    _recording_its_library_path(path, "gmsh", GMSH_VERSION_OUTPUT, seen)
    watchdogs = _library_paths(monkeypatch)
    gmsh = locate(environment(path, root), work).results[0]
    assert isinstance(gmsh, Found)
    assert gmsh.place is Place.path
    assert watchdogs == [None, None, None]
    assert seen.read_text() == "-\n"


def test_a_tool_on_path_runs_with_the_provider_library_path_and_nothing_added(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path)
    found = locate(environment(path, root) | {"LD_LIBRARY_PATH": "/host/lib"}, work).found[0]
    assert found.environment({"LD_LIBRARY_PATH": "/host/lib"})["LD_LIBRARY_PATH"] == "/host/lib"


def test_a_second_pinned_install_is_the_fallback_of_the_first(folders: Folders) -> None:
    path, root, work = folders
    first = put_install(root, "1.1.4", gmsh="4.13.1\n")  # its gmsh is refused
    second = put_install(root, "1.1.4-again")
    located = locate(environment(path, root), work)
    gmsh, ccx = located.results
    assert isinstance(gmsh, Found)
    assert gmsh.executable == second / "gmsh"
    assert isinstance(ccx, Found)
    assert ccx.executable == first / "ccx"


def test_a_freecad_install_is_taken_by_what_its_tool_reports_not_by_its_folder_name(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path)
    put_install(root, gmsh="4.13.1\n")
    gmsh = locate(environment(path, root), work).results[0]
    assert isinstance(gmsh, Found)
    assert gmsh.place is Place.path


def test_a_folder_without_a_usable_record_is_no_install(tmp_path: Path, folders: Folders) -> None:
    path, root, work = folders
    bin_folder = put_install(root)
    records = root / "1.1.4" / "install.json"
    for text in (
        "not json",
        "[]",
        '{"version": "1.1.4"}',
        json.dumps(pinned_record() | {"freecadcmd": "../x/usr/bin/f"}),
        json.dumps(pinned_record() | {"freecadcmd": "/abs/usr/bin/f"}),
        json.dumps(pinned_record() | {"installed_at": None}),
        json.dumps(pinned_record() | {"extra": 1}),
        "x" * 70_000,
    ):
        records.write_text(text, encoding="utf-8")
        located = locate(environment(path, root), work)
        assert located.found == (), text
        assert [item.folder for item in located.skipped] == [root / "1.1.4"], text
    records.unlink()
    assert locate(environment(path, root), work).skipped == ()
    assert (bin_folder / "gmsh").is_file()


def test_a_tool_of_an_install_that_links_out_of_the_install_is_not_taken(
    tmp_path: Path, folders: Folders
) -> None:
    path, root, work = folders
    bin_folder = put_install(root)
    put_tools(tmp_path / "elsewhere")
    (bin_folder / "gmsh").unlink()
    (bin_folder / "gmsh").symlink_to(tmp_path / "elsewhere" / "gmsh")
    located = locate(environment(path, root), work)
    assert located.results[0] == NotFound(located.results[0].tool, NO_GMSH)
    assert isinstance(located.results[1], Found)


def test_the_folder_of_installs_is_the_override_made_absolute_and_the_data_folder_otherwise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    assert locate_module.freecad_root({"BENCHHAND_FREECAD_ROOT": "installs"}) == tmp_path / "installs"
    assert locate_module.freecad_root({"BENCHHAND_FREECAD_ROOT": str(tmp_path / "abs")}) == tmp_path / "abs"
    assert locate_module.freecad_root({}).name == "freecad"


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
    assert ccx == NotFound(
        ccx.tool, "the CalculiX on PATH is version 2.24.1, and the provider accepts 2.24, 2.23"
    )


def test_a_relative_path_entry_is_skipped_so_the_file_run_and_the_file_hashed_are_one_file(
    tmp_path: Path, folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, root, work = folders
    here = tmp_path / "project"
    put_tools(here / "rel")
    put_tools(work / "rel", gmsh="4.13.1\n")  # the file that a relative entry names in the working folder
    monkeypatch.chdir(here)
    located = locate({"PATH": "rel", "BENCHHAND_FREECAD_ROOT": str(root)}, work)
    assert [item.reason for item in located.missing] == [
        NO_GMSH,
        NO_CCX,
    ]


def test_the_digest_is_that_of_the_file_that_reported_the_version(folders: Folders) -> None:
    path, root, work = folders
    put_tools(path)
    found = locate(environment(path, root), work).found
    assert all(item.executable.is_absolute() for item in found)
    assert [item.sha256 for item in found] == [
        hashlib.sha256(item.executable.read_bytes()).hexdigest() for item in found
    ]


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
        f"fea.solver_missing: {NO_GMSH}; "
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
    assert {"AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "BENCHHAND_FREECAD_ROOT"}.isdisjoint(names)
    assert {"PATH", "HOME", "OMP_NUM_THREADS"} <= set(names)
