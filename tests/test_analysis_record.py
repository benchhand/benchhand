# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The analysis record (design-v8.7 §6 Static analysis; M3.13, bead bhn-ni4ib.14).

``fea-beam`` is the project of the bead's acceptance: it loads through the project loaders, and a load case
that breaks its contract gives a ``record.schema`` finding at the load case. The result report of
``contracts/solver/`` and the two hook methods of the topology handoff in ``contracts/provider/`` are judged
against their published schemas, each rule that joins fields with one refusal.

Not here: the expansion of ``fea.*`` to expected pairs (``checks/test_expected.py``), ``requirement.unit_mismatch``
and the unique load-case ids (``project/checks/test_save_checks.py``) and the patch bump of a load case change
(``project/test_suggest.py``), which are the tests of the checks that produce them."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_core.project import load
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.settings import load_project_settings
from benchhand_core.record.contracts import shown_location

FIXTURES = Path(__file__).resolve().parent / "fixtures"
BEAM = FIXTURES / "fea-beam"
PART_FILE = "parts/BEAM-0001/part.toml"
CONTRACTS = "https://benchhand.dev/contracts/"
ANALYSIS = CONTRACTS + "solver/analysis.schema.json"
PROTOCOL = CONTRACTS + "provider/protocol.schema.json"
MATERIALS = CONTRACTS + "project/materials.schema.json"


def _schema(relative: str) -> dict[str, Any]:
    return json.loads(
        files("benchhand_contracts").joinpath(f"schemas/{relative}").read_text(encoding="utf-8")
    )


def _example(schema: str, name: str, index: int = 0) -> dict[str, Any]:
    return copy.deepcopy(_schema(schema)["$defs"][name]["examples"][index])


def _report(index: int = 0) -> dict[str, Any]:
    return copy.deepcopy(_schema("solver/analysis.schema.json")["examples"][index])


def _beam_part_text() -> str:
    return (BEAM / PART_FILE).read_text(encoding="utf-8")


def test_fea_beam_loads_and_validates() -> None:
    loaded: list[load.Loaded[Any]] = [
        load.load_part(BEAM, "BEAM-0001"),
        load.load_materials(BEAM),
        load.load_requirements(BEAM),
        load.load_flow(BEAM),
        load_assembly(BEAM),
        load_project_settings(BEAM),
    ]

    assert [(each.path, each.findings) for each in loaded if each.findings or each.model is None] == []


def test_fea_beam_holds_one_end_and_puts_10_n_on_the_other_in_a_material_of_2000_mpa() -> None:
    part = load.load_part(BEAM, "BEAM-0001").document
    materials = load.load_materials(BEAM).document

    assert part is not None and materials is not None
    assert part["load_case"] == [
        {"id": "tip", "fixed": ["fixed_end"], "forces": [{"feature": "load_end", "n": [0.0, 0.0, -10.0]}]}
    ]
    assert part["parameters"] == {"length": 100.0, "width": 10.0, "height": 10.0}
    assert materials["petg"]["mechanical"] == {"e_mpa": 2000, "nu": 0.35}


def test_a_load_case_with_an_unknown_key_is_a_schema_finding_at_the_load_case() -> None:
    text = _beam_part_text().replace('id = "tip"', 'id = "tip"\ncolour = "red"')

    found = load.judge(PART_FILE, text, load.PART)

    assert found.model is None
    assert [(each.code, each.path, each.pointer, each.line, each.column) for each in found.findings] == [
        ("record.schema", PART_FILE, "/load_case/0", 13, 1)
    ]
    assert '"colour"' in found.findings[0].message
    assert "red" not in found.findings[0].message


def test_the_unknown_key_in_a_finding_is_named_and_bounded() -> None:
    keys = [f"extra{index}_" + "x" * 500 for index in range(6)]
    text = _beam_part_text().replace('id = "tip"', 'id = "tip"\n' + "".join(f'{key} = "v"\n' for key in keys))

    found = load.judge(PART_FILE, text, load.PART)

    message = found.findings[0].message
    assert "extra0_" in message
    assert "extra3_" not in message
    assert len(message) < 1500


def test_a_force_with_two_components_is_a_schema_finding_at_its_vector() -> None:
    text = _beam_part_text().replace("n = [0.0, 0.0, -10.0]", "n = [0.0, -10.0]")

    found = load.judge(PART_FILE, text, load.PART)

    assert found.model is None
    assert [(each.code, each.path, each.pointer, each.line) for each in found.findings] == [
        ("record.schema", PART_FILE, "/load_case/0/forces/0/n", 16)
    ]


