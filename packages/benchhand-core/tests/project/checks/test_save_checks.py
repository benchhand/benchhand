# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The save checks over loaded projects, with no save (design-v8.7 §14, M2.7): ``schema``, ``references`` and
``assembly_lint`` each give one result whose status is the worst of its findings. Each case edits a copy of the
lamp-fdm fixture and runs the checks through ``check_project``, the path a save takes."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from benchhand_core.project.load import load_part
from repo_support import CHECKOUT

from .support import LMP_0010, append, edit, findings, lamp, orderable_lamp, save_checks, unsourced_lamp

REQUIREMENTS = "requirements.toml"


def test_the_lamp_with_an_orderable_insert_passes_all_three_checks(tmp_path: Path) -> None:
    results = save_checks(orderable_lamp(tmp_path))
    assert {name: (each.status.value, each.reason) for name, each in results.items()} == {
        "schema": ("pass", None),
        "references": ("pass", None),
        "assembly_lint": ("pass", None),
    }


def test_a_result_is_a_save_result_of_the_project(tmp_path: Path) -> None:
    result = save_checks(orderable_lamp(tmp_path))["schema"]
    assert (result.milestone.value, result.check, result.subject) == ("save", "schema", "project")


def test_a_bad_material_records_references_fail_and_the_save_checks_still_run(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "parts/LMP-0004/part.toml", 'material = "petg"', 'material = "unobtainium"')
    results = save_checks(root)
    assert (results["references"].status.value, results["references"].reason) == (
        "fail",
        "part.material_unknown",
    )
    assert findings(results["references"]) == [("fail", "part.material_unknown", "LMP-0004")]
    assert results["schema"].status.value == "pass"


def test_a_part_bound_to_an_input_that_build_inputs_lacks_is_references_fail(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "parts/LMP-0001/part.toml", 'font_path = "font"', 'font_path = "typeface"')
    assert findings(save_checks(root)["references"]) == [("fail", "part.input_unknown", "LMP-0001")]


def test_a_binding_is_judged_against_an_empty_map_when_benchhand_toml_omits_build_inputs(
    tmp_path: Path,
) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "benchhand.toml", '[build.inputs]\nfont = "assets/fonts/base-engraving.ttf"\n', "")
    results = save_checks(root)
    assert results["schema"].status.value == "pass"
    assert findings(results["references"]) == [("fail", "part.input_unknown", "LMP-0001")]


IF_005_END = 'b = { occ = "head-insert", feature = "knurl" }'


def test_an_interface_end_on_an_unknown_pn_is_references_fail(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "interfaces.toml", IF_005_END, 'b = { occ = "LMP-9999", feature = "knurl" }')
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("fail", "interface.end_unknown")
    assert findings(result) == [("fail", "interface.end_unknown", "IF-005")]
    assert result.report is not None and result.report["findings"][0]["pointer"] == "/IF-005/b/occ"


def test_an_interface_end_on_an_occurrence_that_places_a_subassembly_names_no_part(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(root, "assembly.toml", '\n[occurrence.arm]\nsub = "arm_sub"\n')
    edit(root, "interfaces.toml", IF_005_END, 'b = { occ = "arm", feature = "knurl" }')
    assert findings(save_checks(root)["references"]) == [("fail", "interface.end_unknown", "IF-005")]


def test_an_occurrence_of_an_unknown_pn_or_in_an_unknown_subassembly_is_references_fail(
    tmp_path: Path,
) -> None:
    root = orderable_lamp(tmp_path)
    append(root, "assembly.toml", '\n[occurrence.spare]\npn = "LMP-9999"\nparent = "nowhere"\n')
    assert findings(save_checks(root)["references"]) == [
        ("fail", "assembly.reference_unknown", "spare"),
        ("fail", "assembly.reference_unknown", "spare"),
    ]


def test_a_file_that_breaks_its_contract_is_schema_fail_and_references_does_not_pass_over_it(
    tmp_path: Path,
) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "parts/LMP-0004/part.toml", 'supply = "make"', 'supply = "borrow"')
    results = save_checks(root)
    assert (results["schema"].status.value, results["schema"].reason) == ("fail", "record.schema")
    assert findings(results["references"]) == [
        ("unknown", "references.input_invalid", "parts/LMP-0004/part.toml")
    ]
    assert results["references"].status.value == "unknown"


