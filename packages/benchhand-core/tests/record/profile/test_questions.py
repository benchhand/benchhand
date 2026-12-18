# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The project-start questions and the one applicability function (spec 005, FR-001, FR-004, FR-010 and FR-087).

Ported from the question and applicability cases of the two oracle files (SC-001):

- `reference/skills/cad-flow/tests/test_flow_profile.py`: `Questions` (the nine questions verbatim, the default of
  every decision, the options covering the question fields) and `Check.test_the_fdm_questions_follow_the_part_
  records_in_the_work_tree`;
- `reference/skills/cad-record/tests/test_flow_profile_gate.py`: `SchemaContract.test_the_question_fields_are_the_
  sixteen_answers_in_question_order`, `test_every_question_field_and_motion_has_a_schema_default_that_the_module_
  applies`, and `Gate.test_the_fdm_questions_apply_only_to_a_product_that_plans_fdm` and `test_the_pip_clearance_
  questions_apply_only_while_print_in_place_is_offered`.

Where the port differs from the oracle, and why:

- The approval question (the oracle's eighth) is left out: whether a gate asks belongs to the gate policy now, and
  record v3 has no `flow.profile.human_approval` (FR-001). Eight questions remain.
- The fifth loses its offer to wait for a test print: a test print is no way to pass a gate (IR-171, FR-010). The
  shipped guide makes the same change (spec 008, `packages/benchhand-core/tests/guide/test_guide_content.py`).
- The storage question asks spec 003's three-value choice, `storage.sealed_binaries` (`ignored`, `lfs` or `git`),
  in place of the oracle's yes or no, so its wording changes. It fills that field and no longer
  `flow.profile.storage_results_in_git` (FR-087).
- The motion sweep is stated, never asked, so it is no question here; the guide states it (spec 008).
- A field is a JSON pointer from the product record's root, since the storage answer isn't below `flow.profile`. The
  fields come in question order, where the oracle's tuple put `orientation` before the fifth question's fields.
- The oracle's CLI printing (`questions`) and its option table (`OPTIONS`) are the recorder's and the tools' (beads
  bhn-vpfa and B11), so this module ports the table and the function they print and parse.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from benchhand_contracts import schema_at
from benchhand_core.record.profile.questions import QUESTIONS, applicable

PRODUCT = "https://benchhand.github.io/benchhand/contracts/record/product.schema.json"

# The nine project-start questions, ported by hand from reference/skills/cad-flow/tests/test_flow_profile.py:39 to :50.
ORACLE_QUESTIONS = [
    "Must any part carry a load where breaking or bending would matter? Should I simulate it?",
    "Which fits must not jam or rattle with real, imperfect parts: only the critical ones, all of them, or none?",
    "How much review before release: full, a quick re-check of retainers, mounts and walls, or none?",
    "Which printer, nozzle and filament? What is the bed size?",
    "Are supports allowed, or must parts print support-free? Do you know your overhang, bridge, thinnest-wall and "
    "smallest-feature limits, or should I wait for a test print?",
    "Will you pick the print orientation, or should I propose options? Which faces must stay clean?",
    "Would you like hinges or joints printed already assembled where that fits?",
    "Should every stage gate wait for your approval, or only intent, variant, freeze and release?",
    "Should generated results (STEP, GLB, renders) be committed to git?",
]
APPROVAL = ORACLE_QUESTIONS[7]
# IR-171 and FR-010: the fifth question loses its offer to wait for a test print.
FIFTH = (
    "Are supports allowed, or must parts print support-free? Do you know your overhang, bridge, thinnest-wall and "
    "smallest-feature limits?"
)
# FR-087: the storage question asks spec 003's three-value storage choice in place of a yes or no.
STORAGE = (
    "How should sealed generated binaries (STEP, GLB, renders) be tracked: out of git, in Git LFS, or in plain git?"
)
EXPECTED_QUESTIONS = [*ORACLE_QUESTIONS[:4], FIFTH, *ORACLE_QUESTIONS[5:7], STORAGE]

FDM = "/flow/profile/processes/fdm"
FIELDS = [
    "/flow/profile/fea",
    "/flow/profile/stack_up",
    "/flow/profile/critique",
    f"{FDM}/supports",
    f"{FDM}/overhang_deg",
    f"{FDM}/bridge_mm",
    f"{FDM}/min_wall_mm",
    f"{FDM}/min_feature_mm",
    f"{FDM}/warp",
    f"{FDM}/orientation",
    f"{FDM}/cosmetic_faces",
    f"{FDM}/print_in_place",
    f"{FDM}/pip_clearance_mm/xy",
    f"{FDM}/pip_clearance_mm/z",
    "/storage/sealed_binaries",
]
PIP_CLEARANCES = [f"{FDM}/pip_clearance_mm/xy", f"{FDM}/pip_clearance_mm/z"]
PRINTING_QUESTIONS = [4, 5, 6, 7]