def test_a_safety_factor_limit_in_a_dimensionless_unit_loads_and_validates() -> None:
    text = (
        '[REQ-001]\ntext = "The beam holds with a margin of 2."\npriority = "must"\nquantity = "safety_factor"\n'
        'limit = { min = 2, unit = "dimensionless" }\n'
        'verified_by = [{ check = "fea.strength", subject = "BEAM-0001/tip" }]\n'
    )

    found = load.judge("requirements.toml", text, load.REQUIREMENTS)

    assert found.findings == ()
    assert found.model is not None


LOAD_CASE_REFUSALS = {
    "fixed is empty": ('fixed = ["fixed_end"]', "fixed = []", "/load_case/0/fixed"),
    "forces is empty": (
        'forces = [{ feature = "load_end", n = [0.0, 0.0, -10.0] }]',
        "forces = []",
        "/load_case/0/forces",
    ),
    "a force names no feature": ('{ feature = "load_end", ', "{ ", "/load_case/0/forces/0"),
    "a force has a fourth component": (
        "n = [0.0, 0.0, -10.0]",
        "n = [0.0, 0.0, -10.0, 1.0]",
        "/load_case/0/forces/0/n",
    ),
    "a force component is text": (
        "n = [0.0, 0.0, -10.0]",
        'n = [0.0, 0.0, "down"]',
        "/load_case/0/forces/0/n/2",
    ),
    "the zone is zero": ('id = "tip"', 'id = "tip"\nexclude_mm = 0', "/load_case/0/exclude_mm"),
    "the id has capitals": ('id = "tip"', 'id = "Tip"', "/load_case/0/id"),
    "the feature id has a space": ('"fixed_end"', '"fixed end"', "/load_case/0/fixed/0"),
}


@pytest.mark.parametrize(
    ("before", "after", "pointer"), LOAD_CASE_REFUSALS.values(), ids=LOAD_CASE_REFUSALS.keys()
)
def test_a_load_case_that_breaks_a_rule_is_refused_at_the_field(
    before: str, after: str, pointer: str
) -> None:
    text = _beam_part_text().replace(before, after)
    assert text != _beam_part_text()

    found = load.judge(PART_FILE, text, load.PART)

    assert [each.pointer for each in found.findings] == [pointer]


def test_a_part_may_hold_two_load_cases() -> None:
    text = _beam_part_text() + (
        '\n[[load_case]]\nid = "side"\nfixed = ["fixed_end"]\nforces = [{ feature = "load_end", n = [0, 5, 0] }]\n'
    )

    found = load.judge(PART_FILE, text, load.PART)

    assert found.findings == ()
    assert found.model is not None
    assert [each.id for each in found.model.load_case or []] == ["tip", "side"]


MECHANICAL_REFUSALS = {
    "e_mpa is zero": {"e_mpa": 0},
    "nu is 0.5": {"nu": 0.5},
    "nu is negative": {"nu": -0.1},
    "strength_mpa is zero": {"strength_mpa": 0},
    "an unknown key": {"e_gpa": 2},
}


@pytest.mark.parametrize("mechanical", MECHANICAL_REFUSALS.values(), ids=MECHANICAL_REFUSALS.keys())
def test_a_mechanical_table_that_breaks_a_rule_is_refused(mechanical: dict[str, float]) -> None:
    document = {"petg": {"name": "PETG", "density_g_cm3": 1.27, "mechanical": mechanical}}

    found = violations(MATERIALS, document)

    assert [each.pointer.startswith("/petg/mechanical") for each in found] == [True]


def test_a_mechanical_table_may_hold_any_subset_of_its_three_fields() -> None:
    """A missing field is the check's `fea.material_missing`, so the schema refuses none of them."""
    for mechanical in ({}, {"e_mpa": 2000}, {"nu": 0.35, "strength_mpa": 40}):
        document = {"petg": {"name": "PETG", "density_g_cm3": 1.27, "mechanical": mechanical}}

        assert violations(MATERIALS, document) == []


def test_the_examples_of_the_report_are_valid() -> None:
    assert [each for each in (_report(0), _report(1)) if violations(ANALYSIS, each)] == []


def _percent(first: float, last: float) -> float:
    return abs(last - first) / last * 100


def test_the_converged_example_reports_the_changes_its_levels_give_and_stays_under_the_cutoff() -> None:
    report = _report(0)
    first, last = report["levels"][-2:]
    shown = report["convergence"]

    displacement = _percent(first["max_displacement_mm"], last["max_displacement_mm"])
    stress = _percent(first["max_von_mises_mpa"], last["max_von_mises_mpa"])

    assert (round(displacement, 1), round(stress, 1)) == (shown["displacement_pct"], shown["stress_pct"])
    assert max(displacement, stress) < 3


def _without(report: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: value for key, value in report.items() if key not in keys}


