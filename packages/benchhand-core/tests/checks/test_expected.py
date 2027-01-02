# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The expected set of a build over lamp-fdm: every applicable pair is expected, whatever ``[build]`` lists, and a
pair the list leaves out is marked excluded, and a deferred check is expected when the record makes it applicable or a
list names it (design-v8.7 §2 Expected set, §14 M3.2, C-01). Ports the cases of flow/test_expected.py that keep a
check expected when its list is empty, absent or short."""

from __future__ import annotations

from benchhand_contracts.models.project.assembly_schema import ProjectJointType, ProjectMount
from benchhand_contracts.models.project.interfaces_schema import ProjectInterface
from benchhand_contracts.models.project.part_schema import PartFile, PartSupply
from benchhand_core.checks.expected import CheckRegistry, ExpectedSet, Record, expected_set, names
from benchhand_core.checks.matching import match
from benchhand_core.flow.lists import shipped_lists
from benchhand_core.project.load import PART, judge
from checks_support import EXAMPLE_BUILD, build_list, fdm_registry, flow, lamp_flow, lamp_record
from pydantic import ConfigDict
from repo_support import CHECKOUT

SWEEP = [
    ("joint_sweep", "j-003/low"),
    ("joint_sweep", "j-003/high"),
    ("joint_sweep", "j-007"),
    ("joint_sweep", "j-008"),
    ("joint_sweep", "j-009"),
]
INTERFERENCE = [
    ("no_interference", pair)
    for pair in (
        "base+base-bushing",
        "base+upper-link",
        "base+head",
        "base+head-bushing",
        "base+head-insert",
        "base-bushing+upper-link",
        "base-bushing+head",
        "base-bushing+head-bushing",
        "base-bushing+head-insert",
        "upper-link+head",
        "upper-link+head-bushing",
        "upper-link+head-insert",
        "head+head-bushing",
        "head+head-insert",
        "head-bushing+head-insert",
    )
]
"""Each pair of the lamp's six placed occurrences, in scene order: no_interference is expected once per pair."""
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
    *INTERFERENCE,
    # features_present, as the lamp's interface ends name features (§2 Features).
    ("features_present", "project"),
    # Checks the design declares applicable to every build (§§2, 22): cad.document is a core check (M4.21).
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
    """lamp-fdm has no load case and no ``[drawing]`` table, so its listed ``fea.*`` and ``drawing.sheet`` pairs are
    declared inapplicable, not ``not_built``."""
    expected = expected_set(fdm_registry(), lamp_record(), lamp_flow())
    deferred = sorted(pair.key for pair in expected.pairs if pair.gap == "not_built")
    on_project = (
        "features_present",
        "save_checks",
        "build_checks",
        "requirements_met",
        "drift_accepted",
        "machine_resolved",
    )
    assert deferred == sorted([*SWEEP[:2], *INTERFERENCE, *((check, "project") for check in on_project)])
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


def fixed_only_record() -> Record:
    lamp = lamp_record()
    assert lamp.assembly is not None
    joints = {
        key: joint.model_copy(update={"type": ProjectJointType.fixed})
        for key, joint in (lamp.assembly.joint or {}).items()
    }
    return Record(lamp.parts, lamp.assembly.model_copy(update={"joint": joints}))


def test_an_assembly_with_only_fixed_joints_still_expects_each_one_declared_inapplicable() -> None:
    """Every joint of the record is expected, so a fixed-only assembly's kernel results are not unexpected and its
    report lists each fixed joint as not applicable (design-v8.7 §2, §6)."""
    expected = expected_set(fdm_registry(), fixed_only_record(), build_list("joint_sweep"))
    sweep = [
        (pair.key, pair.gap, pair.inapplicable) for pair in expected.pairs if pair.check == "joint_sweep"
    ]
    assert sweep == [
        (("joint_sweep", "j-003"), None, "joint.fixed"),
        (("joint_sweep", "j-007"), None, "joint.fixed"),
        (("joint_sweep", "j-008"), None, "joint.fixed"),
        (("joint_sweep", "j-009"), None, "joint.fixed"),
    ]