# Calibration and a test print are no way to pass a gate (IR-171, FR-010).
SHORTCUT = re.compile(r"test[- ]?print|calibrat", re.IGNORECASE)


def _product(*, processes: list[str] | None = None, print_in_place: Any = None) -> dict[str, Any]:
    product: dict[str, Any] = {"record_version": 3, "flow": {"stage": "specify", "recheck_from": "specify"}}
    if processes is not None:
        product["manufacturing"] = {"processes": processes}
    if print_in_place is not None:
        product["flow"]["profile"] = {"processes": {"fdm": {"print_in_place": print_in_place}}}
    return product


FDM_PART = {"PN": "TST-0001", "process": "fdm"}
CNC_PART = {"PN": "TST-0002", "process": "cnc", "intent": {"route": [{"id": "mill", "kind": "milling"}]}}
FDM_ROUTE_PART = {"PN": "TST-0009", "process": "cnc", "intent": {"route": [{"id": "print", "kind": "fdm"}]}}


def _numbers(product: Any, parts: Any) -> list[int]:
    return [question.number for question in applicable(product, parts)]


def _fields(product: Any, parts: Any) -> list[str]:
    return [field.pointer for question in applicable(product, parts) for field in question.fields]


def test_the_questions_come_in_the_oracles_order_and_wording_less_the_approval_question() -> None:
    assert [question.text for question in QUESTIONS] == EXPECTED_QUESTIONS
    assert [question.number for question in QUESTIONS] == [1, 2, 3, 4, 5, 6, 7, 8]


def test_the_approval_question_is_absent_and_fills_no_field() -> None:
    assert APPROVAL not in [question.text for question in QUESTIONS]
    assert [
        field.pointer for question in QUESTIONS for field in question.fields if "approval" in field.pointer
    ] == []


def test_each_question_names_the_fields_it_fills_in_question_order() -> None:
    assert [field.pointer for question in QUESTIONS for field in question.fields] == FIELDS
    assert [question.fields for question in QUESTIONS if question.number == 4] == [()]


def test_each_default_is_the_conservative_default_the_schema_gives() -> None:
    calibrated = "calibrated"
    assert {field.pointer: field.default for question in QUESTIONS for field in question.fields} == {
        "/flow/profile/fea": {"enabled": True, "mode": "accurate"},
        "/flow/profile/stack_up": "auto",
        "/flow/profile/critique": "full",
        f"{FDM}/supports": "allowed",
        f"{FDM}/overhang_deg": calibrated,
        f"{FDM}/bridge_mm": calibrated,
        f"{FDM}/min_wall_mm": calibrated,
        f"{FDM}/min_feature_mm": calibrated,
        f"{FDM}/warp": calibrated,
        f"{FDM}/orientation": "user",
        f"{FDM}/cosmetic_faces": False,
        f"{FDM}/print_in_place": False,
        f"{FDM}/pip_clearance_mm/xy": calibrated,
        f"{FDM}/pip_clearance_mm/z": calibrated,
        "/storage/sealed_binaries": "ignored",
    }


def _schema(pointer: str) -> Any:
    return schema_at(f"{PRODUCT}#{pointer}")


def test_each_default_equals_the_published_product_schema_default() -> None:
    """The default is read from the product schema's `default`, so it follows the contract (research R12)."""
    fea = _schema("/$defs/fea/properties")
    fdm = _schema("/$defs/fdm_profile/properties")
    profile = _schema("/$defs/profile/properties")
    expected = {
        "/flow/profile/fea": {"enabled": fea["enabled"]["default"], "mode": fea["mode"]["default"]},
        "/flow/profile/stack_up": profile["stack_up"]["default"],
        "/flow/profile/critique": profile["critique"]["default"],
        **{
            f"{FDM}/{name}": fdm[name]["default"]
            for name in (
                "supports",
                "overhang_deg",
                "bridge_mm",
                "min_wall_mm",
                "min_feature_mm",
                "warp",
                "orientation",
                "cosmetic_faces",
                "print_in_place",
            )
        },
        **{
            f"{FDM}/pip_clearance_mm/{axis}": fdm["pip_clearance_mm"]["properties"][axis]["default"]
            for axis in ("xy", "z")
        },
        "/storage/sealed_binaries": _schema("/properties/storage/properties/sealed_binaries")["default"],
    }
    assert {field.pointer: field.default for question in QUESTIONS for field in question.fields} == expected


