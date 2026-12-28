# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``mates_with`` in the release manifest (design-v8.7 §2 Assembly operations and §10; O28; ADR-0021 decision 8; bead
bhn-hdcaj.23, M4.23).

Each case saves, builds and attaches a project with the real ``build_version`` and ``attach``, runs the real
``release.prepare`` and ``release.approve``, and reads the ``manifest.json`` the approval stores back from git. The
manifest is derived from ``interfaces.toml``: ``benchhand verify`` holds it to the approved view in
``test_version_verify_release.py``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pygit2
from benchhand_core.release.approve import Approved, approve
from benchhand_core.release.pending import pending_ref
from git_support import CHECKOUT
from project.save_support import World

from release.test_release import _approval, _built, _data, _prepared

_BRACKET = CHECKOUT / "tests" / "fixtures" / "bracket-sheet"
_LAMP_MATE = {"interface": "IF-006", "existing": "LMP-0003", "part": "LMP-0004", "kind": "fit"}
_ADDED = '\n[IF-007]\nkind = "fit"\na = { occ = "upper-link", feature = "head_clevis" }\nb = { occ = "head-bushing", feature = "knurl" }\n'
_ADDED_MATE = {"interface": "IF-007", "existing": "LMP-0003", "part": "LMP-0009", "kind": "fit"}


def _manifest_mates(project: World, version: str) -> list[dict[str, Any]]:
    """``mates_with`` of the ``manifest.json`` approving the version stores, and the view's, which must agree."""
    prepared = _prepared(project, version)
    approved = approve(project.open(), _approval(prepared))
    assert isinstance(approved, Approved), approved
    repo = pygit2.Repository(str(project.root))
    assert pending_ref(project.open().project_id, version) == approved.ref
    commit = repo[approved.commit].peel(pygit2.Commit)
    stored: list[dict[str, Any]] = json.loads(_data(commit.tree, "manifest.json"))["mates_with"]
    assert stored == [each.model_dump(mode="json") for each in prepared.view.mates_with]
    return stored


def _interface_added(folder: Path) -> None:
    with (folder / "interfaces.toml").open("a") as file:
        file.write(_ADDED)


def test_the_lamp_s_manifest_lists_the_interface_between_its_existing_part_and_a_product_part(
    tmp_path: Path,
) -> None:
    project, version = _built(tmp_path / "lamp")

    assert _manifest_mates(project, version) == [_LAMP_MATE]


def test_a_project_with_no_existing_part_has_an_empty_mates_with(tmp_path: Path) -> None:
    project, version = _built(tmp_path / "bracket", source=_BRACKET)

    assert _manifest_mates(project, version) == []


def test_an_interface_added_to_the_existing_part_is_a_new_entry_in_the_next_release_and_in_the_view(
    tmp_path: Path,
) -> None:
    before, before_version = _built(tmp_path / "before")
    after, after_version = _built(tmp_path / "after", _interface_added)

    assert _manifest_mates(before, before_version) == [_LAMP_MATE]
    assert _manifest_mates(after, after_version) == [_LAMP_MATE, _ADDED_MATE]
    assert [each.interface for each in _prepared(after, after_version).view.mates_with] == [
        "IF-006",
        "IF-007",
    ]
