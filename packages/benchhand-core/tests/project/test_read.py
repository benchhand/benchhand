# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A project file is read under the 4 MiB cap and inside the project folder, and every way the read can fail is a
named finding (design-v8.4 §1, Formats; bead bhn-yxm1r.4, M1.4). Ports the cap and containment cases of
test_record_yaml_limit.py and test_record_paths.py to the TOML read: a file past the cap is refused unread, a folder,
a FIFO and a link out of the project are refused, and a link that stays inside is followed."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_core.project.read import read_text

FOUR_MIB = 4 * 1024 * 1024
"""The design's cap of a project file, written out so that a change of ``TOML_CAP_BYTES`` fails here."""


def shape(finding: Finding | str) -> tuple[str, str, int | None, int | None]:
    assert isinstance(finding, Finding), "expected a finding"
    return finding.code, finding.path or "", finding.line, finding.column


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / "parts" / "LMP-0004").mkdir(parents=True)
    (tmp_path / "outside.toml").write_text("outside = true\n", encoding="utf-8")
    return root


def test_a_regular_file_is_read_as_text(project: Path) -> None:
    (project / "requirements.toml").write_text('[REQ-001]\ntext = "é"\n', encoding="utf-8")

    assert read_text(project, "requirements.toml") == '[REQ-001]\ntext = "é"\n'


@pytest.mark.parametrize("size", [FOUR_MIB - 1, FOUR_MIB])
def test_a_file_under_or_at_the_cap_is_read(project: Path, size: int) -> None:
    (project / "materials.toml").write_bytes(b"#" * size)

    assert isinstance(read_text(project, "materials.toml"), str)


def test_a_file_one_byte_over_the_cap_is_refused_and_names_the_file(project: Path) -> None:
    (project / "materials.toml").write_bytes(b"#" * (FOUR_MIB + 1))

    finding = read_text(project, "materials.toml")

    assert shape(finding) == ("record.too_large", "materials.toml", None, None)
    assert isinstance(finding, Finding) and "4,194,304" in finding.message


def test_a_file_that_is_absent_is_record_missing(project: Path) -> None:
    assert shape(read_text(project, "parts/LMP-0004/part.toml")) == (
        "record.missing",
        "parts/LMP-0004/part.toml",
        None,
        None,
    )


def test_a_file_of_no_bytes_is_record_empty_and_a_file_of_a_newline_is_read(project: Path) -> None:
    (project / "materials.toml").write_bytes(b"")
    (project / "interfaces.toml").write_bytes(b"\n")

    assert shape(read_text(project, "materials.toml")) == ("record.empty", "materials.toml", None, None)
    assert read_text(project, "interfaces.toml") == "\n"


def test_a_folder_with_a_file_s_name_is_refused(project: Path) -> None:
    (project / "parts" / "LMP-0004" / "part.toml").mkdir()

    assert shape(read_text(project, "parts/LMP-0004/part.toml")) == (
        "record.path_refused",
        "parts/LMP-0004/part.toml",
        None,
        None,
    )


def test_a_fifo_is_refused_without_waiting_for_a_writer(project: Path) -> None:
    os.mkfifo(project / "requirements.toml")

    assert shape(read_text(project, "requirements.toml")) == (
        "record.path_refused",
        "requirements.toml",
        None,
        None,
    )


def test_a_link_out_of_the_project_is_refused_and_a_link_inside_is_followed(
    project: Path, tmp_path: Path
) -> None:
    (project / "requirements.toml").symlink_to(tmp_path / "outside.toml")
    (project / "real.toml").write_text("inside = true\n", encoding="utf-8")
    (project / "materials.toml").symlink_to("real.toml")

    assert shape(read_text(project, "requirements.toml")) == (
        "record.path_refused",
        "requirements.toml",
        None,
        None,
    )
    assert read_text(project, "materials.toml") == "inside = true\n"


def test_a_link_loop_is_unreadable(project: Path) -> None:
    (project / "flow.toml").symlink_to("flow.toml")

    finding = read_text(project, "flow.toml")

    assert isinstance(finding, Finding) and (finding.code, finding.path) == ("record.unreadable", "flow.toml")


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_a_file_the_user_can_t_read_is_unreadable(project: Path) -> None:
    secret = project / "interfaces.toml"
    secret.write_text("a = 1\n", encoding="utf-8")
    secret.chmod(0)

    assert shape(read_text(project, "interfaces.toml")) == (
        "record.unreadable",
        "interfaces.toml",
        None,
        None,
    )


@pytest.mark.parametrize(
    ("data", "line", "column"),
    [(b"\xff", 1, 1), (b"a = 1\nb = \xe9\n", 2, 5), (b"a = 1\r\nb = \xc3", 2, 5)],
    ids=["first-byte", "second-line", "cut-sequence-after-crlf"],
)
def test_bytes_that_are_not_utf8_give_save_invalid_at_the_first_bad_byte(
    project: Path, data: bytes, line: int, column: int
) -> None:
    (project / "materials.toml").write_bytes(data)

    assert shape(read_text(project, "materials.toml")) == ("save.invalid", "materials.toml", line, column)