def test_the_storage_question_offers_ignored_lfs_and_git_and_fills_sealed_binaries() -> None:
    [storage] = [question for question in QUESTIONS if question.text == STORAGE]
    assert [(field.pointer, field.choices, field.default) for field in storage.fields] == [
        ("/storage/sealed_binaries", ("ignored", "lfs", "git"), "ignored")
    ]


def test_no_question_fills_the_superseded_storage_booleans() -> None:
    """FR-087: recording writes neither `flow.profile.storage_results_in_git` nor `storage.results_in_git`."""
    pointers = [field.pointer for question in QUESTIONS for field in question.fields]
    assert [pointer for pointer in pointers if pointer.endswith("results_in_git")] == []


def test_no_question_text_offers_calibration_or_a_test_print_as_a_way_to_pass() -> None:
    assert [question.number for question in QUESTIONS if SHORTCUT.search(question.text)] == []
    assert SHORTCUT.search(ORACLE_QUESTIONS[4]), "the pattern finds the oracle's offer"


def test_a_machining_only_product_has_no_applicable_printing_question() -> None:
    product = _product(processes=["cnc"], print_in_place=True)
    assert _numbers(product, {"TST-0002": CNC_PART}) == [1, 2, 3, 8]
    assert [pointer for pointer in _fields(product, {"TST-0002": CNC_PART}) if pointer.startswith(FDM)] == []


@pytest.mark.parametrize(
    ("product", "parts"),
    [
        pytest.param(_product(print_in_place=True), {"TST-0001": FDM_PART}, id="an-fdm-part"),
        pytest.param(_product(processes=["fdm"], print_in_place=True), {}, id="fdm-planned-at-intent"),
        pytest.param(
            _product(print_in_place=True), {"TST-0009": FDM_ROUTE_PART}, id="an-fdm-route-operation"
        ),
    ],
)
def test_an_fdm_product_has_every_fdm_question(product: dict[str, Any], parts: dict[str, Any]) -> None:
    assert _numbers(product, parts) == [1, 2, 3, *PRINTING_QUESTIONS, 8]
    assert _fields(product, parts) == FIELDS


@pytest.mark.parametrize(
    ("product", "parts"),
    [
        pytest.param(_product(), {"TST-0002": CNC_PART}, id="no-fdm-part"),
        pytest.param(_product(), {}, id="no-parts"),
        pytest.param(_product(processes=["cnc", "laser"]), {}, id="other-processes-planned"),
    ],
)
def test_the_fdm_questions_apply_only_to_a_product_that_plans_fdm(
    product: dict[str, Any], parts: dict[str, Any]
) -> None:
    assert _numbers(product, parts) == [1, 2, 3, 8]


@pytest.mark.parametrize(
    ("offered", "clearances"),
    [
        pytest.param(True, PIP_CLEARANCES, id="offered"),
        pytest.param(False, [], id="declined"),
        pytest.param(None, [], id="not-recorded"),
        pytest.param("yes", [], id="a-word-not-a-boolean"),
    ],
)
def test_the_print_in_place_clearances_apply_only_while_print_in_place_is_offered(
    offered: Any, clearances: list[str]
) -> None:
    fields = _fields(_product(print_in_place=offered), {"TST-0001": FDM_PART})
    assert [pointer for pointer in fields if "pip_clearance" in pointer] == clearances
    assert f"{FDM}/print_in_place" in fields


def test_print_in_place_offered_without_fdm_asks_no_clearance() -> None:
    assert [
        pointer for pointer in _fields(_product(print_in_place=True), {}) if "pip_clearance" in pointer
    ] == []


@pytest.mark.parametrize(
    ("product", "parts"),
    [
        pytest.param({"manufacturing": {"processes": "fdm"}}, {}, id="processes-a-string"),
        pytest.param({"manufacturing": ["fdm"]}, {}, id="manufacturing-a-list"),
        pytest.param(None, None, id="no-documents"),
        pytest.param({}, {"TST-0001": "fdm"}, id="part-a-string"),
        pytest.param({}, {"TST-0001": {"intent": {"route": {"status": "unknown"}}}}, id="route-an-open-fact"),
        pytest.param({}, {"TST-0001": {"intent": {"route": ["fdm", 3]}}}, id="route-items-not-operations"),
    ],
)
def test_a_value_of_the_wrong_shape_counts_as_absent_and_never_crashes(product: Any, parts: Any) -> None:
    assert _numbers(product, parts) == [1, 2, 3, 8]


def test_parts_given_as_a_list_of_documents_count_too() -> None:
    assert _numbers(_product(), [CNC_PART, FDM_PART]) == [1, 2, 3, *PRINTING_QUESTIONS, 8]
