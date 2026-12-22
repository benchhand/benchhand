# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project's ``benchhand.toml`` at the project loader boundary (design-v8.4 §1, Formats; bead bhn-yxm1r.4, M1.4):
an absent file holds the defaults, and a file with no bytes is ``record.empty`` as it is for every other project
TOML file."""

from __future__ import annotations

import os
from pathlib import Path

from benchhand_core.project.settings import load_project_settings


def codes(root: Path) -> list[tuple[str, str | None]]:
    return [(each.code, each.path) for each in load_project_settings(root).findings]


def test_an_absent_file_holds_the_defaults(tmp_path: Path) -> None:
    loaded = load_project_settings(tmp_path)

    assert (loaded.findings, loaded.document) == ((), {})
    assert loaded.model is not None


def test_a_file_with_no_bytes_is_record_empty_and_names_the_file(tmp_path: Path) -> None:
    (tmp_path / "benchhand.toml").write_bytes(b"")

    loaded = load_project_settings(tmp_path)

    assert codes(tmp_path) == [("record.empty", "benchhand.toml")]
    assert (loaded.document, loaded.model) == (None, None)


def test_a_file_of_only_a_comment_is_an_empty_document_not_an_empty_file(tmp_path: Path) -> None:
    (tmp_path / "benchhand.toml").write_text("# nothing set\n", encoding="utf-8")

    loaded = load_project_settings(tmp_path)

    assert loaded.findings == ()
    assert loaded.model is not None


def test_a_file_with_a_setting_loads_it(tmp_path: Path) -> None:
    (tmp_path / "benchhand.toml").write_text('[build.inputs]\nfont = "assets/f.ttf"\n', encoding="utf-8")

    loaded = load_project_settings(tmp_path)

    assert loaded.findings == ()
    assert loaded.document == {"build": {"inputs": {"font": "assets/f.ttf"}}}
    assert loaded.model is not None


def test_the_settings_loader_still_names_what_is_not_an_empty_file(tmp_path: Path) -> None:
    """A truncated file, a folder and a FIFO give the settings loader's findings, not ``record.empty``."""
    (tmp_path / "benchhand.toml").write_text("build.inputs.font =", encoding="utf-8")
    assert codes(tmp_path) == [("settings.parse_error", "benchhand.toml")]
    (tmp_path / "benchhand.toml").unlink()
    (tmp_path / "benchhand.toml").mkdir()
    assert codes(tmp_path) == [("settings.unreadable", "benchhand.toml")]
    (tmp_path / "benchhand.toml").rmdir()
    os.mkfifo(tmp_path / "benchhand.toml")
    assert codes(tmp_path) == [("settings.unreadable", "benchhand.toml")]