REPORT_REFUSALS = {
    "a converged report with a code": lambda r: {**r, "code": "fea.not_converged"},
    "a converged report with one level": lambda r: {**r, "levels": r["levels"][:1]},
    "a converged report with no displacement": lambda r: _without(r, "displacement_mm"),
    "a safety factor with no eligibility": lambda r: _without(r, "eligibility"),
    "a safety factor under an ineligible stress": lambda r: {
        **r,
        "eligibility": {"eligible": False, "reason": "region_small", "kept_fraction": 0.04},
    },
    "an ineligible stress with no reason": lambda r: {
        **_without(r, "safety_factor", "regional_safety_factor"),
        "eligibility": {"eligible": False, "kept_fraction": 0.04},
    },
    "an eligible stress with a reason": lambda r: {
        **r,
        "eligibility": {"eligible": True, "reason": "region_empty", "kept_fraction": 0.42},
    },
    "a label of another model": lambda r: {**r, "label": "shell model"},
    "six levels": lambda r: {**r, "levels": [{**r["levels"][0], "level": 1}] * 6},
}


@pytest.mark.parametrize("break_it", REPORT_REFUSALS.values(), ids=REPORT_REFUSALS.keys())
def test_a_report_that_breaks_a_join_is_refused(break_it: Any) -> None:
    assert violations(ANALYSIS, break_it(_report(0))) != []


def _rules(document: dict[str, Any], schema_id: str = ANALYSIS) -> list[tuple[str, str, str | None]]:
    """Each violation as its pointer, the failing keyword's place in the contract and the property it asks for."""
    return [
        (each.pointer, shown_location(each.schema_path).split("#", 1)[1], each.missing)
        for each in violations(schema_id, document)
    ]


CONTRADICTIONS = {
    "an eligible stress that keeps 4 % of the nodes": (
        lambda r: {**r, "eligibility": {"eligible": True, "kept_fraction": 0.04}},
        [
            (
                "/eligibility/kept_fraction",
                "/$defs/StrengthEligibility/allOf/0/then/properties/kept_fraction/minimum",
                None,
            )
        ],
    ),
    "a converged report with no load resultants": (
        lambda r: _without(r, "loads"),
        [("", "/allOf/0/then/required", "loads")],
    ),
    "a converged report with an empty load list": (
        lambda r: {**r, "loads": []},
        [("/loads", "/allOf/0/then/properties/loads/minItems", None)],
    ),
    "a converged report with no reaction": (
        lambda r: _without(r, "reaction_n"),
        [("", "/allOf/0/then/required", "reaction_n")],
    ),
}


@pytest.mark.parametrize(("break_it", "expected"), CONTRADICTIONS.values(), ids=CONTRADICTIONS.keys())
def test_a_report_that_contradicts_the_design_is_refused_by_the_rule_that_says_so(
    break_it: Any, expected: list[tuple[str, str, str | None]]
) -> None:
    assert _rules(_report(0)) == []
    assert _rules(break_it(_report(0))) == expected


def test_an_eligible_stress_keeping_exactly_a_tenth_of_the_nodes_is_accepted() -> None:
    report = {**_report(0), "eligibility": {"eligible": True, "kept_fraction": 0.1}}

    assert violations(ANALYSIS, report) == []


UNCONVERGED_REFUSALS = {
    "no code": lambda r: _without(r, "code"),
    "a displacement": lambda r: {**r, "displacement_mm": 1.31},
    "a safety factor": lambda r: {
        **r,
        "safety_factor": 6.5,
        "eligibility": {"eligible": True, "kept_fraction": 0.42},
    },
    "a regional safety factor": lambda r: {
        **r,
        "regional_safety_factor": 6.5,
        "eligibility": {"eligible": True, "kept_fraction": 0.42},
    },
    "a code the report can't have": lambda r: {**r, "code": "fea.material_missing"},
}


@pytest.mark.parametrize("break_it", UNCONVERGED_REFUSALS.values(), ids=UNCONVERGED_REFUSALS.keys())
def test_a_report_that_isnt_converged_sets_no_measured_value_and_names_its_code(break_it: Any) -> None:
    assert violations(ANALYSIS, _report(1)) == []
    assert violations(ANALYSIS, break_it(_report(1))) != []


def _def(name: str) -> str:
    return f"{PROTOCOL}#/$defs/{name}"


@pytest.mark.parametrize("method", ["solver/solve", "solver/mesh", "solver/density"])
def test_the_solver_kind_has_its_three_methods(method: str) -> None:
    request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}

    assert violations(_def("Request"), request) == []


def test_a_method_the_solver_kind_doesnt_have_is_refused() -> None:
    request = {"jsonrpc": "2.0", "id": 1, "method": "solver/optimise", "params": {}}

    assert violations(_def("Request"), request) != []


