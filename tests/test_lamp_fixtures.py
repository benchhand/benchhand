# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lamp fixtures, ``lamp-fdm`` and ``lamp-cnc-link`` (design-v8.6 §14, M1.5; bead bhn-yxm1r.5).

Both are hand-authored TOML copies of part of the public lamp under ``reference/examples/lamp-arm/``. The tests
load every file of each through M1.4's loaders, check what the bead's acceptance names (the string parameter and its
font binding, the made CNC link, the hooks that read ``params``), and pin values that the reference YAML and the new
TOML must agree on: the reference is read, never copied, so a drift in either is a failure here.
"""

from __future__ import annotations

import ast
import csv
import tomllib
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.flow.advisory import read_facts
from benchhand_core.project import load
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.checks.requirements import requirement_issues
from benchhand_core.project.settings import load_project_settings

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
REFERENCE = HERE.parent / "reference" / "examples" / "lamp-arm" / "hw"
LAMPS = ["lamp-fdm", "lamp-cnc-link", "lamp-fdm-fea", "lamp-fdm-sheets", "lamp-fdm-full"]
PARTS = ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
NOTES = {"README.md", "MAPPING.md", "spec.md"}
# The one value a fixture sets away from the reference's default (bhn-11xo2): the reference engraves "LMP", and the "M"
# of the fixture's font leaves a wedge of plate 0.035 mm wide at its apex, which fdm.min_feature rightly fails.
DEVIATIONS: dict[str, dict[str, Any]] = {"LMP-0001": {"engraving": "LP"}}
"""The files that are prose about a fixture, not part of the project's record."""


def reference_yaml(relative: str) -> Any:
    return yaml.safe_load((REFERENCE / relative).read_text(encoding="utf-8"))


def reference_part(pn: str) -> dict[str, Any]:
    return reference_yaml(f"parts/{pn}/part.yaml")


