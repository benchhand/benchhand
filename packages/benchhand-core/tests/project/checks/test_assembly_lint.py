# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_lint`` save check ships in M2 with ``split_suggested`` and ``depth`` only, each a ``warn`` (design-v8.7
§2, Assembly files). The assembly's size bounds of ``test_assembly_budget.py`` survive here as warnings: a project is
never refused for them. The rules are design-v4's: a file past N = 40 occurrences, and more than three levels below
the top assembly (design-v4 §2 rules 4 and 5; §14 step 17)."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.kernel.scene import Built, load_scene

from .support import findings, orderable_lamp, save_checks


def occurrences(count: int, parent: str | None = None, first: int = 0) -> str:
    extra = "" if parent is None else f'parent = "{parent}"\n'
    return "".join(
        f'[occurrence.o{index}]\npn = "LMP-0001"\n{extra}\n' for index in range(first, first + count)
    )


def subassembly(name: str, parent: str | None = None) -> str:
    return f'[subassembly.{name}]\ntitle = "{name}"\n' + (f'parent = "{parent}"\n' if parent else "") + "\n"


def chain(depth: int) -> str:
    """Subassemblies s0 to s<depth - 1>, each in the one before: s<n> is n + 1 levels below the top."""
    return "".join(subassembly(f"s{index}", f"s{index - 1}" if index else None) for index in range(depth))


def lint(root: Path, assembly: str, split: dict[str, str] | None = None) -> list[tuple[str, str, str | None]]:
    (root / "assembly.toml").write_text(assembly, encoding="utf-8")
    for name, text in (split or {}).items():
        (root / "assembly").mkdir(exist_ok=True)
        (root / "assembly" / name).write_text(text, encoding="utf-8")
    return findings(save_checks(root)["assembly_lint"])


def test_the_lamp_has_no_lint_warning(tmp_path: Path) -> None:
    result = save_checks(orderable_lamp(tmp_path))["assembly_lint"]
    assert (result.status.value, findings(result)) == ("pass", [])


def test_forty_occurrences_in_one_file_are_not_a_split_suggestion(tmp_path: Path) -> None:
    assert lint(orderable_lamp(tmp_path), occurrences(40)) == []