HANDOFF_BODIES = [
    "SolverGroupRequest",
    "SolverMeshInput",
    "SolverGroupCount",
    "SolverMeshOutput",
    "SolverMeshQuality",
    "SolverGroup",
    "SolverGroupMap",
    "SolverElasticMaterial",
    "SolverDensityLoad",
    "SolverDensityCase",
    "SolverDensityInput",
    "SolverDensityOutput",
]


@pytest.mark.parametrize("name", HANDOFF_BODIES)
def test_every_body_of_the_handoff_has_a_valid_example(name: str) -> None:
    examples = _schema("provider/protocol.schema.json")["$defs"][name]["examples"]

    assert examples != []
    assert [each for each in examples if violations(_def(name), each)] == []


HANDOFF_REFUSALS = {
    "SolverMeshInput": {
        "no groups": lambda d: {**d, "groups": []},
        "an order of 3": lambda d: {**d, "order": 3},
        "a size of zero": lambda d: {**d, "sizeMm": 0},
        "a group role of fixed": lambda d: {**d, "groups": [{**d["groups"][0], "role": "fixed"}]},
        "a group id of zero": lambda d: {**d, "groups": [{**d["groups"][0], "id": 0}]},
        "a relative mesh path": lambda d: {**d, "mesh": "out/a.msh"},
    },
    "SolverDensityInput": {
        "no cases": lambda d: {**d, "cases": []},
        "a volume fraction of zero": lambda d: {**d, "volumeFraction": 0},
        "a volume fraction over one": lambda d: {**d, "volumeFraction": 1.5},
        "201 iterations": lambda d: {**d, "maxIterations": 201},
        "a filter radius of zero": lambda d: {**d, "filterRadiusMm": 0},
        "a Poisson ratio of 0.5": lambda d: {**d, "material": {"eMpa": 2000, "nu": 0.5}},
        "a force of two components": lambda d: {
            **d,
            "cases": [{**d["cases"][0], "loads": [{"group": 2, "forceN": [0, -10]}]}],
        },
        "a digest that isn't one": lambda d: {**d, "meshSha256": "abc"},
        "a key the contract doesn't have": lambda d: {**d, "meshPath": "/x"},
    },
    "SolverGroupMap": {
        "a duplicate node id": lambda d: {**d, "groups": [{**d["groups"][0], "nodes": [1, 1]}]},
        "a node id of zero": lambda d: {**d, "groups": [{**d["groups"][0], "nodes": [0]}]},
        "no groups": lambda d: {**d, "groups": []},
    },
}


@pytest.mark.parametrize(
    ("name", "label"),
    [(name, label) for name, cases in HANDOFF_REFUSALS.items() for label in cases],
)
def test_a_request_or_map_that_breaks_a_rule_of_the_handoff_is_refused(name: str, label: str) -> None:
    broken = HANDOFF_REFUSALS[name][label](_example("provider/protocol.schema.json", name))

    assert violations(_def(name), broken) != []


DENSITY_OUTPUT_REFUSALS = {
    "a converged run with a code": lambda d: {**d, "code": "topopt.not_converged"},
    "a run with no compliance": lambda d: _without(d, "compliance"),
    "a run with no iterations": lambda d: _without(d, "iterations"),
    "a refusal with run figures": lambda d: {**d, "converged": False, "code": "topopt.no_support"},
    "a code the run can't have": lambda d: {**d, "converged": False, "code": "fea.timeout"},
    "a fraction over one": lambda d: {**d, "achievedVolumeFraction": 1.2},
}


@pytest.mark.parametrize("break_it", DENSITY_OUTPUT_REFUSALS.values(), ids=DENSITY_OUTPUT_REFUSALS.keys())
def test_a_density_result_that_breaks_a_join_is_refused(break_it: Any) -> None:
    assert (
        violations(
            _def("SolverDensityOutput"),
            break_it(_example("provider/protocol.schema.json", "SolverDensityOutput")),
        )
        != []
    )


def test_a_density_result_that_didnt_converge_names_its_code_by_the_rule_that_says_so() -> None:
    result = {**_example("provider/protocol.schema.json", "SolverDensityOutput"), "converged": False}

    found = [
        (each.pointer, shown_location(each.schema_path).split("#", 1)[1], each.missing)
        for each in violations(_def("SolverDensityOutput"), result)
    ]

    assert found == [("", "/$defs/SolverDensityOutput/allOf/1/else/required", "code")]


def test_a_density_run_that_reached_its_limit_keeps_its_figures_and_a_refusal_has_none() -> None:
    reached = {**_example("provider/protocol.schema.json", "SolverDensityOutput"), "converged": False}
    reached["code"] = "topopt.not_converged"
    refused = _example("provider/protocol.schema.json", "SolverDensityOutput", 1)

    assert violations(_def("SolverDensityOutput"), reached) == []
    assert violations(_def("SolverDensityOutput"), refused) == []
    assert "iterations" not in refused
