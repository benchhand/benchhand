# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The product identity of ``[project]`` in ``benchhand.toml``: each of title, maker, contact and licensor known with
its value, or unknown, and never a placeholder (design-v8.7 §2, Product identity; INV-5). Ports the cases of
``KT/record/test_identity.py`` onto the project settings."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.project.identity import Identity, Known, Unknown, read_identity
from benchhand_core.project.settings import load_project_settings

PLACEHOLDERS = {"UNKNOWN", "TBD", "N/A", "", "unknown", "tbd"}


def identity_of(tmp_path: Path, project: str | None) -> Identity:
    """The identity a project with the ``[project]`` table ``project`` reads to."""
    if project is not None:
        (tmp_path / "benchhand.toml").write_text(f"[project]\n{project}", encoding="utf-8")
    loaded = load_project_settings(tmp_path)
    assert loaded.findings == ()
    assert loaded.model is not None
    return read_identity(loaded.model.project)


def test_four_fields_are_known_with_the_written_values(tmp_path: Path) -> None:
    text = (
        'title = "Desk lamp arm"\nmaker = "Example Workshop"\ncontact = "maker@example.com"\n'
        'licensor = "Example Licensing Ltd"\n'
    )
    assert identity_of(tmp_path, text) == Identity(
        title=Known("Desk lamp arm"),
        maker=Known("Example Workshop"),
        contact=Known("maker@example.com"),
        licensor=Known("Example Licensing Ltd"),
    )


def test_a_project_without_a_project_table_has_four_unknowns(tmp_path: Path) -> None:
    assert identity_of(tmp_path, None) == Identity(Unknown(), Unknown(), Unknown(), Unknown())


def test_a_project_with_only_licensor_has_one_known_and_three_unknowns(tmp_path: Path) -> None:
    assert identity_of(tmp_path, 'licensor = "Example Licensing Ltd"\n') == Identity(
        title=Unknown(), maker=Unknown(), contact=Unknown(), licensor=Known("Example Licensing Ltd")
    )


def test_a_blank_maker_reads_unknown_and_never_a_placeholder(tmp_path: Path) -> None:
    found = identity_of(tmp_path, 'title = "Desk lamp arm"\nmaker = "   "\n')
    assert found.maker == Unknown()
    assert not hasattr(found.maker, "value")
    for field in (found.title, found.maker, found.contact, found.licensor):
        assert isinstance(field, Unknown) or field.value not in PLACEHOLDERS