def test_forty_one_occurrences_in_one_file_suggest_a_split(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    assert lint(root, occurrences(41)) == [("warn", "assembly.split_suggested", "assembly.toml")]
    assert save_checks(root)["assembly_lint"].status.value == "warn"


def test_forty_one_occurrences_in_one_file_across_two_parents_suggest_a_split(tmp_path: Path) -> None:
    text = (
        subassembly("arm") + subassembly("base") + occurrences(21, "arm") + occurrences(20, "base", first=21)
    )
    assert lint(orderable_lamp(tmp_path), text) == [("warn", "assembly.split_suggested", "assembly.toml")]


def test_the_count_is_per_file_so_a_split_assembly_of_seventy_occurrences_passes(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    arm = subassembly("arm") + occurrences(30, "arm", first=40)
    assert lint(root, occurrences(40), {"arm.toml": arm}) == []


def test_a_split_file_past_forty_is_named(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    arm = subassembly("arm") + occurrences(41, "arm", first=1)
    assert lint(root, occurrences(1), {"arm.toml": arm}) == [
        ("warn", "assembly.split_suggested", "assembly/arm.toml")
    ]


def test_three_levels_below_the_top_are_within_the_depth(tmp_path: Path) -> None:
    assert lint(orderable_lamp(tmp_path), chain(3)) == []


def test_a_fourth_level_by_parent_is_assembly_depth(tmp_path: Path) -> None:
    assert lint(orderable_lamp(tmp_path), chain(4)) == [("warn", "assembly.depth", "s3")]


def test_a_fourth_level_through_an_occurrence_that_places_a_subassembly_is_assembly_depth(
    tmp_path: Path,
) -> None:
    placed = subassembly("unit") + '[occurrence.unit-1]\nsub = "unit"\nparent = "s2"\n'
    assert lint(orderable_lamp(tmp_path), chain(3) + placed) == [("warn", "assembly.depth", "unit")]


def test_the_projects_assembly_max_depth_limit_does_not_move_the_lint(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    (root / "benchhand.toml").write_text(
        (root / "benchhand.toml").read_text(encoding="utf-8") + "\n[assembly]\nmax_depth = 32\n",
        encoding="utf-8",
    )
    assert lint(root, chain(4)) == [("warn", "assembly.depth", "s3")]


def test_an_occurrence_named_by_its_part_number_in_lower_case_is_refused_on_save(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    assert lint(root, '[occurrence.lmp-0001]\npn = "LMP-0001"\n') == [
        ("fail", "assembly.occurrence_id_implicit", "lmp-0001")
    ]
    result = save_checks(root)["assembly_lint"]
    assert (result.status.value, result.reason) == ("fail", "assembly.occurrence_id_implicit")
    assert "lmp-0001" in result.message and "LMP-0001" in result.message


def test_the_finding_names_the_file_that_holds_the_occurrence(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    arm = subassembly("arm") + '[occurrence.lmp-0001]\npn = "LMP-0001"\nparent = "arm"\n'
    lint(root, occurrences(1), {"arm.toml": arm})
    report = save_checks(root)["assembly_lint"].report or {}
    assert [(each["code"], each["path"]) for each in report["findings"]] == [
        ("assembly.occurrence_id_implicit", "assembly/arm.toml")
    ]


def test_an_occurrence_under_a_placed_subassembly_is_not_refused_as_the_implicit_one(tmp_path: Path) -> None:
    """The kernel compares the instance path, ``arm-1/lmp-0001``, with the part number, so the occurrence is valid."""
    root = orderable_lamp(tmp_path)
    text = (
        subassembly("arm")
        + '[occurrence.arm-1]\nsub = "arm"\n\n'
        + '[occurrence.lmp-0001]\npn = "LMP-0001"\nparent = "arm"\n'
    )
    assert lint(root, text) == []
    assert save_checks(root)["assembly_lint"].status.value == "pass"
    built = load_scene(root, "lamp-fdm")
    assert isinstance(built, Built)
    assert [each.path for each in built.instances] == ["arm-1/lmp-0001"]


def test_an_occurrence_in_an_unplaced_nested_subassembly_is_still_refused(tmp_path: Path) -> None:
    text = (
        subassembly("arm")
        + subassembly("hand", "arm")
        + '[occurrence.lmp-0001]\npn = "LMP-0001"\nparent = "hand"\n'
    )
    assert lint(orderable_lamp(tmp_path), text) == [("fail", "assembly.occurrence_id_implicit", "lmp-0001")]


def test_the_fix_never_suggests_an_id_that_may_be_taken(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    lint(root, '[occurrence.lmp-0001]\npn = "LMP-0001"\n')
    message = save_checks(root)["assembly_lint"].message
    assert "choose an unused occurrence id" in message
    assert "lmp-0001-1" not in message


def test_an_occurrence_id_that_adds_a_suffix_to_the_part_number_is_not_refused(tmp_path: Path) -> None:
    assert lint(orderable_lamp(tmp_path), '[occurrence.lmp-0001-1]\npn = "LMP-0001"\n') == []


def test_an_occurrence_that_places_a_subassembly_is_not_judged_by_a_part_number(tmp_path: Path) -> None:
    assert lint(orderable_lamp(tmp_path), subassembly("arm") + '[occurrence.arm]\nsub = "arm"\n') == []


def test_an_assembly_that_breaks_its_contract_is_unknown_never_a_pass(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    assert lint(root, "[occurrence.o0]\npn = 5\n") == [("unknown", "assembly.input_invalid", "assembly.toml")]
    results = save_checks(root)
    assert (results["assembly_lint"].status.value, results["assembly_lint"].reason) == (
        "unknown",
        "assembly.input_invalid",
    )
    assert results["schema"].status.value == "fail"


def test_an_assembly_that_does_not_parse_is_unknown(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    assert lint(root, "[occurrence.o0\n") == [("unknown", "assembly.input_invalid", "assembly.toml")]