# --- requirement bindings --------------------------------------------------------------------------------


def bind(root: Path, requirement: str, lines: str) -> None:
    edit(root, REQUIREMENTS, f"[{requirement}]\n", f"[{requirement}]\n{lines}")


def test_readback_in_the_verified_by_of_a_load_requirement_is_a_check_mismatch(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    bind(
        root,
        "REQ-004",
        'quantity = "safety_factor"\nlimit = { min = 2, unit = "dimensionless" }\n'
        'verified_by = [{ check = "readback", subject = "LMP-0004" }]\n',
    )
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("fail", "requirement.check_mismatch")
    assert findings(result) == [("fail", "requirement.check_mismatch", "REQ-004")]


def test_a_check_that_establishes_the_quantity_is_no_mismatch(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(
        root,
        REQUIREMENTS,
        '\n[REQ-101]\ntext = "The head weighs at most 50 g"\npriority = "must"\nquantity = "mass"\n'
        'limit = { max = 50, unit = "g" }\nverified_by = [{ check = "mass_target", subject = "LMP-0004" }]\n',
    )
    assert save_checks(root)["references"].status.value == "pass"


def test_a_pair_whose_check_has_no_declared_quantity_is_unknown_never_a_pass(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    bind(
        root,
        "REQ-004",
        'quantity = "safety_factor"\nverified_by = [{ check = "fdm.enclosure", subject = "LMP-0004" }]\n',
    )
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("unknown", "requirement.check_unknown")


def test_a_pair_whose_check_has_no_declared_quantity_is_unknown_when_the_requirement_has_no_quantity(
    tmp_path: Path,
) -> None:
    root = orderable_lamp(tmp_path)
    bind(root, "REQ-004", 'verified_by = [{ check = "fdm.enclosure", subject = "LMP-0004" }]\n')
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("unknown", "requirement.check_unknown")
    assert findings(result) == [("unknown", "requirement.check_unknown", "REQ-004")]


@pytest.mark.parametrize("check", ["topopt", "topopt.density"])
def test_a_verified_by_entry_naming_topopt_gives_references_fail(tmp_path: Path, check: str) -> None:
    """A topology field is a suggestion to model from, never a check (design-v8.7 §6; M3.22): a requirement verified
    by it fails the references check, with or without a quantity, where another undeclared check is unknown."""
    root = orderable_lamp(tmp_path)
    bind(
        root,
        "REQ-004",
        f'quantity = "safety_factor"\nlimit = {{ min = 2, unit = "dimensionless" }}\n'
        f'verified_by = [{{ check = "{check}", subject = "LMP-0004" }}]\n',
    )
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("fail", "requirement.field_not_check")
    assert findings(result) == [("fail", "requirement.field_not_check", "REQ-004")]


@pytest.mark.parametrize(
    "quantity", ['quantity = "safety_factor"\nlimit = { min = 2, unit = "dimensionless" }\n', ""]
)
def test_a_verified_by_entry_naming_the_infill_suggestion_gives_references_fail(
    tmp_path: Path, quantity: str
) -> None:
    """The infill suggestion is a hint for the person who slices (design-v8.8 M6.5c), never a check: a requirement
    verified by it fails the references check, with or without a quantity, where another undeclared check is
    unknown."""
    root = orderable_lamp(tmp_path)
    bind(
        root,
        "REQ-004",
        f'{quantity}verified_by = [{{ check = "fdm.infill_suggestion", subject = "LMP-0004" }}]\n',
    )
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("fail", "requirement.suggestion_not_check")
    assert findings(result) == [("fail", "requirement.suggestion_not_check", "REQ-004")]


def test_a_declared_check_on_a_requirement_with_no_quantity_is_no_mismatch(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    bind(root, "REQ-004", 'verified_by = [{ check = "readback", subject = "LMP-0004" }]\n')
    assert save_checks(root)["references"].status.value == "pass"


MASS_UNBOUND = '\n[REQ-101]\ntext = "The head is light"\npriority = "must"\nquantity = "mass"\n'
MASS = MASS_UNBOUND + 'verified_by = [{ check = "mass_target", subject = "LMP-0004" }]\n'
"""A mass requirement bound to the check that measures it, so no ``requirement.unbound`` warning joins its own."""


def test_a_mass_requirement_without_a_limit_is_references_warn_no_limit(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(root, REQUIREMENTS, MASS)
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("warn", "requirement.no_limit")
    assert findings(result) == [("warn", "requirement.no_limit", "REQ-101")]


def test_a_mass_limit_in_millimetres_is_references_fail_unit_mismatch(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(root, REQUIREMENTS, MASS + 'limit = { max = 50, unit = "mm" }\n')
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("fail", "requirement.unit_mismatch")


def test_a_mass_limit_in_kilograms_has_the_dimension_of_mass(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(root, REQUIREMENTS, MASS + 'limit = { max = 0.05, unit = "kg" }\n')
    assert save_checks(root)["references"].status.value == "pass"


ONE_SIDED = (
    MASS_UNBOUND
    + 'limit = { min = 40, unit = "g" }\nverified_by = [{ check = "mass_target", subject = "LMP-0004" }]\n'
)


def test_a_min_limit_on_the_mass_of_an_fdm_part_at_25_percent_infill_is_one_sided(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(
        root,
        "parts/LMP-0004/part.toml",
        'orientation = "as-modelled"',
        'orientation = "as-modelled"\ninfill_pct = 25',
    )
    append(root, REQUIREMENTS, ONE_SIDED)
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("warn", "requirement.bound_one_sided")
    assert findings(result) == [("warn", "requirement.bound_one_sided", "REQ-101")]


def test_a_min_limit_on_the_mass_of_a_solid_fdm_part_is_not_one_sided(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(
        root,
        "parts/LMP-0004/part.toml",
        'orientation = "as-modelled"',
        'orientation = "as-modelled"\ninfill_pct = 100',
    )
    append(root, REQUIREMENTS, ONE_SIDED)
    assert save_checks(root)["references"].status.value == "pass"


# --- sourcing that is not settled yet [C-10] -------------------------------------------------------------


def test_the_lamp_as_the_fixture_holds_it_is_references_unknown_naming_lmp_0010_and_the_reason(
    tmp_path: Path,
) -> None:
    results = save_checks(lamp(tmp_path))
    result = results["references"]
    assert (result.status.value, result.reason) == ("unknown", "part.sourcing_unresolved")
    assert findings(result) == [("unknown", "part.sourcing_unresolved", "LMP-0010")]
    assert "LMP-0010" in result.message and "no catalogue M10x1 heat-set insert found" in result.message
    assert results["schema"].status.value == "pass"


def test_the_same_part_without_the_sourcing_field_gives_sourcing_missing(tmp_path: Path) -> None:
    result = save_checks(unsourced_lamp(tmp_path))["references"]
    assert result.status.value == "fail"
    assert findings(result) == [
        ("fail", "part.designation_ineligible", "LMP-0010"),
        ("fail", "part.sourcing_missing", "LMP-0010"),
    ]


TO_DRAWING = 'sourcing = { status = "to_drawing" }\n'


def test_a_to_drawing_part_without_a_drawing_table_is_sourcing_unresolved(tmp_path: Path) -> None:
    root = unsourced_lamp(tmp_path)
    edit(root, LMP_0010, 'finish = "Cleaned"\n', 'finish = "Cleaned"\n' + TO_DRAWING)
    assert findings(save_checks(root)["references"]) == [("unknown", "part.sourcing_unresolved", "LMP-0010")]


def test_a_to_drawing_part_with_a_drawing_table_counts_as_sourced(tmp_path: Path) -> None:
    root = unsourced_lamp(tmp_path)
    edit(root, LMP_0010, 'finish = "Cleaned"\n', 'finish = "Cleaned"\n' + TO_DRAWING)
    append(root, LMP_0010, '\n[drawing]\ntype = "detail"\n')
    results = save_checks(root)
    assert results["schema"].status.value == "pass"
    assert results["references"].status.value == "pass"


# --- fits [C-20], customer-furnished equipment [Q3 (c)] and mount [O28] ----------------------------------

IF_001 = 'b = { occ = "base-bushing", feature = "knurl" }\n'
FIT = (
    'fit = { hole = "a", designation = "H7/p6", limits = { a = { size_mm = 8.0, lower_mm = 0.0, upper_mm = 0.015 },'
    " b = { size_mm = 8.0, lower_mm = 0.019, upper_mm = 0.028 } } }\n"
)


def test_an_interface_takes_a_hole_and_typed_limits(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "interfaces.toml", IF_001, IF_001 + FIT)
    assert save_checks(root)["schema"].status.value == "pass"


def test_a_hole_that_names_neither_end_fails_schema(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "interfaces.toml", IF_001, IF_001 + FIT.replace('hole = "a"', 'hole = "c"'))
    result = save_checks(root)["schema"]
    assert (result.status.value, result.reason) == ("fail", "record.schema")
    [(status, code, _)] = findings(result)[:1]
    assert (status, code) == ("fail", "record.schema")
    assert (result.report or {})["findings"][0]["pointer"] == "/IF-001/fit/hole"


FURNISHED = (
    '\n[furnished]\ndescription = "The customer\'s desk"\n'
    'ranges = [{ dimension = "edge_thickness", min = 18.0, max = 40.0, unit = "mm", basis = "customer drawing 7" }]\n'
)


def test_the_furnished_ranges_of_an_existing_part_load(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(root, "parts/LMP-0003/part.toml", FURNISHED)
    assert save_checks(root)["schema"].status.value == "pass"
    furnished = load_part(root, "LMP-0003").model.furnished  # type: ignore[union-attr]
    assert furnished is not None and furnished.ranges is not None
    assert [(each.dimension, each.min, each.max, each.basis) for each in furnished.ranges] == [
        ("edge_thickness", 18.0, 40.0, "customer drawing 7")
    ]


def test_a_furnished_range_without_a_basis_fails_schema(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(root, "parts/LMP-0003/part.toml", FURNISHED.replace(', basis = "customer drawing 7"', ""))
    result = save_checks(root)["schema"]
    assert result.status.value == "fail"
    [first] = (result.report or {})["findings"]
    assert (first["code"], first["path"], first["pointer"]) == (
        "record.schema",
        "parts/LMP-0003/part.toml",
        "/furnished/ranges/0",
    )


MOUNT_ON_REVOLUTE = 'child = "head"\n'


def test_a_mount_on_a_revolute_joint_is_joint_mount_not_fixed(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "assembly.toml", MOUNT_ON_REVOLUTE, MOUNT_ON_REVOLUTE + "mount = { point = [0, 0, 0] }\n")
    result = save_checks(root)["schema"]
    assert (result.status.value, result.reason) == ("fail", "joint.mount_not_fixed")
    assert findings(result) == [("fail", "joint.mount_not_fixed", "j-003")]


def test_a_mount_without_a_point_is_joint_mount_point_missing(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "assembly.toml", 'child = "base-bushing"\n', 'child = "base-bushing"\nmount = {}\n')
    assert findings(save_checks(root)["schema"]) == [("fail", "joint.mount_point_missing", "j-007")]


def test_a_mount_with_a_point_on_a_fixed_joint_passes(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(
        root,
        "assembly.toml",
        'child = "base-bushing"\n',
        'child = "base-bushing"\nmount = { point = [0, 0, 40] }\n',
    )
    assert save_checks(root)["schema"].status.value == "pass"


# --- the analysis record: fea-beam (design-v8.7 §6 Static analysis, §14 M3.13) ---------------------------


BEAM = CHECKOUT / "tests" / "fixtures" / "fea-beam"
BEAM_PART = "parts/BEAM-0001/part.toml"
STRENGTH = (
    '\n[REQ-002]\ntext = "The beam holds with a margin of 2."\npriority = "must"\nquantity = "safety_factor"\n'
    'verified_by = [{ check = "fea.strength", subject = "BEAM-0001/tip" }]\n'
)


def beam(tmp_path: Path) -> Path:
    root = tmp_path / "beam"
    shutil.copytree(BEAM, root)
    return root


def test_fea_beam_passes_all_three_checks_with_its_displacement_requirement_bound_to_fea_stiffness(
    tmp_path: Path,
) -> None:
    results = save_checks(beam(tmp_path))

    assert {name: (each.status.value, each.reason) for name, each in results.items()} == {
        "schema": ("pass", None),
        "references": ("pass", None),
        "assembly_lint": ("pass", None),
    }


def test_a_safety_factor_requirement_bound_to_fea_strength_with_a_dimensionless_limit_passes(
    tmp_path: Path,
) -> None:
    root = beam(tmp_path)
    append(root, REQUIREMENTS, STRENGTH + 'limit = { min = 2, unit = "dimensionless" }\n')

    assert save_checks(root)["references"].status.value == "pass"


def test_a_safety_factor_limit_in_millimetres_is_references_fail_unit_mismatch(tmp_path: Path) -> None:
    root = beam(tmp_path)
    append(root, REQUIREMENTS, STRENGTH + 'limit = { min = 2, unit = "mm" }\n')

    result = save_checks(root)["references"]

    assert (result.status.value, result.reason) == ("fail", "requirement.unit_mismatch")
    assert findings(result) == [("fail", "requirement.unit_mismatch", "REQ-002")]


def test_a_displacement_limit_in_grams_is_references_fail_unit_mismatch(tmp_path: Path) -> None:
    root = beam(tmp_path)
    edit(root, REQUIREMENTS, 'limit = { max = 5, unit = "mm" }', 'limit = { max = 5, unit = "g" }')

    result = save_checks(root)["references"]

    assert (result.status.value, result.reason) == ("fail", "requirement.unit_mismatch")
    assert findings(result) == [("fail", "requirement.unit_mismatch", "REQ-001")]


def test_a_safety_factor_bound_to_fea_stiffness_is_a_check_mismatch(tmp_path: Path) -> None:
    root = beam(tmp_path)
    stiffness = STRENGTH.replace("fea.strength", "fea.stiffness")
    append(root, REQUIREMENTS, stiffness + 'limit = { min = 2, unit = "dimensionless" }\n')

    result = save_checks(root)["references"]

    assert (result.status.value, result.reason) == ("fail", "requirement.check_mismatch")
    assert findings(result) == [("fail", "requirement.check_mismatch", "REQ-002")]


SIDE = '\n[[load_case]]\nid = "{}"\nfixed = ["fixed_end"]\nforces = [{{ feature = "load_end", n = [0.0, 5.0, 0.0] }}]\n'


def test_two_load_cases_of_one_part_with_different_ids_pass_the_schema_check(tmp_path: Path) -> None:
    root = beam(tmp_path)
    append(root, BEAM_PART, SIDE.format("side"))

    assert save_checks(root)["schema"].status.value == "pass"


def test_a_load_case_id_a_part_holds_twice_is_schema_fail_at_the_repeat(tmp_path: Path) -> None:
    root = beam(tmp_path)
    append(root, BEAM_PART, SIDE.format("side") + SIDE.format("tip") + SIDE.format("side"))

    result = save_checks(root)["schema"]

    assert (result.status.value, result.reason) == ("fail", "part.load_case_duplicate")
    assert result.report is not None
    assert [
        (each["code"], each["path"], each["pointer"], each["subject"]) for each in result.report["findings"]
    ] == [
        ("part.load_case_duplicate", BEAM_PART, "/load_case/2/id", "BEAM-0001"),
        ("part.load_case_duplicate", BEAM_PART, "/load_case/3/id", "BEAM-0001"),
    ]


def test_a_part_with_more_than_64_load_cases_is_schema_fail_at_its_load_case_array(tmp_path: Path) -> None:
    """Each load case is a solve and two expected pairs, so the part contract bounds them."""
    root = beam(tmp_path)
    append(root, BEAM_PART, "".join(SIDE.format(f"case{index}") for index in range(64)))

    result = save_checks(root)["schema"]

    assert (result.status.value, result.reason) == ("fail", "record.schema")
    assert result.report is not None
    assert [(each["path"], each["pointer"]) for each in result.report["findings"]] == [
        (BEAM_PART, "/load_case")
    ]


def test_a_milestone_list_of_more_than_256_checks_is_schema_fail_at_the_list(tmp_path: Path) -> None:
    """The expected set reads a milestone's list for every check it plans, so the flow contract bounds it."""
    root = beam(tmp_path)
    listed = ", ".join(f'"fdm.check{index}"' for index in range(257))
    edit(root, "flow.toml", 'checks = ["schema", "references", "assembly_lint"]', f"checks = [{listed}]")

    result = save_checks(root)["schema"]

    assert (result.status.value, result.reason) == ("fail", "record.schema")
    assert result.report is not None
    assert [(each["path"], each["pointer"]) for each in result.report["findings"]] == [
        ("flow.toml", "/save/checks")
    ]


# --- travel bindings (design-v8.7 §2 Requirements, §6 Motion sweeps; M3.12) ---------------------------------

HEAD_TILT = '\n[REQ-101]\ntext = "The head tilts"\npriority = "must"\nquantity = "travel"\n'
BOTH_SIDES = 'verified_by = [{ check = "joint_sweep", subject = "j-003/low" }, { check = "joint_sweep", subject = "j-003/high" }]\n'


def test_a_travel_in_degrees_verified_on_both_sides_of_a_revolute_joint_passes_the_references_check(
    tmp_path: Path,
) -> None:
    root = orderable_lamp(tmp_path)
    append(root, REQUIREMENTS, HEAD_TILT + 'limit = { min = 45, unit = "deg" }\n' + BOTH_SIDES)
    assert save_checks(root)["references"].status.value == "pass"


def test_a_travel_in_radians_has_the_dimension_of_a_revolute_joint_s_travel(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(root, REQUIREMENTS, HEAD_TILT + 'limit = { min = 0.75, unit = "rad" }\n' + BOTH_SIDES)
    assert save_checks(root)["references"].status.value == "pass"


def test_a_travel_limit_in_millimetres_on_a_revolute_joint_is_a_unit_mismatch(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(root, REQUIREMENTS, HEAD_TILT + 'limit = { min = 45, unit = "mm" }\n' + BOTH_SIDES)
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("fail", "requirement.unit_mismatch")
    assert findings(result) == [("fail", "requirement.unit_mismatch", "REQ-101")]


def test_a_travel_limit_in_degrees_on_a_prismatic_joint_is_a_unit_mismatch(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "assembly.toml", '[joint.j-003]\ntype = "revolute"', '[joint.j-003]\ntype = "prismatic"')
    append(root, REQUIREMENTS, HEAD_TILT + 'limit = { min = 45, unit = "deg" }\n' + BOTH_SIDES)
    assert findings(save_checks(root)["references"]) == [("fail", "requirement.unit_mismatch", "REQ-101")]


def test_a_travel_limit_in_millimetres_on_a_prismatic_joint_passes_the_references_check(
    tmp_path: Path,
) -> None:
    root = orderable_lamp(tmp_path)
    edit(root, "assembly.toml", '[joint.j-003]\ntype = "revolute"', '[joint.j-003]\ntype = "prismatic"')
    append(root, REQUIREMENTS, HEAD_TILT + 'limit = { min = 45, unit = "mm" }\n' + BOTH_SIDES)
    assert save_checks(root)["references"].status.value == "pass"


@pytest.mark.parametrize("subject", ["j-003", "j-003/typo", "j-003/high/extra", "j-003/", "/low"])
def test_a_subject_that_is_no_side_of_a_joint_drives_no_travel_dimension(
    tmp_path: Path, subject: str
) -> None:
    """Only ``<joint>/<low|high>`` is a side the sweep expects. j-003 is revolute, and a limit in mm can't bound it,
    but a binding that names no side of it is not judged against its type."""
    root = orderable_lamp(tmp_path)
    binding = f'verified_by = [{{ check = "joint_sweep", subject = "{subject}" }}]\n'
    append(root, REQUIREMENTS, HEAD_TILT + 'limit = { min = 45, unit = "mm" }\n' + binding)
    assert "requirement.unit_mismatch" not in [
        code for _, code, _ in findings(save_checks(root)["references"])
    ]


def test_a_travel_limit_that_no_joint_type_can_bound_is_a_unit_mismatch(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(root, REQUIREMENTS, HEAD_TILT + 'limit = { min = 45, unit = "g" }\n' + BOTH_SIDES)
    assert findings(save_checks(root)["references"]) == [("fail", "requirement.unit_mismatch", "REQ-101")]


def test_a_travel_bound_to_no_interference_is_a_check_mismatch(tmp_path: Path) -> None:
    root = orderable_lamp(tmp_path)
    append(
        root,
        REQUIREMENTS,
        HEAD_TILT + 'limit = { min = 45, unit = "deg" }\n'
        'verified_by = [{ check = "no_interference", subject = "head+upper-link" }]\n',
    )
    result = save_checks(root)["references"]
    assert (result.status.value, result.reason) == ("fail", "requirement.check_mismatch")
    assert findings(result) == [("fail", "requirement.check_mismatch", "REQ-101")]


# --- motion cases (design-v8.8 M6.9a; O29 (c)) -----------------------------------------------------------------


HOLD = CHECKOUT / "tests" / "fixtures" / "hinge-hold"
FRICTION = 'friction_nm = { value = 0.2, source = "torque gauge on the printed hinge" }'


def hinge_hold(tmp_path: Path) -> Path:
    root = tmp_path / "hinge-hold"
    shutil.copytree(HOLD, root)
    return root


def test_hinge_hold_passes_all_three_checks_with_its_drift_requirement_bound_to_motion_hold(
    tmp_path: Path,
) -> None:
    results = save_checks(hinge_hold(tmp_path))

    assert {name: (each.status.value, each.reason) for name, each in results.items()} == {
        "schema": ("pass", None),
        "references": ("pass", None),
        "assembly_lint": ("pass", None),
    }


@pytest.mark.parametrize(
    ("figure", "pointer"),
    [
        ("friction_nm = { value = 0.2 }", "/motion_case/0/joint/j-001/friction_nm"),
        ('friction_nm = { value = 0.2, source = " " }', "/motion_case/0/joint/j-001/friction_nm/source"),
    ],
    ids=["omitted", "blank"],
)
def test_a_friction_figure_without_its_source_is_schema_fail_at_the_figure(
    tmp_path: Path, figure: str, pointer: str
) -> None:
    root = hinge_hold(tmp_path)
    edit(root, "assembly.toml", FRICTION, figure)

    result = save_checks(root)["schema"]

    assert (result.status.value, result.reason) == ("fail", "record.schema")
    assert result.report is not None
    assert [(each["path"], each["pointer"]) for each in result.report["findings"]] == [
        ("assembly.toml", pointer)
    ]


MOVING = "parts/HSW-0002/part.toml"
MODEL = 'model = "model.py"\n'


def test_a_part_that_declares_its_mass_with_a_source_passes_the_save_checks(tmp_path: Path) -> None:
    """M6.9c (bhn-9ga8a): a part's declared mass, a mass quantity and its source, is part of the record."""
    root = hinge_hold(tmp_path)
    edit(root, MOVING, MODEL, MODEL + 'mass = { value = { value = 4.2, units = "g" }, source = "weighed" }\n')

    results = save_checks(root)

    assert {name: each.status.value for name, each in results.items()} == {
        "schema": "pass",
        "references": "pass",
        "assembly_lint": "pass",
    }


@pytest.mark.parametrize(
    ("figure", "pointer"),
    [
        ('mass = { value = { value = 4.2, units = "g" } }', "/mass"),
        ('mass = { value = { value = 4.2, units = "g" }, source = " " }', "/mass/source"),
        ('mass = { value = { value = 4.2, units = "mm" }, source = "weighed" }', "/mass/value"),
    ],
    ids=["no-source", "blank-source", "not-a-mass"],
)
def test_a_declared_mass_without_its_source_or_of_no_mass_is_schema_fail_at_the_mass(
    tmp_path: Path, figure: str, pointer: str
) -> None:
    root = hinge_hold(tmp_path)
    edit(root, MOVING, MODEL, f"{MODEL}{figure}\n")

    result = save_checks(root)["schema"]

    assert (result.status.value, result.reason) == ("fail", "record.schema")
    assert result.report is not None
    assert [(each["path"], each["pointer"]) for each in result.report["findings"]] == [(MOVING, pointer)]


DURATION = 'duration = { value = 1, units = "s" }'
PAYLOAD_MASS = 'mass = { value = 50, units = "g" }'
DURATION_VALUE = "/motion_case/0/duration/value"


@pytest.mark.parametrize(
    ("old", "new", "pointers"),
    [
        (DURATION, 'duration = { value = 60, units = "min" }', None),
        (DURATION, 'duration = { value = 61, units = "min" }', {DURATION_VALUE}),
        (DURATION, 'duration = { value = 3600.5, units = "s" }', {DURATION_VALUE}),
        (DURATION, 'duration = { value = 0, units = "s" }', {DURATION_VALUE}),
        (DURATION, 'duration = { lower = 1, upper = 2, units = "s" }', {"/motion_case/0/duration"}),
        (
            DURATION,
            'duration = { value = 1, units = "mm" }',
            {"/motion_case/0/duration", "/motion_case/0/duration/units"},
        ),
        (PAYLOAD_MASS, 'mass = { value = 0.05, units = "kg" }', None),
        (PAYLOAD_MASS, 'mass = { value = 0, units = "g" }', {"/motion_case/0/payload/0/mass/value"}),
        (PAYLOAD_MASS, 'mass = { value = 50, units = "N" }', {"/motion_case/0/payload/0/mass"}),
        (PAYLOAD_MASS, 'mass = { lower = 40, upper = 60, units = "g" }', {"/motion_case/0/payload/0/mass"}),
    ],
    ids=[
        "an-hour-in-min",
        "past-an-hour",
        "past-3600-s",
        "zero-duration",
        "duration-interval",
        "duration-in-mm",
        "mass-in-kg",
        "zero-mass",
        "mass-in-newtons",
        "mass-interval",
    ],
)
def test_a_motion_case_s_duration_and_payload_mass_are_single_bounded_quantities_of_their_dimension(
    tmp_path: Path, old: str, new: str, pointers: set[str] | None
) -> None:
    """Spec 005, FR-053 and FR-058: the duration is a time above 0 and at most 3600 s in any of s, min and h, and
    a mass is a mass above 0; neither is an interval, and a unit of another dimension is refused."""
    root = hinge_hold(tmp_path)
    edit(root, "assembly.toml", old, new)

    result = save_checks(root)["schema"]

    assert result.status.value == ("pass" if pointers is None else "fail")
    if pointers is not None:
        assert result.report is not None
        assert {each["pointer"] for each in result.report["findings"]} == pointers


@pytest.mark.parametrize(("length", "status"), [(64, "pass"), (65, "fail")])
def test_a_motion_case_id_is_at_most_the_64_characters_the_dynamics_request_carries(
    tmp_path: Path, length: int, status: str
) -> None:
    root = hinge_hold(tmp_path)
    edit(root, "assembly.toml", 'id = "hold-open"', f'id = "{"h" * length}"')

    result = save_checks(root)["schema"]

    assert result.status.value == status
    if status == "fail":
        assert result.report is not None
        assert [each["pointer"] for each in result.report["findings"]] == ["/motion_case/0/id"]


def test_a_drift_bound_to_no_interference_is_a_check_mismatch(tmp_path: Path) -> None:
    root = hinge_hold(tmp_path)
    edit(
        root,
        REQUIREMENTS,
        '{ check = "motion.hold", subject = "hold-open/j-001" }',
        '{ check = "no_interference", subject = "fixed+moving" }',
    )

    result = save_checks(root)["references"]

    assert (result.status.value, result.reason) == ("fail", "requirement.check_mismatch")
    assert findings(result) == [("fail", "requirement.check_mismatch", "REQ-001")]


def test_a_drift_limit_in_millimetres_on_a_held_revolute_joint_is_a_unit_mismatch(tmp_path: Path) -> None:
    root = hinge_hold(tmp_path)
    edit(root, REQUIREMENTS, 'unit = "deg"', 'unit = "mm"')

    assert findings(save_checks(root)["references"]) == [("fail", "requirement.unit_mismatch", "REQ-001")]
