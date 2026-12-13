# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""validate() reports spec 003's version.label_collision (spec 007 FR-037; bead bhn-5syv).

Two clones that each seal v4 and are merged leave two claims of v4; validate passes spec 003's finding on
unchanged, and is clean of it once one claim is deleted.
"""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record.validate import validate

from storage.test_labels import _merged_seals

LABEL_COLLISION = "version.label_collision"


def _collisions(root: Path) -> list[tuple[str, str]]:
    return [(found.code, found.message) for found in validate(root) if found.code == LABEL_COLLISION]


def test_validate_reports_the_collision_of_two_merged_seals_naming_both_claims(tmp_path: Path) -> None:
    layout, second_claim, first_claim = _merged_seals(tmp_path)
    (layout.root / "design").mkdir()
    ((code, message),) = _collisions(layout.root)
    assert code == "version.label_collision"
    assert message.startswith("The label v4 has 2 different seals: ")
    for claim in (first_claim, second_claim):
        assert claim.relative_to(layout.root).as_posix() in message


def test_validate_is_clean_of_the_collision_once_one_claim_is_deleted(tmp_path: Path) -> None:
    layout, _second_claim, first_claim = _merged_seals(tmp_path)
    (layout.root / "design").mkdir()
    first_claim.unlink()
    assert _collisions(layout.root) == []
