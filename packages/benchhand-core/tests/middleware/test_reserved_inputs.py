# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Inputs a job opens after its starting call returned (spec 011, FR-051, FR-062; spec 007, FR-044): the paths the
call reports before the start (``reserve_input``), the only files the job may open (``open_reserved``), and the
handle's note of whether a file was read to its end."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from benchhand_core.middleware import CallContext, InputNotReserved, InputOutsideRoots, Surface, ToolReport
from benchhand_core.middleware import step as step_module
from benchhand_core.storage.inside import FileOverCapError, read_regular, sha256_regular
from benchhand_core.storage.served import serving

BYTES = b"the reported file\n"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    (root / "reported.txt").write_bytes(BYTES)
    (root / "other.txt").write_bytes(b"not reported\n")
    return root


def report_of(root: Path) -> ToolReport:
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
    )
    return ToolReport(context)


def test_a_reserved_path_opens_after_the_start_and_is_stamped_with_the_bytes_read(project: Path) -> None:
    report = report_of(project)
    report.reserve_input("reported.txt")
    assert report.inputs == [], "a reported path alone stamps nothing: no byte was read for it"

    (project / "reported.txt").write_bytes(b"changed after the start\n")
    with report.open_reserved(project / "reported.txt") as handle:
        handle.read()

    [stamped] = report.inputs
    assert (stamped.root, stamped.path) == (None, "reported.txt")
    assert stamped.sha256 == hashlib.sha256(b"changed after the start\n").hexdigest()


def test_a_path_that_was_not_reserved_is_refused_before_it_is_opened(project: Path) -> None:
    report = report_of(project)
    report.reserve_input("reported.txt")

    with pytest.raises(InputNotReserved) as refused:
        report.open_reserved("other.txt")

    assert refused.value.path == "other.txt"
    assert report.inputs == []


def test_a_reserved_file_that_is_absent_raises_the_open_s_own_error_and_a_path_outside_every_root_is_refused(
    project: Path,
) -> None:
    report = report_of(project)
    report.reserve_input("later.txt")
    with pytest.raises(FileNotFoundError):
        report.open_reserved("later.txt")
    with pytest.raises(InputOutsideRoots):
        report.reserve_input("../outside.txt")
    assert len(report.refusals) == 1


def test_a_file_of_a_reserved_name_under_another_package_folder_is_refused_unopened(tmp_path: Path) -> None:
    first, second = tmp_path / "A", tmp_path / "B"
    first.mkdir()
    second.mkdir()
    (second / "table.yaml").write_bytes(b"not reserved\n")
    context = CallContext(
        project_root=None,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        package_roots=(first.resolve(), second.resolve()),
    )
    report = ToolReport(context)
    report.reserve_input(first / "table.yaml")  # missing, and its name is the name of B's file

    with pytest.raises(InputNotReserved) as refused:
        report.open_reserved(second / "table.yaml")

    assert refused.value.path == "table.yaml"
    assert report.inputs == [], "the file B holds was neither opened nor stamped"


def test_the_reserved_paths_survive_a_copy_of_the_report(project: Path) -> None:
    report = report_of(project)
    report.reserve_input("reported.txt")
    assert report.__deepcopy__({}).reserved == {(None, "reported.txt")}


def test_a_handle_knows_whether_it_was_read_to_its_end(project: Path) -> None:
    report = report_of(project)
    report.reserve_input("reported.txt")
    with report.open_reserved("reported.txt") as partial:
        partial.read(3)
        assert not partial.read_to_end
    with report.open_reserved("reported.txt") as whole:
        assert whole.read(len(BYTES) + 1) == BYTES
        assert whole.read_to_end


def test_served_reads_go_through_the_opener_and_a_read_past_the_cap_is_refused(project: Path) -> None:
    report = report_of(project)
    report.reserve_input("reported.txt")

    with serving(lambda path: report.open_reserved(path)):
        assert read_regular(project / "reported.txt", 100) == BYTES
        assert sha256_regular(project / "reported.txt") == hashlib.sha256(BYTES).hexdigest()
        with pytest.raises(FileOverCapError):
            read_regular(project / "reported.txt", 3)
        with pytest.raises(InputNotReserved):
            read_regular(project / "other.txt", 100)

    assert read_regular(project / "other.txt", 100) == b"not reported\n", (
        "the block ended: reads open the file"
    )


def test_a_reserved_directory_is_refused_with_the_path_as_it_was_written(project: Path) -> None:
    (project / "design").mkdir()
    report = report_of(project)
    report.reserve_input("design")

    with pytest.raises(InputOutsideRoots) as refused:
        report.open_reserved("design")

    assert refused.value.finding.path == "design"
    assert [finding.path for finding in report.refusals] == ["design"]


def test_a_reserved_absolute_spelling_of_a_directory_names_no_path_in_the_refusal(project: Path) -> None:
    (project / "design").mkdir()
    report = report_of(project)
    report.reserve_input(project / "design")

    with pytest.raises(InputOutsideRoots) as refused:
        report.open_reserved(project / "design")

    assert refused.value.finding.path is None


def test_the_reserved_open_still_opens_the_checked_path(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "link.txt").symlink_to("reported.txt")
    report = report_of(project)
    report.reserve_input("link.txt")
    lookup = step_module.contained_place

    def lookup_then_retarget(path: object, context: CallContext) -> object:
        found = lookup(path, context)  # type: ignore[arg-type]
        (project / "link.txt").unlink()
        (project / "link.txt").symlink_to("other.txt")
        return found

    monkeypatch.setattr(step_module, "contained_place", lookup_then_retarget)

    with report.open_reserved("link.txt") as handle:
        assert handle.read() == BYTES

    [stamped] = report.inputs
    assert (stamped.root, stamped.path) == (None, "reported.txt")