def mounted_record(*joints: str) -> Record:
    """The lamp's record with a ``mount`` on each of ``joints``, whatever their type."""
    lamp = lamp_record()
    assert lamp.assembly is not None
    table = {
        key: joint.model_copy(update={"mount": ProjectMount(point=[3.935, 0.0, 21.5])})
        if key in joints
        else joint
        for key, joint in (lamp.assembly.joint or {}).items()
    }
    return Record(lamp.parts, lamp.assembly.model_copy(update={"joint": table}))


def test_a_fixed_joint_that_declares_a_mount_expects_the_mount_check_on_its_id_and_no_other_joint_does() -> (
    None
):
    expected = expected_set(fdm_registry(), mounted_record("j-007"), build_list("mount"))
    assert [(pair.key, pair.gap, pair.excluded) for pair in expected.pairs if pair.check == "mount"] == [
        (("mount", "j-007"), "not_built", False)
    ]


def test_a_mount_a_list_leaves_out_is_still_expected_and_marked_excluded() -> None:
    expected = expected_set(fdm_registry(), mounted_record("j-007"), lamp_flow())
    assert [(pair.key, pair.excluded) for pair in expected.pairs if pair.check == "mount"] == [
        (("mount", "j-007"), True)
    ]


def test_a_mount_on_a_revolute_joint_is_the_save_check_s_and_gets_no_pair_of_its_own() -> None:
    expected = expected_set(fdm_registry(), mounted_record("j-003"), build_list("mount"))
    assert [pair.key for pair in expected.pairs if pair.check == "mount"] == [("mount", "project")]


def test_a_record_with_no_mount_expects_none_unless_a_list_names_the_check() -> None:
    bare = expected_set(fdm_registry(), lamp_record(), lamp_flow())
    assert [pair.key for pair in bare.pairs if pair.check == "mount"] == []
    listed = expected_set(fdm_registry(), lamp_record(), build_list("mount"))
    assert [(pair.key, pair.gap) for pair in listed.pairs if pair.check == "mount"] == [
        (("mount", "project"), "not_built")
    ]


class LaterPart(PartFile):
    """A part.toml with ``[drawing]`` and ``[[load_case]]``, both in the closed part contract."""

    model_config = ConfigDict(extra="allow")


LAMP_FDM_FEA = CHECKOUT / "tests" / "fixtures" / "lamp-fdm-fea"
BEAM_ROOT = CHECKOUT / "tests" / "fixtures" / "fea-beam"
SIDE = '\n[[load_case]]\nid = "side"\nfixed = ["fixed_end"]\nforces = [{ feature = "load_end", n = [0.0, 5.0, 0.0] }]\n'


def beam_record(extra: str = "", supply: PartSupply = PartSupply.make) -> Record:
    """fea-beam's one part through the production loader, with ``extra`` TOML added to its ``part.toml``, supplied as
    ``supply`` (set after loading: a bought part needs fields the beam doesn't have)."""
    text = (BEAM_ROOT / "parts/BEAM-0001/part.toml").read_text(encoding="utf-8") + extra
    loaded = judge("parts/BEAM-0001/part.toml", text, PART)
    assert loaded.model is not None, loaded.findings
    return Record({"BEAM-0001": loaded.model.model_copy(update={"supply": supply})}, None)


def fea(expected: ExpectedSet) -> list[tuple[str, str]]:
    return [pair.key for pair in expected.pairs if pair.check.startswith("fea.")]


def test_the_fea_beam_fixture_s_load_case_makes_strength_and_stiffness_expected_on_it() -> None:
    """The record's field name is read with getattr, so a rename in the contract would silently drop these pairs."""
    record = beam_record()
    assert [each.id for each in record.parts["BEAM-0001"].load_case or []] == ["tip"]

    expected = expected_set(CheckRegistry(), record, build_list())

    assert fea(expected) == [("fea.strength", "BEAM-0001/tip"), ("fea.stiffness", "BEAM-0001/tip")]
    assert [(pair.gap, pair.excluded) for pair in expected.pairs if pair.check.startswith("fea.")] == [
        ("not_built", True),
        ("not_built", True),
    ]


