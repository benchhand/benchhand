# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The expected set of a build over lamp-fdm: every applicable pair is expected, whatever ``[build]`` lists, and a
pair the list leaves out is marked excluded, and a deferred check is expected when the record makes it applicable or a
list names it (design-v8.7 §2 Expected set, §14 M3.2, C-01). Ports the cases of flow/test_expected.py that keep a
check expected when its list is empty, absent or short."""

from __future__ import annotations

from benchhand_contracts.models.project.assembly_schema import ProjectJointType
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_core.checks.expected import CheckRegistry, ExpectedSet, Record, expected_set, names
from checks_support import EXAMPLE_BUILD, build_list, fdm_registry, flow, lamp_flow, lamp_record
from pydantic import ConfigDict

SWEEP = [
    ("joint_sweep", "j-003/low"),
    ("joint_sweep", "j-003/high"),
    ("joint_sweep", "j-007"),
    ("joint_sweep", "j-008"),
    ("joint_sweep", "j-009"),
]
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
    # Deferred checks the lamp's assembly makes applicable: the revolute j-003 and its fixed neighbours, and six placed
    # parts (§2).
    *SWEEP,
    ("no_interference", "project"),
    # Deferred checks the design declares applicable to every build (§§2, 22).
    ("cad.document", "project"),
    ("save_checks", "project"),
    ("build_checks", "project"),
    ("requirements_met", "project"),
]
DEFERRED_ALWAYS = [("cad.document", "project")]
RELEASE_DEFERRED = [("build_checks", "project"), ("requirements_met", "project"), ("save_checks", "project")]


def keys(expected: ExpectedSet) -> list[tuple[str, str]]:
    return sorted(pair.key for pair in expected.pairs)


def excluded(expected: ExpectedSet) -> list[tuple[str, str]]:
    return sorted(pair.key for pair in expected.pairs if pair.excluded)


def test_an_empty_build_list_still_expects_every_applicable_check_and_leaves_each_excluded() -> None:
    expected = expected_set(fdm_registry(), lamp_record(), build_list())
    assert keys(expected) == sorted(APPLICABLE)
    assert excluded(expected) == sorted(pair for pair in APPLICABLE if pair != ("outputs_present", "project"))


def test_no_build_table_expects_the_same_pairs_all_excluded() -> None:
    expected = expected_set(fdm_registry(), lamp_record(), flow('[save]\nchecks = ["schema"]\n'))
    assert keys(expected) == sorted(APPLICABLE)
    assert excluded(expected) == sorted(APPLICABLE)


def test_no_flow_file_at_all_expects_the_same_pairs_all_excluded() -> None:
    expected = expected_set(fdm_registry(), lamp_record(), None)
    assert keys(expected) == sorted(APPLICABLE)
    assert excluded(expected) == sorted(APPLICABLE)


def test_the_example_list_less_its_process_check_excludes_each_process_pair_only() -> None:
    entries = [entry for entry in EXAMPLE_BUILD if entry != "fdm.*"]
    expected = expected_set(fdm_registry(), lamp_record(), build_list(*entries))
    assert set(APPLICABLE) <= set(keys(expected))
    assert excluded(expected) == sorted(
        [
            ("fdm.enclosure", "LMP-0001"),
            ("fdm.enclosure", "LMP-0004"),
            ("fdm.min_feature", "LMP-0001"),
            ("fdm.min_feature", "LMP-0004"),
            *SWEEP,
            *DEFERRED_ALWAYS,
            *RELEASE_DEFERRED,
        ]
    )


def test_a_family_entry_names_every_check_of_the_family_and_the_whole_example_excludes_only_unlisted_deferred_checks() -> (
    None
):
    expected = expected_set(fdm_registry(), lamp_record(), build_list(*EXAMPLE_BUILD))
    assert excluded(expected) == sorted([*SWEEP, *DEFERRED_ALWAYS, *RELEASE_DEFERRED])


def test_outputs_present_is_excluded_when_the_release_list_leaves_it_out() -> None:
    expected = expected_set(fdm_registry(), lamp_record(), build_list(*EXAMPLE_BUILD, release=()))
    assert ("outputs_present", "project") in excluded(expected)


def test_a_list_spelling_one_process_check_excludes_its_sibling() -> None:
    expected = expected_set(fdm_registry(), lamp_record(), build_list("fdm.enclosure"))
    assert [key for key in excluded(expected) if key[0].startswith("fdm.")] == [
        ("fdm.min_feature", "LMP-0001"),
        ("fdm.min_feature", "LMP-0004"),
    ]


def test_an_entry_that_names_no_registry_check_adds_no_pair() -> None:
    expected = expected_set(fdm_registry(), lamp_record(), build_list("misspelt_check"))
    assert keys(expected) == sorted(APPLICABLE)


def test_lamp_fdm_s_flow_expects_each_deferred_check_it_lists_as_not_built_and_each_sweep_side() -> None:
    expected = expected_set(fdm_registry(), lamp_record(), lamp_flow())
    deferred = sorted(pair.key for pair in expected.pairs if pair.gap == "not_built")
    on_project = (
        "features_present",
        "no_interference",
        "drawing.sheet",
        "fea.strength",
        "fea.stiffness",
        "cad.document",
        "save_checks",
        "build_checks",
        "requirements_met",
        "drift_accepted",
        "machine_resolved",
    )
    assert deferred == sorted([*SWEEP[:2], *((check, "project") for check in on_project)])
    assert excluded(expected) == []


def test_each_side_of_a_revolute_joint_is_expected_and_each_fixed_joint_is_declared_inapplicable() -> None:
    expected = expected_set(fdm_registry(), lamp_record(), lamp_flow())
    sweep = [
        (pair.key, pair.gap, pair.inapplicable) for pair in expected.pairs if pair.check == "joint_sweep"
    ]
    assert sweep == [
        (("joint_sweep", "j-003/low"), "not_built", None),
        (("joint_sweep", "j-003/high"), "not_built", None),
        (("joint_sweep", "j-007"), None, "joint.fixed"),
        (("joint_sweep", "j-008"), None, "joint.fixed"),
        (("joint_sweep", "j-009"), None, "joint.fixed"),
    ]


def test_lamp_fdm_s_flow_without_joint_sweep_still_expects_both_sides_of_its_revolute_joint_left_out() -> (
    None
):
    expected = expected_set(fdm_registry(), lamp_record(), lamp_flow(leave="joint_sweep"))
    sweep = [(pair.key, pair.gap, pair.excluded) for pair in expected.pairs if pair.check == "joint_sweep"]
    assert sweep == [
        (("joint_sweep", "j-003/low"), "not_built", True),
        (("joint_sweep", "j-003/high"), "not_built", True),
        (("joint_sweep", "j-007"), None, True),
        (("joint_sweep", "j-008"), None, True),
        (("joint_sweep", "j-009"), None, True),
    ]


def test_a_list_naming_joint_sweep_for_a_record_with_no_joint_expects_the_one_pair_on_the_project() -> None:
    expected = expected_set(fdm_registry(), Record(lamp_record().parts, None), build_list("joint_sweep"))
    sweep = [(pair.key, pair.gap, pair.excluded) for pair in expected.pairs if pair.check == "joint_sweep"]
    assert sweep == [(("joint_sweep", "project"), "not_built", False)]


def test_an_assembly_with_only_fixed_joints_and_one_placed_part_makes_neither_sweep_nor_interference_applicable() -> (
    None
):
    lamp = lamp_record()
    assert lamp.assembly is not None
    joints = {
        key: joint.model_copy(update={"type": ProjectJointType.fixed})
        for key, joint in (lamp.assembly.joint or {}).items()
    }
    one = dict(list((lamp.assembly.occurrence or {}).items())[:1])
    fixed = Record(lamp.parts, lamp.assembly.model_copy(update={"joint": joints, "occurrence": one}))
    found = keys(expected_set(fdm_registry(), fixed, build_list()))
    assert ("joint_sweep", "project") not in found
    assert ("no_interference", "project") not in found
    no_assembly = keys(expected_set(fdm_registry(), Record(lamp.parts, None), build_list()))
    assert ("joint_sweep", "project") not in no_assembly
    assert ("no_interference", "project") not in no_assembly


class LaterPart(PartFile):
    """A part.toml once its bead adds ``[drawing]`` to the closed part contract; ``[[load_case]]`` is already in it."""

    model_config = ConfigDict(extra="allow")


# One load case in the part contract's form, as tests/fixtures/fea-beam has it.
TILT = {"id": "tilt", "fixed": ["base"], "forces": [{"feature": "head", "n": [0.0, 0.0, -10.0]}]}


def test_a_made_part_with_load_cases_or_a_drawing_table_makes_fea_and_drawing_sheet_applicable() -> None:
    lamp = lamp_record()
    head = LaterPart.model_validate(
        {**lamp.parts["LMP-0004"].model_dump(by_alias=True, exclude_none=True), "load_case": [TILT]}
    )
    loaded = Record({**lamp.parts, "LMP-0004": head}, lamp.assembly)
    found = keys(expected_set(fdm_registry(), loaded, build_list()))
    assert {("fea.strength", "project"), ("fea.stiffness", "project")} <= set(found)
    assert ("drawing.sheet", "project") not in found
    drawn = LaterPart.model_validate(
        {**lamp.parts["LMP-0001"].model_dump(by_alias=True, exclude_none=True), "drawing": {"type": "part"}}
    )
    found = keys(
        expected_set(fdm_registry(), Record({**lamp.parts, "LMP-0001": drawn}, lamp.assembly), build_list())
    )
    assert ("drawing.sheet", "project") in found
    assert ("fea.strength", "project") not in found


def test_a_family_wildcard_names_its_process_checks_and_never_a_bare_id() -> None:
    assert names("fdm.*", "fdm.enclosure")
    assert not names("fdm.*", "fdm")
    assert not names("outputs_present.*", "outputs_present")
    assert not names("fdm.*", "fdmx.enclosure")


def test_a_made_part_whose_process_has_no_plugin_is_expected_once_under_its_process_and_fdm_star_names_it() -> (
    None
):
    expected = expected_set(CheckRegistry(), lamp_record(), lamp_flow())
    unsupported = [(pair.key, pair.excluded) for pair in expected.pairs if pair.gap == "unsupported"]
    assert unsupported == [(("fdm", "LMP-0001"), False), (("fdm", "LMP-0004"), False)]
    assert all(pair.gap is None for pair in expected.pairs if pair.check.startswith("fdm."))


def test_no_deferred_or_unsupported_pair_is_dispatched() -> None:
    expected = expected_set(CheckRegistry(), lamp_record(), lamp_flow())
    assert all(pair.gap is None for pair in expected.to_dispatch)
    assert sorted(pair.key for pair in expected.to_dispatch) == [
        ("mass_target", "LMP-0001"),
        ("mass_target", "LMP-0004"),
        ("outputs_present", "project"),
        ("readback", "LMP-0001"),
        ("readback", "LMP-0004"),
    ]


def test_only_pairs_a_list_names_and_the_registry_does_not_declare_inapplicable_are_dispatched() -> None:
    expected = expected_set(fdm_registry(), lamp_record(), build_list("readback"))
    assert sorted(pair.key for pair in expected.to_dispatch) == [
        ("outputs_present", "project"),
        ("readback", "LMP-0001"),
        ("readback", "LMP-0004"),
    ]
