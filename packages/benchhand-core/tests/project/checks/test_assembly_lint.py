# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``assembly_lint`` save check ships in M2 with ``split_suggested`` and ``depth`` only, each a ``warn`` (design-v8.7
§2, Assembly files). The assembly's size bounds of ``test_assembly_budget.py`` survive here as warnings: a project is
never refused for them."""

from __future__ import annotations

from pathlib import Path

from .support import append, findings, orderable_lamp, save_checks


def occurrences(count: int, parent: str | None = None) -> str:
    extra = "" if parent is None else f'parent = "{parent}"\n'
    return "".join(f'[occurrence.o{index}]\npn = "LMP-0001"\n{extra}\n' for index in range(count))


def chain(depth: int) -> str:
    return "".join(
        f'[subassembly.s{index}]\ntitle = "s{index}"\n'
        + (f'parent = "s{index - 1}"\n' if index else "")
        + "\n"
        for index in range(depth)
    )


def lint(root: Path, assembly: str) -> list[tuple[str, str, str | None]]:
    (root / "assembly.toml").write_text(assembly, encoding="utf-8")
    return findings(save_checks(root)["assembly_lint"])


def test_forty_occurrences_at_the_top_are_not_a_split_suggestion(tmp_path: Path) -> None:
    assert lint(orderable_lamp(tmp_path), occurrences(40)) == []


def test_forty_one_occurrences_at_the_top_suggest_a_split(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    assert lint(root, occurrences(41)) == [("warn", "assembly.split_suggested", "top")]
    assert save_checks(root)["assembly_lint"].status.value == "warn"


def test_a_subassembly_that_places_forty_one_occurrences_suggests_its_own_split(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    assert lint(root, '[subassembly.arm]\ntitle = "Arm"\n\n' + occurrences(41, "arm")) == [
        ("warn", "assembly.split_suggested", "arm")
    ]


def test_a_chain_of_32_subassemblies_is_within_the_default_depth(tmp_path: Path) -> None:
    assert lint(orderable_lamp(tmp_path), chain(32)) == []


def test_a_chain_of_33_subassemblies_is_one_past_the_default_depth(tmp_path: Path) -> None:
    assert lint(orderable_lamp(tmp_path), chain(33)) == [("warn", "assembly.depth", "s32")]


def test_the_depth_limit_is_the_projects_assembly_setting(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(root, "benchhand.toml", "\n[assembly]\nmax_depth = 2\n")
    assert lint(root, chain(3)) == [("warn", "assembly.depth", "s2")]