def reference_params(pn: str) -> dict[str, Any]:
    """The ``PARAMS`` literal of the reference model, read without importing it (it needs cadquery)."""
    tree = ast.parse((REFERENCE / "parts" / pn / "model.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "PARAMS":
            return ast.literal_eval(node.value)
    raise AssertionError(f"{pn} has no PARAMS")


def fixture_part(lamp: str, pn: str) -> dict[str, Any]:
    loaded = load.load_part(FIXTURES / lamp, pn)
    assert loaded.document is not None
    return loaded.document


def document(loaded: load.Loaded[Any]) -> dict[str, Any]:
    assert loaded.document is not None, loaded.findings
    return loaded.document


@pytest.fixture(scope="module")
def assembly() -> dict[str, Any]:
    return document(load_assembly(FIXTURES / "lamp-fdm"))


@pytest.mark.parametrize("lamp", LAMPS)
def test_every_file_of_the_project_loads_and_validates_against_the_generated_models(lamp: str) -> None:
    root = FIXTURES / lamp
    loaded: list[load.Loaded[Any]] = [
        load.load_requirements(root),
        load.load_materials(root),
        load.load_interfaces(root),
        load.load_flow(root),
        load_assembly(root),
        load_project_settings(root),
        *(load.load_part(root, pn) for pn in PARTS),
    ]

    assert [(each.path, each.findings) for each in loaded if each.findings or each.model is None] == []
    assert sorted(path.name for path in (root / "parts").iterdir()) == PARTS


def test_the_base_engraving_is_a_string_parameter_and_font_path_binds_the_font() -> None:
    part = fixture_part("lamp-fdm", "LMP-0001")
    settings = document(load_project_settings(FIXTURES / "lamp-fdm"))

    assert part["parameters"]["engraving"] == "LP"
    assert part["inputs"] == {"font_path": "font"}
    font = FIXTURES / "lamp-fdm" / settings["build"]["inputs"]["font"]
    assert font.read_bytes()[:4] == b"\x00\x01\x00\x00", "a TrueType file"


def test_the_two_fonts_are_the_same_bytes() -> None:
    paths = [FIXTURES / lamp / "assets" / "fonts" / "base-engraving.ttf" for lamp in LAMPS]

    assert {path.read_bytes() for path in paths}.__len__() == 1


def test_lamp_fdm_has_the_upper_link_as_an_existing_part_and_lamp_cnc_link_makes_it_on_the_cnc() -> None:
    fdm = fixture_part("lamp-fdm", "LMP-0003")
    cnc = fixture_part("lamp-cnc-link", "LMP-0003")
    reference = reference_part("LMP-0003")

    assert (fdm["supply"], "process" in fdm, fdm["material"]) == ("existing", False, "aluminium")
    assert (cnc["supply"], cnc["process"], cnc["material"]) == ("make", "cnc", "aluminium")
    assert (reference["make_buy"], reference["process"]) == ("make", "cnc")


def test_lamp_cnc_link_differs_from_lamp_fdm_in_the_upper_link_s_part_file_alone() -> None:
    def files(lamp: str) -> dict[str, bytes]:
        root = FIXTURES / lamp
        return {
            str(path.relative_to(root)): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file() and path.name not in NOTES
        }

    fdm, cnc = files("lamp-fdm"), files("lamp-cnc-link")

    assert sorted(fdm) == sorted(cnc)
    assert [name for name in fdm if fdm[name] != cnc[name]] == ["parts/LMP-0003/part.toml"]


@pytest.mark.parametrize("lamp", LAMPS)
def test_no_model_script_of_the_fixture_reads_params_through_the_prototype_s_defaults(lamp: str) -> None:
    """``rg -n 'PARAMS' <fixture>/parts/*/model.py`` finds nothing, while the reference lamp base still merges
    them (:104 and :200), so the two copies are told apart by it (design-v8.6 §2, V7-16)."""
    found = [
        f"{path}:{number}"
        for path in (FIXTURES / lamp / "parts").glob("*/model.py")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if "PARAMS" in line
    ]
    reference = (REFERENCE / "parts" / "LMP-0001" / "model.py").read_text(encoding="utf-8").splitlines()

    assert found == []
    assert [reference[104 - 1].strip(), reference[200 - 1].strip()] == ["p = {**PARAMS, **params}"] * 2


@pytest.mark.parametrize("pn", PARTS)
def test_a_model_script_differs_from_the_reference_in_its_hooks_defaults_and_flag_alone(pn: str) -> None:
    """Whatever the fixture's script keeps is the reference's line, and each hook reads ``params`` where the
    reference merged ``PARAMS`` under it. The prototype's safe Booleans come from the part SDK, which every kernel
    environment holds, where the reference imported ``cadmodel.safe``, which none does (design-plan, the port
    table; M3.1)."""
    kept = (FIXTURES / "lamp-fdm" / "parts" / pn / "model.py").read_text(encoding="utf-8").splitlines()
    original = (REFERENCE / "parts" / pn / "model.py").read_text(encoding="utf-8").splitlines()
    ported = [
        line.replace("from cadmodel.safe import ", "from benchhand_sdk import ")
        for line in original
        if line.startswith("from cadmodel.safe import ")
    ]

    assert Counter(kept) - Counter(original) == Counter({"    p = params": 2, **dict.fromkeys(ported, 1)})


@pytest.mark.parametrize("pn", PARTS)
def test_the_toml_parameters_are_the_reference_defaults(pn: str) -> None:
    """TOML is authoritative, so each model default of the reference is a ``[parameters]`` value, none more."""
    parameters = fixture_part("lamp-fdm", pn)["parameters"]

    assert parameters == {**reference_params(pn), **DEVIATIONS.get(pn, {})}


@pytest.mark.parametrize("pn", PARTS)
def test_a_part_keeps_the_reference_s_title_finish_and_mass_target_in_grams(pn: str) -> None:
    part, reference = fixture_part("lamp-fdm", pn), reference_part(pn)

    assert (part["title"], part["finish"], part["mass_target_g"]) == (
        reference["title"],
        reference["finish"],
        reference["mass_target"],
    )


@pytest.mark.parametrize("pn", PARTS)
def test_a_part_s_material_is_the_reference_string_and_its_supply_is_make_buy_or_existing(pn: str) -> None:
    part, reference = fixture_part("lamp-fdm", pn), reference_part(pn)
    materials = document(load.load_materials(FIXTURES / "lamp-fdm"))

    assert materials[part["material"]]["name"] == reference["material"]
    expected = "existing" if pn == "LMP-0003" else reference["make_buy"]
    assert part["supply"] == expected


def test_the_fdm_parts_are_the_reference_s_and_print_in_the_pose_it_proposes() -> None:
    for pn in ["LMP-0001", "LMP-0004"]:
        part, reference = fixture_part("lamp-fdm", pn), reference_part(pn)
        route = reference["intent"]["route"][0]

        assert (part["process"], part["hints"]["fdm"]["orientation"]) == ("fdm", "as-modelled")
        assert (reference["process"], route["orientation"]["rotation"]["quaternion"]) == ("fdm", [1, 0, 0, 0])


@pytest.mark.parametrize("lamp", LAMPS)
@pytest.mark.parametrize("pn", ["LMP-0008", "LMP-0009"])
def test_a_bushing_keeps_the_reference_s_manufacturer_and_mpn_and_selects_no_supplier(
    lamp: str, pn: str
) -> None:
    """The reference names SPIROL as the manufacturer, with its part number, and selects no supplier."""
    part, reference = fixture_part(lamp, pn), reference_part(pn)
    procurement = reference["procurement"]

    assert (part["manufacturer"], part["mpn"], part["designation"]) == (
        procurement["manufacturer"],
        procurement["manufacturer_part_number"],
        procurement["designation"],
    )
    assert reference["supplier"] is None
    assert "supplier" not in part


@pytest.mark.parametrize("lamp", LAMPS)
def test_the_lampholder_insert_stays_unsourced_as_the_reference_has_it(lamp: str) -> None:
    part, reference = fixture_part(lamp, "LMP-0010"), reference_part("LMP-0010")
    procurement = reference["procurement"]

    assert {"manufacturer", "mpn", "supplier"}.isdisjoint(part)
    assert reference["supplier"] is None
    assert {"manufacturer", "manufacturer_part_number"}.isdisjoint(procurement)
    assert "no catalogue" in procurement["open"]["manufacturer"]
    assert part["designation"] == procurement["designation"]
    assert part["sourcing"] == {"status": "unresolved", "reason": procurement["open"]["manufacturer"]}


def test_the_joints_keep_the_reference_numbers_in_lower_case(assembly: dict[str, Any]) -> None:
    joints = {each["id"].lower(): each for each in reference_yaml("assembly.yaml")["joints"]}
    occurrences = assembly["occurrence"]

    assert sorted(assembly["joint"]) == ["j-003", "j-007", "j-008", "j-009"]
    for name, joint in assembly["joint"].items():
        old = joints[name]
        assert occurrences[joint["parent"]]["pn"] == old["parent"]
        assert occurrences[joint["child"]]["pn"] == old["child"]
        assert (joint["type"], joint["axis"], joint["origin"], joint["nominal"]) == (
            old["type"],
            old["axis"],
            old["origin"],
            old["nominal"],
        )
        assert joint["range"] == [old["min"], old["max"]]


def test_the_head_tilt_is_the_reference_s_revolute_joint_that_the_freecad_document_reads(
    assembly: dict[str, Any],
) -> None:
    """design-v8.6 §22 reads J-003: revolute, range -45 to 45, nominal 0, upper link to head."""
    joint = assembly["joint"]["j-003"]

    assert (joint["type"], joint["axis"], joint["origin"], joint["range"], joint["nominal"]) == (
        "revolute",
        [0, 1, 0],
        [360, 0, 40],
        [-45, 45],
        0,
    )
    assert (assembly["occurrence"][joint["parent"]]["pn"], assembly["occurrence"][joint["child"]]["pn"]) == (
        "LMP-0003",
        "LMP-0004",
    )


def reference_placements() -> Counter[tuple[str, str]]:
    """Each (PN, subassembly) of the reference with its count: one for each ``parts`` entry, and one for each
    named occurrence (``@ring-base``) the subassembly lists."""
    document = reference_yaml("assembly.yaml")
    named = {each["id"]: each["PN"] for each in document["occurrences"]}
    counts: Counter[tuple[str, str]] = Counter()
    for sub in document["subassemblies"]:
        counts.update((pn, sub["id"]) for pn in sub["parts"])
        counts.update((named[name.removeprefix("@")], sub["id"]) for name in sub.get("occurrences", []))
    return counts


def reference_bom() -> Counter[str]:
    with (REFERENCE / "bom.csv").open(encoding="utf-8", newline="") as handle:
        return Counter({row["PN"]: int(row["qty"]) for row in csv.DictReader(handle)})


def test_the_reference_placements_add_up_to_its_bom_quantities() -> None:
    """Guards the count the fixture is held to: the reference's subassemblies place each PN its BOM qty times."""
    by_pn: Counter[str] = Counter()
    for (pn, _), count in reference_placements().items():
        by_pn[pn] += count

    assert by_pn == reference_bom()


@pytest.mark.parametrize("lamp", LAMPS)
def test_each_kept_part_is_placed_as_often_and_in_the_subassembly_the_reference_places_it(lamp: str) -> None:
    root = FIXTURES / lamp
    assembly = document(load_assembly(root))
    kept = {path.name for path in (root / "parts").iterdir()}
    placed = Counter((each["pn"], each["parent"]) for each in assembly["occurrence"].values())
    expected = Counter({key: count for key, count in reference_placements().items() if key[0] in kept})

    assert "kit" not in assembly, "a kit's qty would add to the counts"
    assert placed == expected
    assert Counter(pn for pn, _ in placed.elements()) == Counter(
        {pn: qty for pn, qty in reference_bom().items() if pn in kept}
    )


def test_every_part_sits_at_the_zero_pose(assembly: dict[str, Any]) -> None:
    assert all("at" not in each and "rot" not in each for each in assembly["occurrence"].values())


def test_the_existing_upper_link_is_an_end_of_an_interface_whose_other_end_is_not_existing(
    assembly: dict[str, Any],
) -> None:
    """design-v8.6 §2, INV-4: the existing part needs an interface to a part that isn't existing."""
    interfaces = document(load.load_interfaces(FIXTURES / "lamp-fdm"))
    occurrences = assembly["occurrence"]
    supply = {pn: fixture_part("lamp-fdm", pn)["supply"] for pn in PARTS}

    def part(end: dict[str, Any]) -> str:
        return occurrences[end["occ"]]["pn"]

    others = [
        supply[part(each["b"] if part(each["a"]) == "LMP-0003" else each["a"])]
        for each in interfaces.values()
        if "LMP-0003" in (part(each["a"]), part(each["b"]))
    ]

    assert others == ["make"]


def test_the_heat_set_interfaces_keep_the_reference_s_ids_and_part_pairs(assembly: dict[str, Any]) -> None:
    interfaces = document(load.load_interfaces(FIXTURES / "lamp-fdm"))
    reference = {each["id"]: each for each in reference_yaml("interfaces.yaml")["interfaces"]}
    pairs = {
        name: tuple(sorted(assembly["occurrence"][interfaces[name][end]["occ"]]["pn"] for end in "ab"))
        for name in ["IF-001", "IF-003", "IF-005"]
    }

    for name, pair in pairs.items():
        assert pair == tuple(sorted(reference[name]["limits"]["heat_set"][0]["pair"]))
    assert interfaces["IF-001"]["a"]["feature"] == reference["IF-001"]["limits"]["heat_set"][0]["feature"]


def test_the_clevis_clearance_is_the_reference_s_slot_less_the_knuckle_per_side() -> None:
    interfaces = document(load.load_interfaces(FIXTURES / "lamp-fdm"))
    slot = reference_params("LMP-0003")["slot_w"]
    knuckle = reference_params("LMP-0004")["knuckle_t"]

    assert interfaces["IF-006"]["clearance_mm"] == pytest.approx((slot - knuckle) / 2)


def test_the_requirements_are_the_reference_s_with_could_read_as_may() -> None:
    requirements = document(load.load_requirements(FIXTURES / "lamp-fdm"))
    reference = reference_yaml("requirements.yaml")["requirements"]
    priority = {"could": "may"}

    assert sorted(requirements) == [each["id"] for each in reference]
    for each in reference:
        new = requirements[each["id"]]
        assert (new["text"], new["rationale"], new["criteria"]) == (
            each["text"],
            each["rationale"],
            each["verification"]["criteria"],
        )
        assert new["priority"] == priority.get(each["priority"], each["priority"])


def test_the_h2d_is_the_machine_the_reference_prints_on() -> None:
    settings = document(load_project_settings(FIXTURES / "lamp-fdm"))
    profiles = reference_yaml("manufacturing/capabilities.yaml")["profiles"]
    product = reference_yaml("product.yaml")

    assert settings["machines"] == {"fdm": profiles[0]["id"]} == {"fdm": "h2d"}
    assert settings["project"]["units"] == product["units"] == "mm"


FEA = "lamp-fdm-fea"


def files_of(lamp: str) -> dict[str, bytes]:
    root = FIXTURES / lamp
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and path.name not in NOTES
    }


def test_lamp_fdm_fea_differs_from_lamp_fdm_in_the_petg_data_the_requirements_and_the_base_plate_s_part_file_alone() -> (
    None
):
    fdm, fea = files_of("lamp-fdm"), files_of(FEA)

    assert sorted(fdm) == sorted(fea)
    assert sorted(name for name in fdm if fdm[name] != fea[name]) == [
        "materials.toml",
        "parts/LMP-0001/part.toml",
        "requirements.toml",
    ]


def test_the_base_plate_is_held_at_its_mounting_faces_with_7_85_n_down_at_its_pivot_bore() -> None:
    """0.8 kg is 7.85 N (0.8 × 9.81): the bead's load, on the feature ``drawing_features`` names for the bushing's
    seat, with the two M6 slots and their counterbores held."""
    part = fixture_part(FEA, "LMP-0001")

    assert part["load_case"] == [
        {
            "id": "head",
            "fixed": ["mount_slots", "mount_counterbores"],
            "forces": [{"feature": "seat", "n": [0.0, 0.0, -7.85]}],
        }
    ]
    assert round(0.8 * 9.81, 2) == 7.85


def test_each_feature_the_load_case_names_is_one_the_base_plate_s_script_names() -> None:
    """The script names its faces by role in ``KINDS``, which ``drawing_features`` reads (a build checks that the
    part has each: ``fea.feature_unknown``)."""
    part = fixture_part(FEA, "LMP-0001")
    case = part["load_case"][0]
    tree = ast.parse((FIXTURES / FEA / "parts" / "LMP-0001" / "model.py").read_text(encoding="utf-8"))
    (kinds,) = [
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "KINDS"
    ]

    assert {*case["fixed"], *(force["feature"] for force in case["forces"])} <= kinds.keys()


def test_lamp_fdm_and_the_other_lamps_have_no_load_case() -> None:
    """So nothing of M4.5 or M4.6 changes for them: no ``fea.strength`` or ``fea.stiffness`` pair is expected."""
    found = {
        (lamp, pn): "load_case" in fixture_part(lamp, pn) for lamp in LAMPS for pn in PARTS if lamp != FEA
    }

    assert not any(found.values())
    assert [pn for pn in PARTS if "load_case" in fixture_part(FEA, pn)] == ["LMP-0001"]


def test_req_102_is_bound_to_the_load_case_s_strength_at_a_safety_factor_of_2_and_req_004_stays_unbound() -> (
    None
):
    requirements = document(load.load_requirements(FIXTURES / FEA))

    assert {
        key: requirements["REQ-102"][key] for key in ("priority", "quantity", "limit", "verified_by")
    } == {
        "priority": "must",
        "quantity": "safety_factor",
        "limit": {"min": 2, "unit": "dimensionless"},
        "verified_by": [{"check": "fea.strength", "subject": "LMP-0001/head"}],
    }
    assert {key for key in ("quantity", "limit", "verified_by") if key in requirements["REQ-004"]} == set()
    assert sorted(requirements) == [*(f"REQ-00{n}" for n in range(1, 8)), "REQ-102"]


def test_the_requirements_of_lamp_fdm_fea_have_no_binding_issue() -> None:
    root = FIXTURES / FEA
    requirements = load.load_requirements(root).model
    parts = {pn: load.load_part(root, pn).model for pn in PARTS}
    assert requirements is not None
    assert all(part is not None for part in parts.values())

    assert (
        requirement_issues(requirements, {pn: part for pn, part in parts.items() if part is not None}) == []
    )


def test_no_build_result_measures_a_requirement_yet_so_req_004_and_req_102_both_read_unknown() -> None:
    """C-04: REQ-004 has no ``verified_by``, so no check's result reaches it, and a converged base case is no evidence
    for it. REQ-102 is bound, but the verdict that reads a bound pair is ``requirements_met`` (M4.5), which no build
    runs yet: the activation gives each requirement the outcome ``unknown``."""
    facts = read_facts(FIXTURES / FEA, None, FEA, None)
    assert not isinstance(facts, list), facts

    outcomes = {each["id"]: each["outcome"] for each in facts.activation["requirements"]["items"]}

    assert outcomes == {**dict.fromkeys((f"REQ-00{n}" for n in range(1, 8)), "unknown"), "REQ-102": "unknown"}


SHEETS_LAMP = "lamp-fdm-sheets"
SHEET_PARTS = ("LMP-0001", "LMP-0004")


def test_lamp_fdm_sheets_differs_from_lamp_fdm_in_the_drawing_defaults_the_fits_and_the_sheets_part_files_alone() -> (
    None
):
    fdm, sheets = files_of("lamp-fdm"), files_of(SHEETS_LAMP)

    assert sorted(fdm) == sorted(sheets)
    assert sorted(name for name in fdm if fdm[name] != sheets[name]) == [
        "benchhand.toml",
        "flow.toml",
        "interfaces.toml",
        "parts/LMP-0001/part.toml",
        "parts/LMP-0004/part.toml",
    ]
    for pn in SHEET_PARTS:
        without = {key: value for key, value in fixture_part(SHEETS_LAMP, pn).items() if key != "drawing"}
        assert without == fixture_part("lamp-fdm", pn)


@pytest.mark.parametrize("pn", SHEET_PARTS)
def test_each_sheet_s_block_is_the_reference_s_drawing_block_without_manufacturing(pn: str) -> None:
    """The departures are LMP-0001's engraving note, which names the text the fixture engraves, `LP` (bhn-11xo2), and
    the basis of LMP-0004's `cable_entry_depth`, `full_diameter`, the record intent the lead's ruling D10 gives it
    (batch D2, #1595), as the kernel suite's REFERENCE_BLOCKS state it."""
    reference = {key: value for key, value in reference_part(pn)["drawing"].items() if key != "manufacturing"}
    if pn == "LMP-0001":
        (note,) = [each for each in reference["notes"] if each.get("reference") == "engraving"]
        note["text"] = note["text"].replace("the text LMP ", "the text LP ")
    if pn == "LMP-0004":
        (depth,) = [each for each in reference["dimensions"] if each["id"] == "cable_entry_depth"]
        depth["basis"] = "full_diameter"
    assert fixture_part(SHEETS_LAMP, pn)["drawing"] == reference


def test_the_drawing_defaults_are_the_reference_product_s() -> None:
    settings = load_project_settings(FIXTURES / SHEETS_LAMP)
    assert settings.document is not None
    assert settings.document["drawing"] == reference_yaml("product.yaml")["drawing"]


def test_each_heat_set_fit_states_the_reference_s_hole_limits_and_if_005_s_source_is_unknown() -> None:
    """The limits of `interfaces.yaml`'s `heat_set` entries (`hole_d`, `hole_tol`), on the hole, end `a`; IF-001's
    and IF-003's from the SPIROL flyer the reference cites, IF-005's unknown, as its note says."""
    interfaces = document(load.load_interfaces(FIXTURES / SHEETS_LAMP))
    reference = {
        each["id"]: each["limits"]["heat_set"][0]
        for each in reference_yaml("interfaces.yaml")["interfaces"]
        if "heat_set" in each.get("limits", {})
    }
    assert sorted(reference) == ["IF-001", "IF-003", "IF-005"]
    for interface, heat_set in reference.items():
        fit = interfaces[interface]["fit"]
        side = fit["limits"]["a"]
        low, high = heat_set["hole_tol"]
        assert (fit["hole"], interfaces[interface]["a"]["feature"]) == ("a", heat_set["feature"])
        assert (side["size_mm"], side["lower_mm"], side["upper_mm"]) == (heat_set["hole_d"], low, high)
        if interface == "IF-005":
            assert side["source"]["status"] == "unknown"
            assert "UNKNOWN" in heat_set["note"]
        else:
            assert heat_set["source"] in side["source"]
    assert "fit" not in interfaces["IF-006"]


END_VIEW = {"id": "end", "kind": "orthographic", "normal_to": "neck_end"}
"""The view lamp-fdm-full adds to LMP-0004's block, the one that sees `shade_profile`'s cones (its MAPPING.md)."""


def _steps_of(text: str) -> tuple[str, list[dict[str, Any]]]:
    """An assembly.toml's tables before its steps, as text, and its steps."""
    head = text[: text.index("[[operation]]")]
    return head[: head.rindex("\n\n") + 2], tomllib.loads(text)["operation"]


def test_lamp_fdm_full_is_lamp_fdm_sheets_with_lamp_fdm_steps_assembly_and_save_checks() -> None:
    """M5.6's integrated lamp (bead bhn-dvcjf.6): the sheets fixture with the steps fixture's occurrences and joints,
    and a flow whose save lists the steps fixture's checks and whose build and release lists are the sheets
    fixture's, the build's with ``assembly.insertion_access`` added. Its LMP-0004 block adds `END_VIEW`, and its
    MAPPING.md the paragraph that says why (PR #1776 review r1). Its steps are the steps fixture's in the order
    each part can be inserted in (bead bhn-i1lhf): the head is a bench unit of arm_sub, its bushing and insert
    heat-set on the bench, and the unit is placed onto the upper link. lamp-fdm-steps keeps the order that presses
    the bushing in behind the clevis cheek, the public case that fails assembly.insertion_access."""
    sheets, steps, full = files_of(SHEETS_LAMP), files_of("lamp-fdm-steps"), files_of("lamp-fdm-full")

    assert sorted(full) == sorted(sheets)
    assert sorted(name for name in full if full[name] != sheets[name]) == [
        "assembly.toml",
        "flow.toml",
        "parts/LMP-0004/part.toml",
    ]
    head = fixture_part(SHEETS_LAMP, "LMP-0004")
    head["drawing"]["views"].append(END_VIEW)
    assert fixture_part("lamp-fdm-full", "LMP-0004") == head
    mapping = {
        lamp: (FIXTURES / lamp / "MAPPING.md").read_text(encoding="utf-8")
        for lamp in (SHEETS_LAMP, "lamp-fdm-full")
    }
    (kept, added) = mapping["lamp-fdm-full"].split("\n\nThis fixture departs from `lamp-fdm-sheets`", 1)
    assert "`end`" in added and "shade_profile" in added
    assert mapping[SHEETS_LAMP].startswith(kept) and mapping["lamp-fdm-full"].endswith(
        mapping[SHEETS_LAMP][len(kept) :]
    )
    (full_head, full_steps), (steps_head, steps_steps) = (
        _steps_of(full["assembly.toml"].decode()),
        _steps_of(steps["assembly.toml"].decode()),
    )
    assert full_head == steps_head
    assert [each["id"] for each in steps_steps] == [
        "heat_set_base_bushing",
        "place_head",
        "heat_set_head_bushing",
        "heat_set_socket_insert",
    ]
    assert [each["id"] for each in full_steps] == [
        "heat_set_base_bushing",
        "bench_head",
        "heat_set_head_bushing",
        "heat_set_socket_insert",
        "place_head",
    ]
    unit = {"sub_build": "arm_sub"}
    bench = {"id": "bench_head", "kind": "bench", "part": "LMP-0004", **unit}
    assert {key: value for key, value in full_steps[1].items() if key != "instructions"} == bench
    by_id = {each["id"]: each for each in steps_steps}
    assert full_steps[0] == by_id["heat_set_base_bushing"]
    assert full_steps[2] == {**by_id["heat_set_head_bushing"], **unit}
    assert full_steps[3] == {**by_id["heat_set_socket_insert"], **unit}
    placed = {key: value for key, value in full_steps[4].items() if key != "instructions"}
    assert placed == {
        **{key: value for key, value in by_id["place_head"].items() if key != "instructions"},
        "part": "arm_sub",
    }
    flows = {
        lamp: document(load.load_flow(FIXTURES / lamp))
        for lamp in (SHEETS_LAMP, "lamp-fdm-steps", "lamp-fdm-full")
    }
    build = {"checks": [*flows[SHEETS_LAMP]["build"]["checks"], "assembly.insertion_access"]}
    assert flows["lamp-fdm-full"] == {
        **flows[SHEETS_LAMP],
        "save": flows["lamp-fdm-steps"]["save"],
        "build": {**flows[SHEETS_LAMP]["build"], **build},
    }
