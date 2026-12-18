# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel contracts of spec 016 (K1, bead bhn-bam64): the kernel hook bodies in provider/protocol 1.4.0,
record/part-build, kernel/settings and model/diff, each 0.1.0 provisional (plan.md, Contracts; data-model.md).
The hook params and results stay the hook-base unions (the 2026-12-16 ruling for cad-app/unfold), so the bodies
are the `input` and `output` definitions these tests judge."""

from __future__ import annotations

import copy
import json
import shutil
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from ajv_support import ajv_verdicts
from benchhand_contracts import violations
from benchhand_contracts.models.kernel.settings_schema import KernelSettings
from benchhand_contracts.models.model.diff_schema import VersionDiffResult
from benchhand_contracts.models.provider.protocol_schema import KernelBuildInput, KernelInspectInput
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord

CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
PROTOCOL = f"{CONTRACTS}provider/protocol.schema.json"
PART_BUILD = f"{CONTRACTS}record/part-build.schema.json"
SETTINGS = f"{CONTRACTS}kernel/settings.schema.json"
DIFF = f"{CONTRACTS}model/diff.schema.json"
ROOT = Path(__file__).resolve().parents[1]
VALIDATORS = ROOT / "ui/shared/contracts"
VERSIONING = ROOT / "docs/contract/versioning.md"

KERNEL_DEFINITIONS = (
    "KernelFileRef",
    "KernelRuntime",
    "KernelBuildInput",
    "KernelBuildPartsInput",
    "KernelPartRequest",
    "KernelBuildAssembleInput",
    "PartGeometry",
    "ExportTree",
    "ExportTreeNode",
    "ExportTreeLeaf",
    "KernelBuildOutput",
    "KernelBuildPartsOutput",
    "KernelPartResult",
    "KernelBuildAssembleOutput",
    "KernelStagedVersion",
    "KernelExportInput",
    "KernelExportOutput",
    "KernelInspectInput",
    "KernelPartRef",
    "KernelFaceRef",
    "KernelPointRef",
    "KernelMeasureInput",
    "KernelSectionInput",
    "KernelMassPropsInput",
    "KernelInterferenceInput",
    "KernelInspectPartsInput",
    "KernelStepQueryInput",
    "KernelDiffInput",
    "KernelMeasureOutput",
    "KernelSectionOutput",
    "KernelMassPropsOutput",
    "KernelInterferenceOutput",
    "KernelInspectPartsOutput",
    "KernelStepQueryOutput",
    "KernelDiffOutput",
    "KernelQueryInvalidOutput",
)
OPERATION_INPUTS = {
    "measure": "KernelMeasureInput",
    "section": "KernelSectionInput",
    "mass_props": "KernelMassPropsInput",
    "interference": "KernelInterferenceInput",
    "inspect": "KernelInspectPartsInput",
    "step_query": "KernelStepQueryInput",
    "diff": "KernelDiffInput",
}
VERSION_OPERATIONS = (
    "KernelMeasureInput",
    "KernelSectionInput",
    "KernelMassPropsInput",
    "KernelInterferenceInput",
)
OUTPUTS = (
    "KernelBuildPartsOutput",
    "KernelBuildAssembleOutput",
    "KernelExportOutput",
    "KernelMeasureOutput",
    "KernelSectionOutput",
    "KernelMassPropsOutput",
    "KernelInterferenceOutput",
    "KernelInspectPartsOutput",
    "KernelStepQueryOutput",
    "KernelDiffOutput",
    "KernelQueryInvalidOutput",
)


def _schema(rel_path: str) -> dict[str, Any]:
    return json.loads(files("benchhand_contracts").joinpath(f"schemas/{rel_path}").read_text())


def _protocol() -> dict[str, Any]:
    return _schema("provider/protocol.schema.json")


def _def(name: str) -> str:
    return f"{PROTOCOL}#/$defs/{name}"


def _example(name: str, index: int = 0) -> dict[str, Any]:
    return copy.deepcopy(_protocol()["$defs"][name]["examples"][index])


def _paths(schema_id: str, instance: Any) -> list[tuple[str, str]]:
    return [(each.pointer, each.schema_path) for each in violations(schema_id, instance)]


def _new_contract_examples() -> list[tuple[str, str, dict[str, Any]]]:
    """Every example of the three new contracts, at the root and in each $defs entry."""
    found = []
    for rel_path, schema_id in (
        ("record/part-build.schema.json", PART_BUILD),
        ("kernel/settings.schema.json", SETTINGS),
        ("model/diff.schema.json", DIFF),
    ):
        schema = _schema(rel_path)
        found += [(schema_id, "", each) for each in schema["examples"]]
        for name, body in schema.get("$defs", {}).items():
            found += [(schema_id, f"#/$defs/{name}", each) for each in body.get("examples", [])]
    return found


# ---- versions and the versioning doc --------------------------------------------------------------------


def test_the_protocol_is_at_1_4_0_and_the_three_new_contracts_are_provisional_at_0_1_0() -> None:
    assert (_protocol()["x-version"], _protocol()["x-protocol-version"]) == ("1.4.0", 1)
    for rel_path in (
        "record/part-build.schema.json",
        "kernel/settings.schema.json",
        "model/diff.schema.json",
    ):
        schema = _schema(rel_path)
        assert (schema["x-version"], schema["x-status"]) == ("0.1.0", "provisional")


def test_the_versioning_doc_lists_the_protocol_bump_and_the_three_new_contracts() -> None:
    doc = VERSIONING.read_text(encoding="utf-8")
    assert "`provider/protocol.schema.json` 1.4.0 gives the three `kernel` hooks their bodies" in doc
    assert "`model/diff.schema.json` (version `0.1.0`) is provisional." in doc
    assert "`record/part-build.schema.json` (version `0.1.0`) is provisional." in doc
    assert "`kernel/settings.schema.json` (version `0.1.0`) is provisional." in doc


# ---- every example validates ----------------------------------------------------------------------------


@pytest.mark.parametrize("name", KERNEL_DEFINITIONS)
def test_every_kernel_definition_of_the_protocol_has_examples_and_each_validates(name: str) -> None:
    examples = _protocol()["$defs"][name]["examples"]
    assert examples
    assert [_paths(_def(name), each) for each in examples] == [[] for _ in examples]


@pytest.mark.parametrize(
    ("schema_id", "where", "example"),
    _new_contract_examples(),
    ids=[f"{s.rsplit('/', 1)[1]}{w}-{i}" for i, (s, w, _) in enumerate(_new_contract_examples())],
)
def test_every_example_of_part_build_settings_and_diff_validates(
    schema_id: str, where: str, example: dict[str, Any]
) -> None:
    assert _paths(f"{schema_id}{where}", example) == []


def test_the_root_examples_load_into_the_generated_models() -> None:
    record = PartBuildRecord.model_validate(_schema("record/part-build.schema.json")["examples"][0])
    assert (record.pn, record.glb.faces, record.readback.agreement.value) == ("LMP-0003", 42, "agree")
    diff = VersionDiffResult.model_validate(_schema("model/diff.schema.json")["examples"][1])
    assert [row.model_dump(mode="json")["state"] for row in diff.parts] == ["changed", "unknown", "error"]
    assert diff.complete is False


def test_an_empty_kernel_table_takes_the_three_defaults() -> None:
    settings = KernelSettings.model_validate({})
    assert (settings.build_workers, settings.diff_time_budget_s, settings.diff_reply_headroom_s) == (4, 30, 5)


@pytest.mark.parametrize("field", ["build_workers", "diff_time_budget_s", "diff_reply_headroom_s"])
def test_a_kernel_setting_below_its_minimum_of_one_is_refused(field: str) -> None:
    assert _paths(SETTINGS, {field: 0}) == [(f"/{field}", f"{SETTINGS}#/properties/{field}/minimum")]


# ---- kernel/build ---------------------------------------------------------------------------------------


def test_kernel_build_accepts_a_parts_and_an_assemble_example() -> None:
    examples = _protocol()["$defs"]["KernelBuildInput"]["examples"]
    assert [each["stage"] for each in examples] == ["parts", "assemble"]
    assert [_paths(_def("KernelBuildInput"), each) for each in examples] == [[], []]
    assert [type(KernelBuildInput.model_validate(each).root).__name__ for each in examples] == [
        "KernelBuildPartsInput",
        "KernelBuildAssembleInput",
    ]


@pytest.mark.parametrize("index", [0, 1], ids=["parts", "assemble"])
def test_kernel_build_refuses_an_unknown_stage(index: int) -> None:
    unknown = {**_example("KernelBuildInput", index), "stage": "repair"}
    assert _paths(_def("KernelBuildInput"), unknown) == [("", f"{_def('KernelBuildInput')}/oneOf")]


def test_kernel_build_refuses_a_parts_request_with_no_part() -> None:
    empty = {**_example("KernelBuildPartsInput"), "parts": []}
    assert _paths(_def("KernelBuildPartsInput"), empty) == [
        ("/parts", f"{_def('KernelBuildPartsInput')}/properties/parts/minItems")
    ]


def test_an_assemble_leaf_names_its_part_and_carries_no_path() -> None:
    leaf = {**_example("ExportTreeLeaf"), "step": "/work/lamp/out/LMP-0003.step"}
    assert _paths(_def("ExportTreeLeaf"), leaf) == [("", f"{_def('ExportTreeLeaf')}/additionalProperties")]


def test_a_placement_is_sixteen_numbers() -> None:
    leaf = _example("ExportTreeLeaf")
    leaf["placement"] = leaf["placement"][:12]
    assert _paths(_def("ExportTreeLeaf"), leaf) == [
        ("/placement", f"{_def('ExportTreeLeaf')}/properties/placement/minItems")
    ]


def test_a_failed_part_carries_its_error_and_no_record() -> None:
    failed = _example("KernelPartResult")
    assert failed["error"] == {
        "code": "kernel.model_raised",
        "message": "ValueError: fillet radius 3.0 mm is larger than the edge allows",
        "file": "design/parts/LMP-0005/model.py",
        "line": 42,
    }
    without_error = {key: value for key, value in failed.items() if key != "error"}
    assert _paths(_def("KernelPartResult"), without_error) == [
        ("", f"{_def('KernelPartResult')}/then/required")
    ]
    with_record = {**failed, "record": "LMP-0005.build.json"}
    assert _paths(_def("KernelPartResult"), with_record) == [("", f"{_def('KernelPartResult')}/then/not")]


def test_a_passed_part_carries_its_record_and_no_error() -> None:
    passed = _example("KernelBuildPartsOutput")["parts"][0]
    assert _paths(_def("KernelPartResult"), passed) == []
    without_record = {key: value for key, value in passed.items() if key != "record"}
    assert _paths(_def("KernelPartResult"), without_record) == [
        ("", f"{_def('KernelPartResult')}/else/required")
    ]
    with_error = {**passed, "error": {"code": "kernel.worker_died", "message": "exited"}}
    assert _paths(_def("KernelPartResult"), with_error) == [("", f"{_def('KernelPartResult')}/else/not")]


def test_a_part_result_names_the_three_kernel_error_codes_among_its_examples() -> None:
    parts = [
        *_protocol()["$defs"]["KernelPartResult"]["examples"],
        *_example("KernelBuildPartsOutput")["parts"],
    ]
    codes = {each["error"]["code"] for each in parts if "error" in each}
    assert {"kernel.glb_disagrees", "kernel.agreement_unknown", "kernel.worker_died"} <= codes


# ---- each result states its coverage and its kernel, version and pins ------------------------------------


@pytest.mark.parametrize("name", ["KernelBuildResult", "KernelExportResult", "KernelInspectResult"])
def test_each_kernel_hook_result_states_its_coverage(name: str) -> None:
    assert _paths(_def(name), {"artifacts": [], "output": {}}) == [("", f"{_def('HookResultBase')}/required")]


@pytest.mark.parametrize("name", OUTPUTS)
def test_each_kernel_output_states_its_kernel(name: str) -> None:
    output = {key: value for key, value in _example(name).items() if key != "kernel"}
    assert _paths(_def(name), output) == [("", f"{_def(name)}/required")]


def test_the_kernel_of_a_result_names_its_version_and_every_pinned_distribution() -> None:
    runtime = _example("KernelRuntime")
    assert runtime["pins"] == [
        {"name": "build123d", "version": "0.9.1"},
        {"name": "bd_warehouse", "version": "0.4.0"},
        {"name": "bd_materials", "version": "0.2.6"},
    ]
    assert _paths(_def("KernelRuntime"), {**runtime, "pins": []}) == [
        ("/pins", f"{_def('KernelRuntime')}/properties/pins/minItems")
    ]
    without_version = {key: value for key, value in runtime.items() if key != "version"}
    assert _paths(_def("KernelRuntime"), without_version) == [("", f"{_def('KernelRuntime')}/required")]


# ---- kernel/export and kernel/inspect -------------------------------------------------------------------


def test_kernel_inspect_accepts_each_of_its_operations_diff_included() -> None:
    instances = {operation: _example(name) for operation, name in OPERATION_INPUTS.items()}
    assert [each["operation"] for each in instances.values()] == list(OPERATION_INPUTS)
    assert {operation: _paths(_def("KernelInspectInput"), each) for operation, each in instances.items()} == {
        operation: [] for operation in OPERATION_INPUTS
    }
    chosen = {
        operation: type(KernelInspectInput.model_validate(each).root).__name__
        for operation, each in instances.items()
    }
    assert chosen == OPERATION_INPUTS


def test_kernel_inspect_refuses_an_unknown_operation() -> None:
    unknown = {**_example("KernelInspectPartsInput"), "operation": "render"}
    assert _paths(_def("KernelInspectInput"), unknown) == [("", f"{_def('KernelInspectInput')}/oneOf")]


def test_an_export_request_without_geometry_is_refused() -> None:
    request = _example("KernelExportInput")
    del request["geometry"]
    assert _paths(_def("KernelExportInput"), request) == [("", f"{_def('KernelExportInput')}/required")]


@pytest.mark.parametrize("name", [*VERSION_OPERATIONS, "KernelInspectPartsInput"])
def test_an_inspect_request_without_geometry_is_refused(name: str) -> None:
    request = _example(name)
    del request["geometry"]
    assert _paths(_def("KernelInspectInput"), request) == [("", f"{_def(name)}/required")]


def test_a_step_query_without_select_is_refused() -> None:
    request = _example("KernelStepQueryInput")
    del request["select"]
    assert _paths(_def("KernelInspectInput"), request) == [("", f"{_def('KernelStepQueryInput')}/required")]


def test_a_diff_request_carries_its_pairs_and_a_budget_above_zero() -> None:
    request = _example("KernelDiffInput")
    assert _paths(_def("KernelDiffInput"), {**request, "budget_s": 0}) == [
        ("/budget_s", f"{_def('KernelDiffInput')}/properties/budget_s/exclusiveMinimum")
    ]
    del request["pairs"]
    assert _paths(_def("KernelDiffInput"), request) == [("", f"{_def('KernelDiffInput')}/required")]


def test_a_malformed_query_gives_one_query_invalid_finding_and_no_value() -> None:
    invalid = _example("KernelQueryInvalidOutput")
    assert _paths(_def("KernelInspectOutput"), invalid) == []
    assert _paths(_def("KernelInspectOutput"), {**invalid, "values": {"faces": 18}}) == [
        ("", f"{_def('KernelInspectOutput')}/oneOf")
    ]
    wrong_code = {**invalid, "invalid": {"code": "kernel.other", "message": "m"}}
    assert _paths(_def("KernelQueryInvalidOutput"), wrong_code) == [
        ("/invalid/code", f"{_def('KernelQueryInvalidOutput')}/properties/invalid/properties/code/const")
    ]


def test_the_diff_output_is_a_version_diff_result() -> None:
    output = _example("KernelDiffOutput")
    assert _paths(DIFF, output["diff"]) == []
    assert _protocol()["$defs"]["KernelDiffOutput"]["properties"]["diff"] == {
        "$ref": "../model/diff.schema.json"
    }


# ---- model/diff -----------------------------------------------------------------------------------------


def _diff(*rows: dict[str, Any], complete: bool) -> dict[str, Any]:
    return {"a": "v3", "b": "v4", "parts": list(rows), "budget_s": 25.0, "complete": complete}


VOLUMES = {"shared_mm3": 10.0, "a_only_mm3": 0.0, "b_only_mm3": 2.0}


def test_a_changed_row_without_its_volumes_is_refused() -> None:
    row = {"pn": "LMP-0003", "state": "changed", "method": "exact"}
    assert _paths(DIFF, _diff(row, complete=True)) == [("/parts/0", f"{DIFF}#/$defs/DiffRow/oneOf")]
    assert _paths(f"{DIFF}#/$defs/DiffExactRow", row) == [("", f"{DIFF}#/$defs/DiffExactRow/required")] * 3


def test_an_unknown_row_with_volumes_is_refused() -> None:
    row = {"pn": "LMP-0004", "state": "unknown", "method": "unknown", "reason": "budget", **VOLUMES}
    assert _paths(DIFF, _diff(row, complete=False)) == [("/parts/0", f"{DIFF}#/$defs/DiffRow/oneOf")]
    assert _paths(f"{DIFF}#/$defs/DiffUnknownRow", row) == [
        ("", f"{DIFF}#/$defs/DiffUnknownRow/additionalProperties")
    ]


def test_a_hash_row_carries_no_volume_and_never_says_changed() -> None:
    with_volumes = {"pn": "LMP-0001", "state": "unchanged", "method": "hash", **VOLUMES}
    assert _paths(f"{DIFF}#/$defs/DiffHashRow", with_volumes) == [
        ("", f"{DIFF}#/$defs/DiffHashRow/additionalProperties")
    ]
    changed = {"pn": "LMP-0001", "state": "changed", "method": "hash"}
    assert _paths(f"{DIFF}#/$defs/DiffHashRow", changed) == [
        ("/state", f"{DIFF}#/$defs/DiffHashRow/properties/state/enum")
    ]


def test_an_approximate_row_needs_its_pitch() -> None:
    row = {"pn": "LMP-0003", "state": "changed", "method": "approximate", **VOLUMES}
    assert _paths(f"{DIFF}#/$defs/DiffApproximateRow", row) == [
        ("", f"{DIFF}#/$defs/DiffApproximateRow/required")
    ]


EXACT = {"pn": "LMP-0003", "state": "changed", "method": "exact", **VOLUMES}
INCOMPLETE_ROWS = {
    "approximate": {
        "pn": "LMP-0003",
        "state": "changed",
        "method": "approximate",
        **VOLUMES,
        "pitch_mm": 0.5,
    },
    "unknown": {"pn": "LMP-0004", "state": "unknown", "method": "unknown", "reason": "provider_failed"},
    "error": {"pn": "LMP-0005", "state": "error", "method": "exact", "message": "BRepAlgoAPI_Cut failed"},
}


@pytest.mark.parametrize("kind", list(INCOMPLETE_ROWS))
def test_a_diff_with_an_approximate_unknown_or_error_row_is_not_complete(kind: str) -> None:
    rows = (EXACT, INCOMPLETE_ROWS[kind])
    assert _paths(DIFF, _diff(*rows, complete=False)) == []
    assert _paths(DIFF, _diff(*rows, complete=True)) == [
        ("/complete", f"{DIFF}#/then/properties/complete/const")
    ]


def test_a_diff_of_hash_and_exact_rows_only_is_complete() -> None:
    rows = ({"pn": "LMP-0001", "state": "unchanged", "method": "hash"}, EXACT)
    assert _paths(DIFF, _diff(*rows, complete=True)) == []
    assert _paths(DIFF, _diff(*rows, complete=False)) == [
        ("/complete", f"{DIFF}#/else/properties/complete/const")
    ]


def test_a_diff_result_holds_no_verdict() -> None:
    result = {**_diff(EXACT, complete=True), "verdict": "pass"}
    assert _paths(DIFF, result) == [("", f"{DIFF}#/additionalProperties")]


# ---- record/part-build ----------------------------------------------------------------------------------


def _record(index: int = 0) -> dict[str, Any]:
    return copy.deepcopy(_schema("record/part-build.schema.json")["examples"][index])


def test_a_staged_part_build_record_agrees_or_is_unknown_and_never_disagrees() -> None:
    assert [_record(index)["readback"]["agreement"] for index in (0, 1)] == ["agree", "unknown"]
    record = _record()
    record["readback"]["agreement"] = "disagree"
    assert _paths(PART_BUILD, record) == [
        ("/readback/agreement", f"{PART_BUILD}#/properties/readback/properties/agreement/enum")
    ]


def test_a_step_output_needs_its_data_sha256_and_another_output_refuses_one() -> None:
    output = f"{PART_BUILD}#/$defs/PartBuildOutput"
    step = {"path": "parts/LMP-0003.step", "sha256": "9" * 64}
    assert _paths(output, step) == [("", f"{output}/then/required")]
    glb = {"path": "parts/LMP-0003.glb", "sha256": "9" * 64, "step_data_sha256": "6" * 64}
    assert _paths(output, glb) == [("", f"{output}/else/not")]


def test_the_glb_layout_gives_the_face_count_and_the_face_and_edge_nodes() -> None:
    assert _record()["glb"] == {"faces": 42, "faces_node": 0, "edges": 96, "edges_node": 1}
    record = _record()
    del record["glb"]["edges_node"]
    assert _paths(PART_BUILD, record) == [("/glb", f"{PART_BUILD}#/$defs/PartBuildGlbLayout/required")]


def test_a_record_without_a_part_key_is_valid_and_one_with_an_open_report_is_too() -> None:
    record = _record()
    del record["part_key"]
    record["report"] = {"arm_length_mm": 120.0, "notes": ["a", "b"]}
    assert _paths(PART_BUILD, record) == []


# ---- the generated TypeScript validators agree ----------------------------------------------------------


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
def test_the_ajv_validators_agree_with_the_schemas() -> None:
    record = _record()
    disagree = _record()
    disagree["readback"]["agreement"] = "disagree"
    assert ajv_verdicts(VALIDATORS / "record/part-build.validate.js", [record, disagree]) == [True, False]
    unknown_with_volumes = {
        "pn": "LMP-0004",
        "state": "unknown",
        "method": "unknown",
        "reason": "budget",
        **VOLUMES,
    }
    assert ajv_verdicts(
        VALIDATORS / "model/diff.validate.js",
        [
            _diff(EXACT, complete=True),
            _diff(unknown_with_volumes, complete=False),
            _diff(EXACT, complete=False),
        ],
    ) == [True, False, False]
    assert ajv_verdicts(VALIDATORS / "kernel/settings.validate.js", [{}, {"build_workers": 0}]) == [
        True,
        False,
    ]
