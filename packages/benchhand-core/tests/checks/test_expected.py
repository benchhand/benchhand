# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The expected set of a build over lamp-fdm: every applicable pair is expected, whatever ``[build]`` lists, and a
pair the list leaves out is marked excluded (design-v8.7 §14 M3.2, C-01). Ports the cases of flow/test_expected.py
that keep a check expected when its list is empty, absent or short."""

from __future__ import annotations

from benchhand_core.checks.expected import CheckRegistry, ExpectedSet, expected_set
from checks_support import EXAMPLE_BUILD, build_list, fdm_registry, flow, lamp_parts

APPLICABLE = [
    ("readback", "LMP-0001"),
    ("readback", "LMP-0004"),
    ("mass_target", "LMP-0001"),
    ("mass_target", "LMP-0004"),
    ("outputs_present", "project"),
    ("fdm.enclosure", "LMP-0001"),
    ("fdm.min_feature", "LMP-0001"),
    ("fdm.enclosure", "LMP-0004"),
    ("fdm.min_feature", "LMP-0004"),
]


def keys(expected: ExpectedSet) -> list[tuple[str, str]]:
    return sorted(pair.key for pair in expected.pairs)


def excluded(expected: ExpectedSet) -> list[tuple[str, str]]:
    return sorted(pair.key for pair in expected.pairs if pair.excluded)


def test_an_empty_build_list_still_expects_every_applicable_check_and_leaves_each_excluded() -> None:
    expected = expected_set(fdm_registry(), lamp_parts(), build_list())
    assert keys(expected) == sorted(APPLICABLE)
    assert excluded(expected) == sorted(pair for pair in APPLICABLE if pair != ("outputs_present", "project"))


def test_no_build_table_expects_the_same_pairs_all_excluded() -> None:
    expected = expected_set(fdm_registry(), lamp_parts(), flow('[save]\nchecks = ["schema"]\n'))
    assert keys(expected) == sorted(APPLICABLE)
    assert excluded(expected) == sorted(APPLICABLE)


def test_no_flow_file_at_all_expects_the_same_pairs_all_excluded() -> None:
    expected = expected_set(fdm_registry(), lamp_parts(), None)
    assert keys(expected) == sorted(APPLICABLE)
    assert excluded(expected) == sorted(APPLICABLE)


def test_the_example_list_less_its_process_check_excludes_each_process_pair_only() -> None:
    entries = [entry for entry in EXAMPLE_BUILD if entry != "fdm.*"]
    expected = expected_set(fdm_registry(), lamp_parts(), build_list(*entries))
    assert keys(expected) == sorted(APPLICABLE)
    assert excluded(expected) == [
        ("fdm.enclosure", "LMP-0001"),
        ("fdm.enclosure", "LMP-0004"),
        ("fdm.min_feature", "LMP-0001"),
        ("fdm.min_feature", "LMP-0004"),
    ]


def test_a_family_entry_names_every_check_of_the_family_and_the_whole_example_excludes_nothing() -> None:
    expected = expected_set(fdm_registry(), lamp_parts(), build_list(*EXAMPLE_BUILD))
    assert excluded(expected) == []


def test_outputs_present_is_excluded_when_the_release_list_leaves_it_out() -> None:
    expected = expected_set(fdm_registry(), lamp_parts(), build_list(*EXAMPLE_BUILD, release=()))
    assert excluded(expected) == [("outputs_present", "project")]


def test_a_list_spelling_one_process_check_excludes_its_sibling() -> None:
    expected = expected_set(fdm_registry(), lamp_parts(), build_list("fdm.enclosure"))
    assert [key for key in excluded(expected) if key[0].startswith("fdm.")] == [
        ("fdm.min_feature", "LMP-0001"),
        ("fdm.min_feature", "LMP-0004"),
    ]


def test_an_entry_that_names_no_registry_check_adds_no_pair() -> None:
    expected = expected_set(CheckRegistry(), lamp_parts(), build_list("misspelt_check"))
    assert keys(expected) == sorted(pair for pair in APPLICABLE if not pair[0].startswith("fdm."))


def test_only_pairs_a_list_names_and_the_registry_does_not_declare_inapplicable_are_dispatched() -> None:
    expected = expected_set(fdm_registry(), lamp_parts(), build_list("readback"))
    assert sorted(pair.key for pair in expected.to_dispatch) == [
        ("outputs_present", "project"),
        ("readback", "LMP-0001"),
        ("readback", "LMP-0004"),
    ]