def test_the_lamp_s_load_case_makes_strength_and_stiffness_expected_on_the_base_plate_alone() -> None:
    """lamp-fdm-fea's one load case of LMP-0001 gives the two pairs on ``LMP-0001/head`` (M3.18). lamp-fdm has no load
    case: its flow list's ``fea.*`` names the two on the project alone, declared inapplicable with ``fea.no_load_case``."""
    record = lamp_record(LAMP_FDM_FEA)
    assert {pn: [each.id for each in part.load_case or []] for pn, part in record.parts.items()} == {
        "LMP-0001": ["head"],
        "LMP-0003": [],
        "LMP-0004": [],
        "LMP-0008": [],
        "LMP-0009": [],
        "LMP-0010": [],
    }

    expected = expected_set(fdm_registry(), record, lamp_flow())

    assert fea(expected) == [("fea.strength", "LMP-0001/head"), ("fea.stiffness", "LMP-0001/head")]
    assert fea(expected_set(fdm_registry(), lamp_record(), lamp_flow())) == [
        ("fea.strength", "project"),
        ("fea.stiffness", "project"),
    ]


def test_a_part_with_two_load_cases_expands_to_four_expected_pairs() -> None:
    expected = expected_set(CheckRegistry(), beam_record(SIDE), build_list("fea.*"))

    assert fea(expected) == [
        ("fea.strength", "BEAM-0001/tip"),
        ("fea.strength", "BEAM-0001/side"),
        ("fea.stiffness", "BEAM-0001/tip"),
        ("fea.stiffness", "BEAM-0001/side"),
    ]
    assert not any(pair.excluded for pair in expected.pairs if pair.check.startswith("fea."))


def test_a_load_case_id_a_part_repeats_is_one_ambiguous_pair_per_check_beside_the_distinct_case() -> None:
    """``tip`` twice and ``side`` once: the shared ``BEAM-0001/tip`` can't be told apart, so it takes no result."""
    twice = SIDE.replace('"side"', '"tip"').replace("5.0", "-7.0")
    expected = expected_set(CheckRegistry(), beam_record(SIDE + twice), build_list("fea.*"))

    assert [(pair.key, pair.gap) for pair in expected.pairs if pair.check.startswith("fea.")] == [
        (("fea.strength", "BEAM-0001/tip"), "ambiguous"),
        (("fea.strength", "BEAM-0001/side"), "not_built"),
        (("fea.stiffness", "BEAM-0001/tip"), "ambiguous"),
        (("fea.stiffness", "BEAM-0001/side"), "not_built"),
    ]


def test_a_part_the_build_doesn_t_make_expects_no_fea_pair_for_its_load_case() -> None:
    expected = expected_set(CheckRegistry(), beam_record(supply=PartSupply.buy), build_list())

    assert fea(expected) == []


def test_a_list_naming_fea_on_a_record_with_no_load_case_declares_each_inapplicable_on_the_project() -> None:
    """FEA is per load case (design-v8.7 §2, §6), so a project none of whose made parts declares one has nothing to
    analyse: the pair a list adds is declared inapplicable with ``fea.no_load_case``, never dispatched, and reads
    ``not_applicable``, also in a build that ran FEA, never ``check.not_run``. Unlisted, it has no pair at all."""
    lamp = lamp_record()

    expected = expected_set(fdm_registry(), lamp, build_list("fea.*"))

    assert [
        (pair.key, pair.inapplicable, pair.gap) for pair in expected.pairs if pair.check.startswith("fea.")
    ] == [
        (("fea.strength", "project"), "fea.no_load_case", None),
        (("fea.stiffness", "project"), "fea.no_load_case", None),
    ]
    assert fea(ExpectedSet(expected.to_dispatch)) == []
    ran = expected.built("fea.strength").built("fea.stiffness")
    assert [
        (each.check, each.status.value, each.reason)
        for each in match(ran, []).results
        if each.check.startswith("fea.")
    ] == [
        ("fea.strength", "not_applicable", "fea.no_load_case"),
        ("fea.stiffness", "not_applicable", "fea.no_load_case"),
    ]
    assert fea(expected_set(fdm_registry(), lamp, build_list())) == []


def test_a_made_part_with_a_drawing_table_makes_drawing_sheet_applicable_on_it_and_no_fea_pair() -> None:
    lamp = lamp_record()
    drawn = LaterPart.model_validate(
        {**lamp.parts["LMP-0001"].model_dump(by_alias=True, exclude_none=True), "drawing": {"type": "detail"}}
    )
    found = keys(
        expected_set(fdm_registry(), Record({**lamp.parts, "LMP-0001": drawn}, lamp.assembly), build_list())
    )
    assert [key for key in found if key[0] == "drawing.sheet"] == [("drawing.sheet", "LMP-0001")]
    assert [key for key in found if key[0].startswith("fea.")] == []


