# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An existing part needs an interface to a part that isn't existing (design-v8.7 §2; INV-4). Ports the cases of
``KT/record/test_existing_parts.py`` that survive onto ``interfaces.toml`` and the placed occurrences."""

from __future__ import annotations

from pathlib import Path

from .support import edit, findings, orderable_lamp, save_checks

IF_006 = (
    '[IF-006]\nkind = "fit"\na = { occ = "upper-link", feature = "head_clevis" }\n'
    'b = { occ = "head", feature = "knuckle_seating_face" }\nclearance_mm = 0.2\n'
)
SPARE = 'title = "Desk"\nsupply = "existing"\nmaterial = "aluminium"\n'


def missing(root: Path) -> list[tuple[str, str, str | None]]:
    return [
        each for each in findings(save_checks(root)["references"]) if each[1] == "existing.interface_missing"
    ]


def test_an_existing_part_joined_to_a_made_part_by_occurrence_ids_passes(tmp_path: Path) -> None:
    assert missing(orderable_lamp(tmp_path)) == []


def test_an_existing_part_joined_by_its_pn_passes(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(
        root,
        "interfaces.toml",
        'a = { occ = "upper-link", feature = "head_clevis" }',
        'a = { occ = "LMP-0003", feature = "head_clevis" }',
    )
    assert missing(root) == []


def test_an_existing_part_with_no_interface_is_named(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "interfaces.toml", IF_006, "")
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("fail", "existing.interface_missing")
    assert missing(root) == [("fail", "existing.interface_missing", "LMP-0003")]
    assert "LMP-0003" in result.message


def test_an_interface_between_two_existing_parts_counts_for_neither(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    (root / "parts" / "LMP-0011").mkdir()
    (root / "parts" / "LMP-0011" / "part.toml").write_text(SPARE, encoding="utf-8")
    edit(
        root,
        "interfaces.toml",
        'b = { occ = "head", feature = "knuckle_seating_face" }',
        'b = { occ = "LMP-0011", feature = "top" }',
    )
    assert missing(root) == [
        ("fail", "existing.interface_missing", "LMP-0003"),
        ("fail", "existing.interface_missing", "LMP-0011"),
    ]


def test_a_made_or_bought_part_needs_no_interface(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    (root / "interfaces.toml").write_text("# no interfaces\n", encoding="utf-8")
    assert missing(root) == [("fail", "existing.interface_missing", "LMP-0003")]


def test_an_interface_that_names_no_part_joins_nothing(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(
        root,
        "interfaces.toml",
        'b = { occ = "head", feature = "knuckle_seating_face" }',
        'b = { occ = "nowhere", feature = "top" }',
    )
    assert missing(root) == [("fail", "existing.interface_missing", "LMP-0003")]