def test_a_list_naming_drawing_sheet_on_a_record_with_no_drawing_table_declares_it_inapplicable_on_the_project() -> (
    None
):
    """A sheet is drawn per made part with a ``[drawing]`` table (design-v8.7 §10), so a record with none has no sheet
    to draw: the pair a list adds is declared inapplicable with ``drawing.no_sheet`` and reads ``not_applicable``,
    never ``check.not_built``, which a release would ask to waive (M4.R, on the owner's gate-test record)."""
    lamp = lamp_record()

    expected = expected_set(fdm_registry(), lamp, build_list("drawing.sheet"))

    assert [
        (pair.key, pair.inapplicable, pair.gap) for pair in expected.pairs if pair.check == "drawing.sheet"
    ] == [(("drawing.sheet", "project"), "drawing.no_sheet", None)]
    assert [pair.key for pair in expected.to_dispatch if pair.check == "drawing.sheet"] == []
    assert [
        (each.status.value, each.reason)
        for each in match(expected, []).results
        if each.check == "drawing.sheet"
    ] == [("not_applicable", "drawing.no_sheet")]


def _with_fit(designation: str) -> Record:
    """The lamp whose head seat's fit, IF-003, states ``designation``: the hole is the head's seat, end a."""
    lamp = lamp_record()
    interface = {
        "kind": "fit",
        "a": {"occ": "head", "feature": "seat"},
        "b": {"occ": "head-bushing", "feature": "knurl"},
    }
    stated = ProjectInterface.model_validate({**interface, "fit": {"hole": "a", "designation": designation}})
    return Record(lamp.parts, lamp.assembly, {"IF-003": stated})


def test_a_made_part_whose_fit_states_a_class_and_that_has_no_drawing_table_reads_its_sheet_missing() -> None:
    """bhn-fy1tc: no part asked for a sheet and nothing flagged it, though its fit's class reaches a maker only on
    one. The pair is on the part, is never dispatched, and reads ``unknown`` with ``drawing.sheet_missing``, which the
    release's ``build_checks`` lists to waive."""
    expected = expected_set(fdm_registry(), _with_fit("H7/g6"), build_list("drawing.sheet"))

    sheets = [pair for pair in expected.pairs if pair.check == "drawing.sheet"]
    assert [(pair.subject, pair.gap, pair.inapplicable) for pair in sheets] == [
        ("LMP-0004", "no_sheet", None)
    ]
    assert [pair for pair in expected.to_dispatch if pair.check == "drawing.sheet"] == []
    (found,) = [each for each in match(expected, []).results if each.check == "drawing.sheet"]
    assert (found.status.value, found.reason) == ("unknown", "drawing.sheet_missing")
    assert "LMP-0004" in found.message


def test_a_fit_that_states_no_class_or_limits_asks_for_no_sheet() -> None:
    """The owner's gate record (M4.R) states no class or limits, so it still asks for no sheet and no waiver."""
    expected = expected_set(fdm_registry(), _with_fit("press"), build_list("drawing.sheet"))

    assert [
        (pair.subject, pair.inapplicable) for pair in expected.pairs if pair.check == "drawing.sheet"
    ] == [("project", "drawing.no_sheet")]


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
        ("cad.document", "project"),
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


def test_the_lists_an_init_writes_leave_no_applicable_check_of_the_lamp_excluded() -> None:
    """Bead bhn-uapln: a project with no flow.toml has every applicable check ``check.excluded``, outputs_present
    among them, so its build is never attached. The shipped lists that ``project.open(init=true)`` writes name every
    check the registry expects of the lamp, so none is excluded and outputs_present is dispatched."""
    without = expected_set(fdm_registry(), lamp_record(), None)
    shipped = expected_set(fdm_registry(), lamp_record(), flow(shipped_lists().decode()))

    assert ("outputs_present", "project") in {pair.key for pair in without.pairs if pair.excluded}
    assert [pair.key for pair in shipped.pairs if pair.excluded] == []
    assert ("outputs_present", "project") in {pair.key for pair in shipped.to_dispatch}
