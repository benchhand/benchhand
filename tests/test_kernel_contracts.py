# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel contracts of spec 016 (K1, bead bhn-bam64): the kernel hook bodies in provider/protocol 1.5.0,
record/part-build, kernel/settings and model/diff, each 0.1.0 provisional (plan.md, Contracts; data-model.md as
amended on the spec's analyze branch). The hook params and results stay the hook-base unions (the 2026-12-16
ruling for cad-app/unfold), so the bodies are the `input` and `output` definitions these tests judge."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from ajv_support import CALLS, VALIDATORS, ajv_verdicts, needs_ajv, run_ajv
from benchhand.flags import FLAGS, FLAGS_FILE
from benchhand.flags import KERNEL_TOOLS as KERNEL_TOOLS_FLAG
from benchhand_contracts import Finding, kernel_tree_bounds, violations
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.kernel.settings_schema import KernelSettings
from benchhand_contracts.models.model.diff_schema import VersionDiffResult
from benchhand_contracts.models.provider.protocol_schema import KernelBuildInput, KernelInspectInput
from benchhand_contracts.models.record.part_build_schema import PartBuildRecord
from benchhand_contracts.models.tool.descriptor_schema import ToolDescriptor
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.middleware import (
    CallContext,
    CallState,
    JobServicePort,
    NoJobService,
    OneShotSession,
    ProjectSession,
    Surface,
    ToolRegistry,
    build_chain,
)
from benchhand_core.middleware.descriptors import DeclaredTool, check_descriptors, defined_flags
from benchhand_core.providers import ProviderHost
from jsonschema import Draft202012Validator

CONTRACTS = "https://benchhand.dev/contracts/"
PROTOCOL = f"{CONTRACTS}provider/protocol.schema.json"
PART_BUILD = f"{CONTRACTS}record/part-build.schema.json"
SETTINGS = f"{CONTRACTS}kernel/settings.schema.json"
DIFF = f"{CONTRACTS}model/diff.schema.json"
ROOT = Path(__file__).resolve().parents[1]
HISTORY_PAGES = ROOT / "docs/contract/generated/versions"
STANDALONE = ("record/part-build", "kernel/settings", "model/diff")

KERNEL_DEFINITIONS = (
    "KernelFileRef",
    "KernelIdentity",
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
    "KernelPartDiagnostics",
    "KernelPartResult",
    "KernelBuildAssembleOutput",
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
    "KernelWallThicknessInput",
    "KernelJointSweepInput",
    "KernelSweepJoint",
    "KernelSweepFit",
    "KernelToolReachInput",
    "KernelReach",
    "KernelReachEnvelopeFile",
    "KernelMountDistanceInput",
    "KernelMountPoint",
    "KernelStepQueryInput",
    "KernelStepFaces",
    "KernelStepBounds",
    "KernelStepDistance",
    "KernelStepFace",
    "KernelStepFaceList",
    "KernelStepFeatures",
    "KernelDiffInput",
    "KernelDiffPair",
    "KernelMeasureOutput",
    "KernelSectionOutput",
    "KernelMassPropsOutput",
    "KernelInterferenceOutput",
    "KernelInspectPartsOutput",
    "KernelWallThicknessPart",
    "KernelWallThicknessOutput",
    "KernelJointSweepOutput",
    "KernelSweepRun",
    "KernelSweepPass",
    "KernelSweepFail",
    "KernelSweepBoundary",
    "KernelSweepUnknown",
    "KernelSweepFixed",
    "KernelToolReachOutput",
    "KernelReachRun",
    "KernelReachWalk",
    "KernelReachInterval",
    "KernelReachClearInterval",
    "KernelReachPass",
    "KernelReachFail",
    "KernelReachUnbounded",
    "KernelReachBudget",
    "KernelMountDistanceOutput",
    "KernelMountMeasure",
    "KernelMountSide",
    "KernelStepQueryOutput",
    "KernelStepFacesValue",
    "KernelStepBoundsValue",
    "KernelStepDistanceValue",
    "KernelStepFaceListValue",
    "KernelStepFeaturesValue",
    "KernelDiffOutput",
    "KernelQueryInvalidOutput",
    "KernelDrawSheetInput",
    "KernelSheetTitle",
    "KernelDrawSheetOutput",
    "KernelSheetRefused",
)
OPERATION_INPUTS = {
    "measure": "KernelMeasureInput",
    "section": "KernelSectionInput",
    "mass_props": "KernelMassPropsInput",
    "interference": "KernelInterferenceInput",
    "inspect": "KernelInspectPartsInput",
    "wall_thickness": "KernelWallThicknessInput",
    "joint_sweep": "KernelJointSweepInput",
    "tool_reach": "KernelToolReachInput",
    "mount_distance": "KernelMountDistanceInput",
    "step_query": "KernelStepQueryInput",
    "diff": "KernelDiffInput",
    "draw_sheet": "KernelDrawSheetInput",
}
VERSION_OPERATIONS = (
    "KernelMeasureInput",
    "KernelSectionInput",
    "KernelMassPropsInput",
    "KernelInterferenceInput",
    "KernelWallThicknessInput",
    "KernelJointSweepInput",
    "KernelToolReachInput",
    "KernelMountDistanceInput",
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
    "KernelWallThicknessOutput",
    "KernelJointSweepOutput",
    "KernelToolReachOutput",
    "KernelMountDistanceOutput",
    "KernelStepQueryOutput",
    "KernelDiffOutput",
    "KernelQueryInvalidOutput",
    "KernelDrawSheetOutput",
)
TREE_LEAF = {"occurrence": "arm", "pn": "LMP-0003", "placement": [0.0] * 16}
PINS = [{"name": "build123d", "version": "0.9.1"}, {"name": "bd_warehouse", "version": "0.4.0"}]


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


def _fixture(stem: str) -> list[dict[str, Any]]:
    return json.loads(files("benchhand_contracts").joinpath(f"examples/{stem}.examples.json").read_text())[
        "cases"
    ]


@pytest.mark.parametrize(
    "rel_path", ["record/part-build.schema.json", "kernel/settings.schema.json", "model/diff.schema.json"]
)
def test_the_three_new_contracts_of_spec_016_are_provisional(rel_path: str) -> None:
    assert _schema(rel_path)["x-status"] == "provisional"


# ---- every example validates, and every generated invalid fixture is refused ---------------------------


def _object_definitions() -> list[str]:
    """Every object shape of the generated protocol schema, so a new one is a case without being listed."""
    return sorted(name for name, body in _protocol()["$defs"].items() if body.get("type") == "object")


@pytest.mark.parametrize("name", _object_definitions())
def test_every_object_definition_of_the_protocol_has_examples_and_each_validates(name: str) -> None:
    examples = _protocol()["$defs"][name].get("examples", [])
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


FIXTURE_CASES = {
    "record/part-build": [
        PART_BUILD,
        f"{PART_BUILD}#/$defs/PartBuildOutput",
        f"{PART_BUILD}#/$defs/PartBuildMetrics",
        f"{PART_BUILD}#/$defs/PartBuildSolid",
        f"{PART_BUILD}#/$defs/PartBuildGlbLayout",
    ],
    "kernel/settings": [SETTINGS],
    "model/diff": [
        DIFF,
        *(
            f"{DIFF}#/$defs/{name}"
            for name in (
                "DiffInput",
                "DiffUnchangedRow",
                "DiffExactRow",
                "DiffApproximateRow",
                "DiffPresenceRow",
                "DiffUnknownRow",
                "DiffErrorRow",
            )
        ),
    ],
}


def test_every_generated_fixture_of_the_three_new_contracts_keeps_its_verdict() -> None:
    """The conformance fixtures `task contracts` generates for each definition with examples: every valid one is
    accepted and every invalid one, a mutation of an example, refused."""
    assert {stem: [case["schema_id"] for case in _fixture(stem)] for stem in STANDALONE} == FIXTURE_CASES
    for case in (case for stem in STANDALONE for case in _fixture(stem)):
        assert case["invalid"], case["schema_id"]
        assert [_paths(case["schema_id"], each) for each in case["valid"]] == [[] for _ in case["valid"]]
        refused = [bool(violations(case["schema_id"], each["instance"])) for each in case["invalid"]]
        assert refused == [True] * len(case["invalid"]), case["schema_id"]


def _validator_of(schema_id: str) -> tuple[str, str]:
    root, _, pointer = schema_id.partition("#/$defs/")
    module = VALIDATORS / root.removeprefix(CONTRACTS).replace(".schema.json", ".validate.js")
    return module.as_uri(), f"validate{pointer}" if pointer else "validate"


@needs_ajv
def test_the_ajv_validators_give_every_generated_fixture_of_the_three_new_contracts_the_same_verdict() -> (
    None
):
    calls, expected = [], []
    for case in (case for stem in STANDALONE for case in _fixture(stem)):
        assert case["schema_id"] in FIXTURE_CASES[case["schema_id"].removeprefix(CONTRACTS).split(".")[0]]
        module, name = _validator_of(case["schema_id"])
        calls += [[module, name, each] for each in case["valid"]]
        calls += [[module, name, each["instance"]] for each in case["invalid"]]
        expected += [True] * len(case["valid"]) + [False] * len(case["invalid"])
    assert run_ajv(CALLS, calls) == expected


def test_the_root_examples_load_into_the_generated_models() -> None:
    record = PartBuildRecord.model_validate(_schema("record/part-build.schema.json")["examples"][0])
    assert (record.pn, record.glb.faces, record.readback.agreement.value) == ("LMP-0003", 42, "agree")
    diff = VersionDiffResult.model_validate(_schema("model/diff.schema.json")["examples"][1])
    assert [row.model_dump(mode="json")["state"] for row in diff.parts] == ["changed", "unknown", "error"]
    assert diff.complete is False


def test_an_empty_kernel_table_takes_the_defaults() -> None:
    settings = KernelSettings.model_validate({})
    assert (settings.build_workers, settings.diff_time_budget_s, settings.diff_reply_headroom_s) == (4, 30, 5)
    assert (settings.source_max_files, settings.source_max_bytes) == (4096, 268435456)


@pytest.mark.parametrize(
    "field",
    [
        "build_workers",
        "diff_time_budget_s",
        "diff_reply_headroom_s",
        "source_max_files",
        "source_max_bytes",
    ],
)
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


def test_an_interference_request_and_its_result_name_occurrences_by_instance_path() -> None:
    """The occurrences and the pairs of an interference, asked and answered, take an instance path (M3.3b), so a
    subassembly placed twice gives two names, and a bare id still does."""
    request = _example("KernelInterferenceInput")
    request["occurrences"][0]["occurrence"] = "arm-l/ring"
    request["pairs"] = [{"a": "arm-l/ring", "b": "arm-r/ring"}]
    assert _paths(_def("KernelInterferenceInput"), request) == []
    request["pairs"] = [{"a": "arm-l/", "b": "arm-r/ring"}]
    assert [where for where, _ in _paths(_def("KernelInterferenceInput"), request)] == ["/pairs/0/a"]
    answer = _example("KernelInterferenceOutput")
    answer["values"]["pairs"][0]["a"] = "arm-l/ring"
    assert _paths(_def("KernelInterferenceOutput"), answer) == []


def test_an_interference_pair_lists_its_components_with_their_bounds() -> None:
    answer = _example("KernelInterferenceOutput")
    del answer["values"]["pairs"][0]["components"]
    assert [where for where, _ in _paths(_def("KernelInterferenceOutput"), answer)] == ["/values/pairs/0"]
    answer = _example("KernelInterferenceOutput")
    answer["values"]["pairs"][0]["components"][0]["bbox"]["min"] = [0.0, 0.0]
    assert [where for where, _ in _paths(_def("KernelInterferenceOutput"), answer)] == [
        "/values/pairs/0/components/0/bbox/min"
    ]


def test_a_placement_is_sixteen_numbers() -> None:
    leaf = _example("ExportTreeLeaf")
    leaf["placement"] = leaf["placement"][:12]
    assert _paths(_def("ExportTreeLeaf"), leaf) == [
        ("/placement", f"{_def('ExportTreeLeaf')}/properties/placement/minItems")
    ]


def test_a_leaf_role_is_one_of_the_roles_a_viewer_knows() -> None:
    leaf = {**TREE_LEAF, "role": "buy"}
    assert _paths(_def("ExportTreeLeaf"), leaf) == []
    assert [where for where, _ in _paths(_def("ExportTreeLeaf"), {**leaf, "role": "product"})] == ["/role"]


def _node(key: str, *children: dict[str, Any]) -> dict[str, Any]:
    return {"key": key, "label": key.title(), "hidden": False, "children": list(children)}


def _chain(depth: int) -> dict[str, Any]:
    """A root whose one leaf sits `depth` levels below it, under depth - 1 nested nodes."""
    node = TREE_LEAF
    for level in range(depth - 1, 0, -1):
        node = _node(f"group-{level}", node)
    return _node("product", node)


def _tree_bounds() -> tuple[int, int]:
    node = _protocol()["$defs"]["ExportTreeNode"]
    return node["x-max-depth"], node["x-max-nodes"]


def test_a_tree_node_nests_its_children_each_a_node_or_a_leaf() -> None:
    scene = _example("KernelBuildAssembleInput")["trees"][0]["scene"]
    assert [each.get("key") or each["occurrence"] for each in scene["children"]] == ["arm-lower", "context"]
    context = scene["children"][1]
    assert (context["hidden"], [each["occurrence"] for each in context["children"]]) == (True, ["desk"])
    assert _paths(_def("ExportTreeNode"), scene) == []
    flat = {key: value for key, value in scene.items() if key != "children"}
    flat["descendants"] = [{"depth": 1, **TREE_LEAF}]
    assert _paths(_def("ExportTreeNode"), flat) == [
        ("", f"{_def('ExportTreeNode')}/required"),
        ("", f"{_def('ExportTreeNode')}/additionalProperties"),
    ]
    with_depth = _node("product", {"depth": 1, **TREE_LEAF})
    assert _paths(_def("ExportTreeNode"), with_depth) == [("/children/0", f"{_def('ExportTreeChild')}/oneOf")]


def test_a_tree_states_its_depth_and_node_bounds_in_its_schema() -> None:
    node = _protocol()["$defs"]["ExportTreeNode"]
    assert _tree_bounds() == (288, 20000)
    for phrase in (
        "nest at most 288 deep",
        "(x-max-depth)",
        "at most 20,000 nodes and leaves",
        "(x-max-nodes)",
    ):
        assert phrase in node["description"], phrase
    assert node["properties"]["children"]["maxItems"] == 20000


def _wide(nodes: int) -> dict[str, Any]:
    """A tree of `nodes` nodes and leaves, the root included: one group of leaves under the root."""
    return _node("scene", _node("context", *[TREE_LEAF] * (nodes - 2)))


def test_a_tree_at_its_depth_bound_and_one_at_its_node_bound_are_accepted() -> None:
    max_depth, max_nodes = _tree_bounds()
    assert _paths(_def("ExportTreeNode"), _chain(max_depth)) == []
    assert _paths(_def("ExportTreeNode"), _wide(max_nodes)) == []
    request = _example("KernelBuildAssembleInput")
    request["trees"][0]["product"] = _chain(max_depth)
    request["trees"][0]["scene"] = _wide(max_nodes)
    assert _paths(_def("KernelBuildAssembleInput"), request) == []


def test_the_tree_bounds_check_accepts_a_tree_at_its_depth_bound_and_one_at_its_node_bound() -> None:
    max_depth, max_nodes = _tree_bounds()
    assert kernel_tree_bounds(_chain(max_depth)) is None
    assert kernel_tree_bounds(_wide(max_nodes)) is None
    assert kernel_tree_bounds(_example("KernelBuildAssembleInput")["trees"][0]["scene"]) is None


def test_the_tree_bounds_check_refuses_a_tree_of_depth_289_that_the_schema_accepts() -> None:
    max_depth, _ = _tree_bounds()
    deep = _chain(max_depth + 1)
    assert _paths(_def("ExportTreeNode"), deep) == []
    assert kernel_tree_bounds(deep) == "the tree nests deeper than 288 levels"


def test_the_tree_bounds_check_refuses_a_tree_of_20001_nodes_across_two_levels_that_the_schema_accepts() -> (
    None
):
    _, max_nodes = _tree_bounds()
    half = (max_nodes - 2) // 2
    spread = _node("scene", _node("left", *[TREE_LEAF] * half), _node("right", *[TREE_LEAF] * (half + 1)))
    assert _paths(_def("ExportTreeNode"), spread) == []
    assert kernel_tree_bounds(spread) == "the tree holds more than 20,000 nodes and leaves"
    assert kernel_tree_bounds(_wide(max_nodes + 1)) == "the tree holds more than 20,000 nodes and leaves"


def test_the_tree_bounds_check_walks_without_recursion_and_stops_at_the_first_broken_bound() -> None:
    """A chain far deeper than Python's recursion limit is refused, not a RecursionError."""
    node: dict[str, Any] = dict(TREE_LEAF)
    for level in range(100_000):
        node = _node(f"group-{level}", node)
    assert kernel_tree_bounds(node) == "the tree nests deeper than 288 levels"
    assert kernel_tree_bounds(_node("scene", *[TREE_LEAF] * 1_000_000)) == (
        "the tree holds more than 20,000 nodes and leaves"
    )


def test_the_receiver_enforces_the_tree_bounds_and_the_schema_says_so() -> None:
    description = _protocol()["$defs"]["ExportTreeNode"]["description"]
    for phrase in (
        "the receiver enforces both bounds",
        "benchhand_contracts.kernel_tree_bounds",
        "the host refuses a tree past either bound before dispatch",
        "the provider refuses a request that holds one with invalid-params",
    ):
        assert phrase in description, phrase


def test_a_leafless_assemble_request_is_prohibited() -> None:
    request = _example("KernelBuildAssembleInput")
    assert (
        "A leafless request is prohibited" in _protocol()["$defs"]["KernelBuildAssembleInput"]["description"]
    )
    leafless = {**request, "geometry": []}
    for tree in leafless["trees"]:
        tree["product"]["children"] = tree["scene"]["children"] = []
    assert _paths(_def("KernelBuildAssembleInput"), leafless) == [
        ("/geometry", f"{_def('KernelBuildAssembleInput')}/properties/geometry/minItems")
    ]


@needs_ajv
def test_the_ajv_validator_accepts_a_tree_at_either_bound_and_refuses_a_node_past_its_children_bound() -> (
    None
):
    max_depth, max_nodes = _tree_bounds()
    past = _node("scene", *[TREE_LEAF] * (max_nodes + 1))
    assert ajv_verdicts(
        VALIDATORS / "provider/protocol.validate.js",
        [_chain(max_depth), _wide(max_nodes), past],
        export="validateExportTreeNode",
    ) == [True, True, False]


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
    with_record = {**failed, "record": "parts/LMP-0005/build.json"}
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


def test_an_agreement_that_abstained_passes_the_part_with_its_record_and_no_finding_of_its_own() -> None:
    """The host derives kernel.agreement_unknown from the record's readback.agreement, so the part result has
    no findings field."""
    abstained = _example("KernelPartResult", 1)
    assert (abstained["status"], abstained["record"]) == ("pass", "parts/LMP-0006/build.json")
    assert "findings" not in _protocol()["$defs"]["KernelPartResult"]["properties"]
    assert "KernelPartFinding" not in _protocol()["$defs"]
    assert _paths(_def("KernelPartResult"), abstained) == []
    finding = {"code": "kernel.agreement_unknown", "message": "the GLB agreement abstained"}
    assert _paths(_def("KernelPartResult"), {**abstained, "findings": [finding]}) == [
        ("", f"{_def('KernelPartResult')}/additionalProperties")
    ]
    as_failure = {
        "pn": "LMP-0006",
        "status": "fail",
        "error": {"code": "kernel.agreement_unknown", "message": "the agreement abstained"},
        "warnings": [],
    }
    assert _paths(_def("KernelPartResult"), as_failure) == [
        ("/error/code", f"{_def('KernelPartResult')}/properties/error/properties/code/not")
    ]


def test_a_disagreeing_glb_and_a_dead_worker_fail_the_part() -> None:
    parts = [
        *_protocol()["$defs"]["KernelPartResult"]["examples"],
        *_example("KernelBuildPartsOutput")["parts"],
    ]
    errors = {each["error"]["code"] for each in parts if each["status"] == "fail"}
    assert {"kernel.glb_disagrees", "kernel.worker_died"} <= errors
    assert "kernel.agreement_unknown" not in errors


def test_the_expected_solid_count_is_one_or_more_with_no_ceiling() -> None:
    request = _example("KernelPartRequest")
    assert _paths(_def("KernelPartRequest"), {**request, "expectedSolids": 10001}) == []
    assert _paths(_def("KernelPartRequest"), {**request, "expectedSolids": 0}) == [
        ("/expectedSolids", f"{_def('KernelPartRequest')}/properties/expectedSolids/minimum")
    ]


# ---- destinations: the host makes every output path before dispatch (FR-069) -----------------------------


def test_a_part_request_names_the_destination_of_its_build_record() -> None:
    request = _example("KernelPartRequest")
    assert request["outputs"] == {
        "step": "/work/lamp/out/parts/LMP-0004/part.step",
        "glb": "/work/lamp/out/parts/LMP-0004/part.glb",
        "record": "/work/lamp/out/parts/LMP-0004/build.json",
    }
    del request["outputs"]["record"]
    assert _paths(_def("KernelPartRequest"), request) == [
        ("/outputs", f"{_def('KernelPartRequest')}/properties/outputs/required")
    ]


def test_an_export_request_names_a_destination_for_each_part_and_format() -> None:
    request = _example("KernelExportInput")
    assert [(each["format"], each["path"]) for each in request["outputs"]] == [
        ("stl", "/work/lamp/out/exports/LMP-0003.stl"),
        ("3mf", "/work/lamp/out/exports/LMP-0003.3mf"),
    ]
    del request["outputs"]
    assert _paths(_def("KernelExportInput"), request) == [("", f"{_def('KernelExportInput')}/required")]


def test_a_section_request_names_the_destination_of_its_drawing() -> None:
    request = _example("KernelSectionInput")
    assert request["svg"] == "/work/lamp/out/section.svg"
    assert _paths(_def("KernelSectionInput"), {**request, "svg": "section.svg"}) == [
        ("/svg", f"{_def('KernelAbsPath')}/pattern")
    ]


# ---- each result states its coverage and its kernel, and no provider reply names pins --------------------


@pytest.mark.parametrize("name", ["KernelBuildResult", "KernelExportResult", "KernelInspectResult"])
def test_each_kernel_hook_result_states_its_coverage(name: str) -> None:
    assert _paths(_def(name), {"artifacts": [], "output": {}}) == [("", f"{_def('HookResultBase')}/required")]


@pytest.mark.parametrize("name", OUTPUTS)
def test_each_kernel_output_states_its_kernel(name: str) -> None:
    output = {key: value for key, value in _example(name).items() if key != "kernel"}
    assert _paths(_def(name), output) == [("", f"{_def(name)}/required")]


@pytest.mark.parametrize("name", OUTPUTS)
def test_a_provider_reply_that_names_its_pins_is_refused(name: str) -> None:
    output = _example(name)
    assert set(output["kernel"]) == {"name", "version"}
    output["kernel"]["pins"] = PINS
    assert _paths(_def(name), output) == [("/kernel", f"{_def('KernelIdentity')}/additionalProperties")]


def test_no_kernel_definition_of_the_protocol_carries_pins() -> None:
    defs = _protocol()["$defs"]
    assert "KernelRuntime" not in defs
    assert [
        name for name in KERNEL_DEFINITIONS if "pins" in json.dumps(defs[name].get("properties", {}))
    ] == []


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


@pytest.mark.parametrize("missing", ["sampled_min_mm", "at"])
def test_a_sampled_wall_carries_its_minimum_and_where_it_was_found(missing: str) -> None:
    part = _example("KernelWallThicknessPart")
    assert part["status"] == "sampled"
    del part[missing]
    assert _paths(_def("KernelWallThicknessPart"), part) != []


@pytest.mark.parametrize(("field", "value"), [("coverage", 0.94), ("coverage", 0.0), ("samples", 0)])
def test_a_sampled_wall_has_cast_a_ray_and_hit_with_95_percent_of_them(field: str, value: float) -> None:
    part = _example("KernelWallThicknessPart")
    assert _paths(_def("KernelWallThicknessPart"), {**part, "coverage": 0.95}) == []
    assert _paths(_def("KernelWallThicknessPart"), {**part, field: value}) != []
    assert _paths(_def("KernelWallThicknessPart"), {**part, "status": "indeterminate", field: value}) == []


def test_a_wall_thickness_status_is_sampled_or_indeterminate_and_nothing_else() -> None:
    part = {**_example("KernelWallThicknessPart", 1), "status": "pass"}
    assert _paths(_def("KernelWallThicknessPart"), part) != []


def test_a_sampled_wall_lists_skins_of_a_positive_thickness_between_two_faces() -> None:
    part = _example("KernelWallThicknessPart")
    skin = {"lower_face": 2, "upper_face": 3, "thickness_mm": 0.6}
    outside = {"across": 0, "up": 0}
    assert (
        _paths(_def("KernelWallThicknessPart"), {**part, "skins": [skin], "rays_outside_skins": outside})
        == []
    )
    for broken in (
        {**skin, "thickness_mm": 0},
        {**skin, "lower_face": -1},
        {"upper_face": 3, "thickness_mm": 0.6},
    ):
        listed = {**part, "skins": [broken], "rays_outside_skins": outside}
        assert _paths(_def("KernelWallThicknessPart"), listed) != []


def test_the_rays_outside_the_skins_are_counts() -> None:
    part = {**_example("KernelWallThicknessPart"), "skins": []}
    assert (
        _paths(_def("KernelWallThicknessPart"), {**part, "rays_outside_skins": {"across": 3, "up": 0}}) == []
    )
    for broken in ({"across": -1, "up": 0}, {"across": 1.5, "up": 0}, {"across": 1}):
        assert _paths(_def("KernelWallThicknessPart"), {**part, "rays_outside_skins": broken}) != []


def test_a_wall_thickness_request_takes_a_rotation_and_refuses_a_short_axis() -> None:
    request = {
        "operation": "wall_thickness",
        "geometry": _example("KernelWallThicknessInput")["geometry"],
        "rotation": {"axis": [1, 0, 0], "deg": 90},
    }
    assert _paths(_def("KernelWallThicknessInput"), request) == []
    assert (
        _paths(_def("KernelWallThicknessInput"), {**request, "rotation": {"axis": [1, 0], "deg": 90}}) != []
    )


def test_kernel_inspect_refuses_an_unknown_operation() -> None:
    unknown = {**_example("KernelInspectPartsInput"), "operation": "render"}
    assert _paths(_def("KernelInspectInput"), unknown) == [("", f"{_def('KernelInspectInput')}/oneOf")]


def test_an_export_request_without_geometry_is_refused() -> None:
    request = _example("KernelExportInput")
    del request["geometry"]
    assert _paths(_def("KernelExportInput"), request) == [("", f"{_def('KernelExportInput')}/required")]


def test_an_export_request_carries_the_resolved_geometry_and_no_version() -> None:
    request = _example("KernelExportInput")
    assert "version" not in request
    assert set(request) == {"geometry", "parts", "formats", "outputs"}
    assert _paths(_def("KernelExportInput"), request) == []
    assert _paths(_def("KernelExportInput"), {**request, "version": "v4"}) == [
        ("", f"{_def('KernelExportInput')}/additionalProperties")
    ]
    assert "version" not in _protocol()["$defs"]["KernelExportInput"]["required"]


@pytest.mark.parametrize("name", [*VERSION_OPERATIONS, "KernelInspectPartsInput"])
def test_an_inspect_request_carries_the_resolved_geometry_and_no_version(name: str) -> None:
    request = _example(name)
    assert "version" not in request
    assert _paths(_def("KernelInspectInput"), request) == []
    assert _paths(_def(name), {**request, "version": {"staged": "build-01JDQ3"}}) == [
        ("", f"{_def(name)}/additionalProperties")
    ]


@pytest.mark.parametrize("name", [*VERSION_OPERATIONS, "KernelInspectPartsInput"])
def test_an_inspect_request_without_geometry_is_refused(name: str) -> None:
    request = _example(name)
    del request["geometry"]
    assert _paths(_def("KernelInspectInput"), request) == [("", f"{_def(name)}/required")]


def test_a_step_query_without_select_is_refused() -> None:
    request = _example("KernelStepQueryInput")
    del request["select"]
    assert _paths(_def("KernelInspectInput"), request) == [("", f"{_def('KernelStepQueryInput')}/required")]


def test_a_step_query_carries_its_file_with_a_sha256_and_refuses_a_bare_path() -> None:
    request = _example("KernelStepQueryInput")
    assert set(request["step"]) == {"path", "sha256"}
    bare = {**request, "step": request["step"]["path"]}
    assert _paths(_def("KernelStepQueryInput"), bare) == [("/step", f"{_def('KernelFileRef')}/type")]
    without_digest = {**request, "step": {"path": request["step"]["path"]}}
    assert _paths(_def("KernelStepQueryInput"), without_digest) == [
        ("/step", f"{_def('KernelFileRef')}/required")
    ]


def test_a_step_distance_runs_between_a_face_and_a_point() -> None:
    request = _example("KernelStepQueryInput")
    assert request["select"] == {"kind": "distance", "from": {"face": 3}, "to": {"point": [0.0, 0.0, 12.5]}}
    assert _paths(_def("KernelInspectInput"), request) == []
    two_points = {**request, "select": {**request["select"], "from": {"point": [1.0, 2.0, 3.0]}}}
    assert _paths(_def("KernelStepQueryInput"), two_points) == []
    neither = {**request, "select": {**request["select"], "to": {"edge": 4}}}
    assert _paths(_def("KernelStepQueryInput"), neither) == [
        ("/select/to", f"{_def('KernelStepEndpoint')}/oneOf")
    ]


def test_a_step_query_selects_one_of_faces_bounds_or_distance() -> None:
    request = _example("KernelStepQueryInput", 1)
    assert request["select"] == {"kind": "faces"}
    for select in (["faces", "bounds"], {"kind": "volume"}):
        assert _paths(_def("KernelStepQueryInput"), {**request, "select": select}) == [
            ("/select", f"{_def('KernelStepSelect')}/oneOf")
        ], select
    assert _paths(_def("KernelStepQueryInput"), {**request, "select": {"kind": "distance"}}) == [
        ("/select", f"{_def('KernelStepDistance')}/required")
    ]


def test_a_step_query_lists_faces_in_pages_of_at_most_500() -> None:
    request = _example("KernelStepQueryInput", 1)
    for select in ({"kind": "face_list"}, {"kind": "face_list", "first": 0, "limit": 500}):
        assert _paths(_def("KernelStepQueryInput"), {**request, "select": select}) == [], select
    for bad in ({"limit": 501}, {"limit": 0}, {"first": -1}, {"first": 10_000_001}, {"page": 1}):
        assert _paths(_def("KernelStepQueryInput"), {**request, "select": {"kind": "face_list", **bad}}), bad


def test_a_step_query_writes_a_table_for_1_to_16_features_of_1_to_64_faces() -> None:
    request = _example("KernelStepQueryInput", 1)
    chosen = {"kind": "bore", "faces": [4], "lead_in": [5]}

    def paths(features: object) -> list[tuple[str, str]]:
        select = {"kind": "features", "features": features}
        return _paths(_def("KernelStepQueryInput"), {**request, "select": select})

    assert paths({"press_bore": chosen}) == []
    assert paths({f"f{n}": chosen for n in range(16)}) == []
    assert paths({f"f{n}": chosen for n in range(17)})
    assert paths({})
    assert paths({"Press-Bore": chosen})
    for bad in ({**chosen, "faces": []}, {**chosen, "faces": list(range(65))}, {**chosen, "faces": [1, 1]}):
        assert paths({"press_bore": bad}), bad
    assert paths({"press_bore": {**chosen, "faces": [-1]}})
    assert paths({"press_bore": {**chosen, "kind": "hole"}})


def test_the_face_listing_and_the_written_table_are_step_query_values() -> None:
    rows = {
        "total_faces": 1,
        "first": 0,
        "face_list": [{"face": 0, "type": "plane", "witness": {"point_mm": [0, 0, 1], "normal": [0, 0, 1]}}],
    }
    assert _paths(_def("KernelStepQueryValues"), rows) == []
    assert _paths(_def("KernelStepQueryValues"), {"toml": "[features.a]\n"}) == []
    assert _paths(_def("KernelStepQueryValues"), {"toml": ""})
    assert _paths(_def("KernelStepQueryValues"), {**rows, "face_list": [{"face": 0, "type": "blob"}]})


def test_a_diff_request_carries_its_pairs_and_a_budget_above_zero() -> None:
    request = _example("KernelDiffInput")
    assert _paths(_def("KernelDiffInput"), {**request, "budget_s": 0}) == [
        ("/budget_s", f"{_def('KernelDiffInput')}/properties/budget_s/exclusiveMinimum")
    ]
    del request["pairs"]
    assert _paths(_def("KernelDiffInput"), request) == [("", f"{_def('KernelDiffInput')}/required")]


@pytest.mark.parametrize("count", [5001, 10000])
def test_a_diff_request_and_its_rows_accept_up_to_10000_entries(count: int) -> None:
    request = _example("KernelDiffInput")
    request["pairs"] = [request["pairs"][1]] * count
    assert _paths(_def("KernelDiffInput"), request) == []
    reply = _example("KernelDiffOutput")
    reply["rows"] = [{"pn": "LMP-0001", "state": "added"}] * count
    assert _paths(_def("KernelDiffOutput"), reply) == []


def test_a_diff_request_takes_only_its_pairs_and_budget_and_names_no_version_or_geometry() -> None:
    request = _example("KernelDiffInput")
    assert set(request) == {"operation", "budget_s", "pairs"}
    assert _protocol()["$defs"]["KernelDiffInput"]["required"] == ["operation", "budget_s", "pairs"]
    geometry = request["pairs"][0]["a"]
    for extra in ({"a": "v4", "b": "v5"}, {"geometry": [geometry]}):
        assert _paths(_def("KernelDiffInput"), {**request, **extra}) == [
            ("", f"{_def('KernelDiffInput')}/additionalProperties")
        ], extra


def test_a_diff_pair_carries_each_version_s_resolved_geometry() -> None:
    pair, added = _example("KernelDiffInput")["pairs"]
    assert {key: set(value) for key, value in pair.items() if key != "pn"} == {
        "a": {"pn", "step", "glb", "source"},
        "b": {"pn", "step", "glb", "source"},
    }
    assert set(added) == {"pn", "b"}
    assert _paths(_def("KernelDiffPair"), added) == []
    step_only = {**pair, "a": pair["a"]["step"], "b": pair["b"]["step"]}
    refused = _paths(_def("KernelDiffPair"), step_only)
    assert ("/a", f"{_def('PartGeometry')}/required") in refused
    assert ("/b", f"{_def('PartGeometry')}/required") in refused
    neither = {"pn": pair["pn"]}
    assert _paths(_def("KernelDiffPair"), neither) == [("", f"{_def('KernelDiffPair')}/anyOf")]


def test_a_refused_inspection_gives_one_named_finding_and_no_value() -> None:
    invalid, mismatch = (_example("KernelQueryInvalidOutput", index) for index in (0, 1))
    assert [invalid["invalid"]["code"], mismatch["invalid"]["code"]] == [
        "kernel.query_invalid",
        "kernel.geometry_mismatch",
    ]
    assert [_paths(_def("KernelInspectOutput"), each) for each in (invalid, mismatch)] == [[], []]
    assert _paths(_def("KernelInspectOutput"), {**invalid, "values": {"faces": 18}}) == [
        ("", f"{_def('KernelInspectOutput')}/oneOf")
    ]
    wrong_code = {**invalid, "invalid": {"code": "kernel.other", "message": "m"}}
    assert _paths(_def("KernelQueryInvalidOutput"), wrong_code) == [
        ("/invalid/code", f"{_def('KernelRefusalCode')}/enum")
    ]


def test_the_diff_output_is_the_rows_only_and_the_host_builds_the_version_diff_result() -> None:
    output = _example("KernelDiffOutput")
    assert set(output) == {"operation", "kernel", "rows"}
    assert [_paths(f"{DIFF}#/$defs/DiffRow", row) for row in output["rows"]] == [[], []]
    assert _protocol()["$defs"]["KernelDiffOutput"]["properties"]["rows"]["items"] == {
        "$ref": "../model/diff.schema.json#/$defs/DiffRow"
    }
    whole = {**output, "diff": _schema("model/diff.schema.json")["examples"][0]}
    assert _paths(_def("KernelDiffOutput"), whole) == [
        ("", f"{_def('KernelDiffOutput')}/additionalProperties")
    ]
    labelled = {**output, "a": "v4", "b": "v5", "budget_s": 3.0, "complete": False}
    assert _paths(_def("KernelDiffOutput"), labelled) == [
        ("", f"{_def('KernelDiffOutput')}/additionalProperties")
    ]
    assert _paths(_def("KernelDiffOutput"), {**output, "rows": []}) == [
        ("/rows", f"{_def('KernelDiffOutput')}/properties/rows/minItems")
    ]


# ---- bounds: every new string, array and map has a maximum ------------------------------------------------


def _set(instance: dict[str, Any], pointer: str, value: Any) -> dict[str, Any]:
    *parents, last = pointer.strip("/").split("/")
    node: Any = instance
    for key in parents:
        node = node[int(key)] if isinstance(node, list) else node[key]
    if isinstance(node, list):
        node[int(last)] = value
    else:
        node[last] = value
    return instance


LONG_PATH = "/" + "a" * 4096
OVERSIZED = {
    "a path past 4,096 characters": ("KernelFileRef", "/path", LONG_PATH, "KernelAbsPath/maxLength"),
    "a model path past 4,096 characters": (
        "KernelPartRequest",
        "/model",
        LONG_PATH,
        "KernelAbsPath/maxLength",
    ),
    "a product name past 200 characters": (
        "KernelBuildPartsInput",
        "/parts/0/name",
        "n" * 201,
        "KernelLabel/maxLength",
    ),
    "more than 5,000 parts": (
        "KernelBuildPartsInput",
        "/parts",
        [{}] * 5001,
        "KernelBuildPartsInput/properties/parts/maxItems",
    ),
    "a kernel version past 64 characters": (
        "KernelIdentity",
        "/version",
        "9" * 65,
        "KernelIdentity/properties/version/maxLength",
    ),
    "more than 64 warnings": (
        "KernelPartResult",
        "/warnings",
        ["w"] * 65,
        "KernelPartResult/properties/warnings/maxItems",
    ),
    "a warning past 4,000 characters": (
        "KernelPartResult",
        "/warnings",
        ["w" * 4001],
        "KernelText/maxLength",
    ),
    "an error message past 4,000 characters": (
        "KernelPartResult",
        "/error/message",
        "m" * 4001,
        "KernelText/maxLength",
    ),
    "an error code past 128 characters": (
        "KernelPartResult",
        "/error/code",
        "kernel." + "x" * 122,
        "KernelCode/maxLength",
    ),
    "a tree key past 64 characters": ("ExportTreeNode", "/key", "k" * 65, "KernelSlug/maxLength"),
    "a tree node of more than 20,000 children": (
        "ExportTreeNode",
        "/children",
        [TREE_LEAF] * 20001,
        "ExportTreeNode/properties/children/maxItems",
    ),
    "a crack past 500 characters": (
        "KernelExportOutput",
        "/checks/1/crack",
        "c" * 501,
        "KernelExportOutput/properties/checks/items/properties/crack/maxLength",
    ),
    "more than 10,000 diff rows": (
        "KernelDiffOutput",
        "/rows",
        [{"pn": "LMP-0001", "state": "added"}] * 10001,
        "KernelDiffOutput/properties/rows/maxItems",
    ),
    "more than 10,000 diff pairs": (
        "KernelDiffInput",
        "/pairs",
        [{"pn": "LMP-0001", "b": _example("KernelDiffInput")["pairs"][1]["b"]}] * 10001,
        "KernelDiffInput/properties/pairs/maxItems",
    ),
    "more than 10,000 interference pairs": (
        "KernelInterferenceInput",
        "/pairs",
        [{"a": "arm-lower", "b": "arm-upper"}] * 10001,
        "KernelInterferenceInput/properties/pairs/maxItems",
    ),
}


@pytest.mark.parametrize("case", list(OVERSIZED))
def test_an_oversized_kernel_input_or_output_is_refused(case: str) -> None:
    name, pointer, value, keyword = OVERSIZED[case]
    definition, rule = keyword.split("/", 1)
    found = {schema_path for _, schema_path in _paths(_def(name), _set(_example(name), pointer, value))}
    assert f"{_def(definition)}/{rule}" in found


def test_the_released_shared_path_scalar_keeps_its_definition_and_a_bounded_variant_is_new() -> None:
    defs = _protocol()["$defs"]
    assert {key: defs["AbsPath"][key] for key in ("type", "pattern", "minLength")} == {
        "type": "string",
        "pattern": "^/",
        "minLength": 2,
    }
    assert "maxLength" not in defs["AbsPath"]
    assert defs["KernelAbsPath"]["maxLength"] == 4096
    assert defs["CadAppUnfoldInput"]["properties"]["step"] == {
        "description": "The part's folded sheet-metal solid, as a STEP.",
        "$ref": "#/$defs/AbsPath",
    }


REPORT_LIMITS = {
    "more than 64 keys": ({f"k{n}": n for n in range(65)}, "", "maxProperties"),
    "a key past 64 characters": ({"k" * 65: 1.0}, "/" + "k" * 65, "propertyNames/maxLength"),
    "a nested object": ({"arm": {"length_mm": 1.0}}, "/arm", "additionalProperties/anyOf"),
    "a string past 1,000 characters": (
        {"finish": "f" * 1001},
        "/finish",
        "additionalProperties/anyOf/2/maxLength",
    ),
    "a list past 64 numbers": ({"holes": [1.0] * 65}, "/holes", "additionalProperties/anyOf/3/maxItems"),
    "a list of strings": ({"holes": ["a"]}, "/holes/0", "additionalProperties/anyOf/3/items/type"),
}


def test_the_report_states_its_byte_bound_in_utf_8_bytes_of_canonical_json() -> None:
    report = _schema("record/part-build.schema.json")["properties"]["report"]
    assert report["x-max-bytes"] == 102400
    for phrase in ("102,400 bytes", "UTF-8 bytes", "canonical JSON (RFC 8785, JCS)", "(x-max-bytes)"):
        assert phrase in report["description"], phrase


def test_a_multibyte_report_inside_the_shape_bounds_can_pass_the_byte_bound_so_the_writer_must_count() -> (
    None
):
    """The case the record writer refuses: 64 strings of 1,000 two-byte characters pass every shape bound,
    and their canonical JSON is past x-max-bytes."""
    limit = _schema("record/part-build.schema.json")["properties"]["report"]["x-max-bytes"]
    report = {f"note_{n}": "é" * 1000 for n in range(64)}
    assert _paths(PART_BUILD, {**_record(), "report": report}) == []
    canonical = json.dumps(report, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    assert len(canonical) > limit
    assert len(json.dumps(report, sort_keys=True, separators=(",", ":"))) > limit


@pytest.mark.parametrize("case", list(REPORT_LIMITS))
def test_the_open_report_of_a_part_build_record_has_a_bounded_size_and_depth(case: str) -> None:
    report, pointer, keyword = REPORT_LIMITS[case]
    record = {**_record(), "report": report}
    found = _paths(PART_BUILD, record)
    assert (f"/report{pointer}", f"{PART_BUILD}#/properties/report/{keyword}") in found


@pytest.mark.parametrize(
    ("pointer", "value", "keyword"),
    [
        ("/outputs", [{"path": "parts/x.glb", "sha256": "9" * 64}] * 9, "properties/outputs/maxItems"),
        ("/outputs/1/path", "p" * 1025, "$defs/PartBuildOutputPath/maxLength"),
        ("/warnings", ["w"] * 65, "properties/warnings/maxItems"),
        ("/warnings", ["w" * 4001], "properties/warnings/items/maxLength"),
        ("/kernel/version", "9" * 65, "properties/kernel/properties/version/maxLength"),
    ],
)
def test_an_oversized_part_build_record_is_refused(pointer: str, value: Any, keyword: str) -> None:
    found = {schema_path for _, schema_path in _paths(PART_BUILD, _set(_record(), pointer, value))}
    assert f"{PART_BUILD}#/{keyword}" in found


@pytest.mark.parametrize(
    ("instance", "keyword"),
    [
        ({"parts": [{"pn": "LMP-0001", "state": "added"}] * 10001}, "properties/parts/maxItems"),
        # Three members since model/diff 0.4.0, so the refusal is reported at the selector's oneOf
        ({"a": "v" + "1" * 16}, "$defs/DiffVersionSelector/oneOf"),
    ],
)
def test_an_oversized_diff_result_is_refused(instance: dict[str, Any], keyword: str) -> None:
    result = {**_diff(complete=True), **instance}
    assert f"{DIFF}#/{keyword}" in {schema_path for _, schema_path in _paths(DIFF, result)}


def test_a_diff_error_message_past_4000_characters_is_refused() -> None:
    row = {"pn": "LMP-0005", "state": "error", "method": "exact", "message": "m" * 4001}
    assert _paths(f"{DIFF}#/$defs/DiffErrorRow", row) == [
        ("/message", f"{DIFF}#/$defs/DiffErrorRow/properties/message/maxLength")
    ]


# ---- model/diff: the closed row table -------------------------------------------------------------------


def _diff(*rows: dict[str, Any], complete: bool) -> dict[str, Any]:
    return {"a": "v3", "b": "v4", "parts": list(rows), "budget_s": 25.0, "complete": complete}


VOLUMES = {"shared_mm3": 10.0, "a_only_mm3": 0.0, "b_only_mm3": 2.0}
PN = {"pn": "LMP-0003"}
TABLE_ROWS = {
    "unchanged by hash": {**PN, "state": "unchanged", "method": "hash"},
    "unchanged by exact": {**PN, "state": "unchanged", "method": "exact"},
    "changed by exact": {**PN, "state": "changed", "method": "exact", **VOLUMES},
    "changed by approximate": {**PN, "state": "changed", "method": "approximate", **VOLUMES, "pitch_mm": 0.5},
    "added": {**PN, "state": "added"},
    "removed": {**PN, "state": "removed"},
    "unknown for the budget": {**PN, "state": "unknown", "method": "unknown", "reason": "budget"},
    "unknown as the provider failed": {
        **PN,
        "state": "unknown",
        "method": "unknown",
        "reason": "provider_failed",
    },
    "error by exact": {**PN, "state": "error", "method": "exact", "message": "BRepAlgoAPI_Cut failed"},
    "error by approximate": {**PN, "state": "error", "method": "approximate", "message": "out of memory"},
    "error by hash": {**PN, "state": "error", "method": "hash", "message": "the STEP is unreadable"},
}
OFF_TABLE_ROWS = {
    "added by hash": {**PN, "state": "added", "method": "hash"},
    "removed by hash": {**PN, "state": "removed", "method": "hash"},
    "added with volumes": {**PN, "state": "added", **VOLUMES},
    "unchanged by exact with volumes": {**PN, "state": "unchanged", "method": "exact", **VOLUMES},
    "unchanged by approximate": {
        **PN,
        "state": "unchanged",
        "method": "approximate",
        **VOLUMES,
        "pitch_mm": 0.5,
    },
    "unchanged by hash with volumes": {**PN, "state": "unchanged", "method": "hash", **VOLUMES},
    "changed by hash": {**PN, "state": "changed", "method": "hash"},
    "changed by exact without volumes": {**PN, "state": "changed", "method": "exact"},
    "changed by approximate without its pitch": {
        **PN,
        "state": "changed",
        "method": "approximate",
        **VOLUMES,
    },
    "unknown with volumes": {**PN, "state": "unknown", "method": "unknown", "reason": "budget", **VOLUMES},
    "error by unknown": {**PN, "state": "error", "method": "unknown", "message": "m"},
    "error without its message": {**PN, "state": "error", "method": "exact"},
}


def test_the_diff_row_table_accepts_exactly_its_combinations_and_refuses_every_other() -> None:
    row = f"{DIFF}#/$defs/DiffRow"
    assert {name: _paths(row, each) for name, each in TABLE_ROWS.items()} == {name: [] for name in TABLE_ROWS}
    assert {name: _paths(row, each) for name, each in OFF_TABLE_ROWS.items()} == {
        name: [("", f"{row}/oneOf")] for name in OFF_TABLE_ROWS
    }


EXACT = TABLE_ROWS["changed by exact"]
INCOMPLETE_ROWS = ("changed by approximate", "unknown as the provider failed", "error by exact")
COMPLETE_ROWS = ("unchanged by hash", "unchanged by exact", "added", "removed")


@pytest.mark.parametrize("kind", INCOMPLETE_ROWS)
def test_a_diff_with_an_approximate_unknown_or_error_row_is_not_complete(kind: str) -> None:
    rows = (EXACT, TABLE_ROWS[kind])
    assert _paths(DIFF, _diff(*rows, complete=False)) == []
    assert _paths(DIFF, _diff(*rows, complete=True)) == [
        ("/complete", f"{DIFF}#/then/properties/complete/const")
    ]


def test_a_diff_of_unchanged_changed_by_exact_added_and_removed_rows_is_complete() -> None:
    rows = (*(TABLE_ROWS[kind] for kind in COMPLETE_ROWS), EXACT)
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


def test_the_glb_layout_is_exactly_the_face_count_and_the_edge_layer_node() -> None:
    layout = f"{PART_BUILD}#/$defs/PartBuildGlbLayout"
    assert _record()["glb"] == {"faces": 42, "edges_node": 1}
    assert _paths(layout, {"faces": 6, "edges_node": 1}) == []
    assert _paths(PART_BUILD, {**_record(), "glb": {"faces": 6, "edges_node": 1}}) == []
    for extra in ({"faces_node": 0}, {"edges": 12}):
        assert _paths(layout, {"faces": 6, "edges_node": 1, **extra}) == [
            ("", f"{layout}/additionalProperties")
        ]
    for missing in ("faces", "edges_node"):
        two = {"faces": 6, "edges_node": 1}
        del two[missing]
        assert _paths(layout, two) == [("", f"{layout}/required")]


def test_a_record_without_a_part_key_is_valid_and_one_with_an_open_report_is_too() -> None:
    record = _record()
    del record["part_key"]
    record["report"] = {
        "arm_length_mm": 120.0,
        "finish": "anodised",
        "threaded": True,
        "holes_mm": [3.0, 4.0],
    }
    assert _paths(PART_BUILD, record) == []


# ---- the generated TypeScript validators agree ----------------------------------------------------------


@needs_ajv
def test_the_ajv_validators_agree_with_the_schemas() -> None:
    record = _record()
    disagree = _record()
    disagree["readback"]["agreement"] = "disagree"
    nested_report = {**_record(), "report": {"arm": {"length_mm": 1.0}}}
    assert ajv_verdicts(VALIDATORS / "record/part-build.validate.js", [record, disagree, nested_report]) == [
        True,
        False,
        False,
    ]
    assert ajv_verdicts(
        VALIDATORS / "model/diff.validate.js",
        [
            _diff(EXACT, complete=True),
            _diff(OFF_TABLE_ROWS["unknown with volumes"], complete=False),
            _diff(OFF_TABLE_ROWS["added by hash"], complete=True),
            _diff(TABLE_ROWS["added"], complete=True),
            _diff(EXACT, complete=False),
        ],
    ) == [True, False, False, True, False]
    assert ajv_verdicts(VALIDATORS / "kernel/settings.validate.js", [{}, {"build_workers": 0}]) == [
        True,
        False,
    ]


# ---- the kernel tools' contracts: model.*, sdk.describe, the kernel-tools flag (T002, bead bhn-nob7x) ----------

BUILD = f"{CONTRACTS}model/build.schema.json"
EXPORT = f"{CONTRACTS}model/export.schema.json"
INSPECT = f"{CONTRACTS}model/inspect.schema.json"
DESCRIBE = f"{CONTRACTS}sdk/describe.schema.json"
KERNEL_TOOLS = (
    "model.build",
    "model.diff",
    "model.export",
    "model.inspect",
    "model.interference",
    "model.mass_props",
    "model.measure",
    "model.section",
)
TOOL_CONTRACTS = {
    "model.build": (BUILD, f"{BUILD}#/$defs/BuildPayload"),
    "model.diff": (f"{DIFF}#/$defs/DiffInput", DIFF),
    "model.export": (EXPORT, f"{EXPORT}#/$defs/ExportPayload"),
    "model.inspect": (f"{INSPECT}#/$defs/InspectInput", f"{INSPECT}#/$defs/InspectPartsPayload"),
    "model.interference": (f"{INSPECT}#/$defs/InterferenceInput", f"{INSPECT}#/$defs/InterferencePayload"),
    "model.mass_props": (f"{INSPECT}#/$defs/MassPropsInput", f"{INSPECT}#/$defs/MassPropsPayload"),
    "model.measure": (f"{INSPECT}#/$defs/MeasureInput", f"{INSPECT}#/$defs/MeasurePayload"),
    "model.section": (f"{INSPECT}#/$defs/SectionInput", f"{INSPECT}#/$defs/SectionPayload"),
    "sdk.describe": (DESCRIBE, f"{DESCRIBE}#/$defs/SdkDescription"),
}
TOOLS_FOLDER = files("benchhand_contracts").joinpath("tools")


def _registry_entries() -> dict[str, dict[str, Any]]:
    registry = json.loads(TOOLS_FOLDER.joinpath("registry.json").read_text())
    return {entry["descriptor"]["name"]: entry for entry in registry["tools"]}


def _examples_of(schema_id: str) -> list[Any]:
    root, _, name = schema_id.partition("#/$defs/")
    schema = _schema(root.removeprefix(CONTRACTS))
    return copy.deepcopy((schema["$defs"][name] if name else schema)["examples"])


@pytest.mark.parametrize(
    ("name", "access", "mode"),
    [
        ("model.build", "write", "sync-or-job"),
        ("model.export", "write", "sync-or-job"),
        ("model.measure", "read", "sync"),
        ("model.section", "read", "sync-or-job"),
        ("model.mass_props", "read", "sync"),
        ("model.interference", "read", "sync-or-job"),
        ("model.inspect", "read", "sync-or-job"),
        ("model.diff", "read", "sync-or-job"),
        ("sdk.describe", "read", "sync"),
    ],
)
def test_each_kernel_descriptor_has_its_access_execution_mode_and_flag(
    name: str, access: str, mode: str
) -> None:
    descriptor = _registry_entries()[name]["descriptor"]
    assert (descriptor["access"], descriptor["execution_mode"]) == (access, mode)
    assert descriptor.get("flag") == (None if name == "sdk.describe" else "kernel-tools")


@pytest.mark.parametrize("name", sorted(TOOL_CONTRACTS))
def test_each_tools_example_input_validates_against_its_bundled_input_schema(name: str) -> None:
    entry = _registry_entries()[name]
    assert entry["input"]["id"] == TOOL_CONTRACTS[name][0]
    bundled = json.loads(TOOLS_FOLDER.joinpath(entry["input_schema"]).read_text())
    examples = _examples_of(TOOL_CONTRACTS[name][0])
    assert examples, name
    validator = Draft202012Validator(bundled)
    assert [list(validator.iter_errors(example)) for example in examples] == [[] for _ in examples]
    assert [_paths(TOOL_CONTRACTS[name][0], example) for example in examples] == [[] for _ in examples]


@pytest.mark.parametrize("name", sorted(TOOL_CONTRACTS))
def test_each_tools_example_payload_validates_against_its_payload_contract(name: str) -> None:
    payload_id = TOOL_CONTRACTS[name][1]
    assert _registry_entries()[name]["payload"]["id"] == payload_id
    examples = _examples_of(payload_id)
    assert examples, name
    assert [_paths(payload_id, example) for example in examples] == [[] for _ in examples]


def _declared(name: str, **changes: Any) -> DeclaredTool:
    entry = _registry_entries()[name]
    descriptor = {**entry["descriptor"], **changes}
    return DeclaredTool(
        ToolDescriptor.model_validate({key: value for key, value in descriptor.items() if value is not None}),
        "contracts/model/build.tsp",
        ["parts", "kernel", "idempotency_key"],
        entry["payload"]["id"],
    )


def test_a_model_descriptor_without_kernel_tools_fails_the_descriptor_check() -> None:
    flags = ("kernel-tools", "jobs-start")
    assert check_descriptors([_declared("model.build")], flags) == []
    for flag in (None, "jobs-start"):
        found = check_descriptors([_declared("model.build", flag=flag)], flags)
        assert [(each.code, each.subject, each.message) for each in found] == [
            (
                "tool.kernel_flag_missing",
                "model.build",
                "tool model.build: a model.* tool carries the flag kernel-tools",
            )
        ]


def test_sdk_describe_needs_no_flag_in_the_descriptor_check() -> None:
    assert check_descriptors([_declared("sdk.describe")], ()) == []


def test_the_model_build_descriptor_names_idempotency_key_and_its_input_declares_it() -> None:
    entry = _registry_entries()["model.build"]
    assert entry["descriptor"]["idempotency_key"] == "idempotency_key"
    bundled = json.loads(TOOLS_FOLDER.joinpath(entry["input_schema"]).read_text())
    assert sorted(bundled["properties"]) == ["idempotency_key", "kernel", "parts", "version"]
    assert violations(BUILD, {"version": "0.1.0", "idempotency_key": "build:2026-12-18:01"}) == []
    assert _paths(BUILD, {"version": "0.1.0", "idempotency_key": "has space"}) == [
        ("/idempotency_key", f"{CONTRACTS}jobs/job.schema.json#/$defs/IdempotencyKey/pattern")
    ]


def test_the_model_build_description_gives_the_any_stage_rule_and_no_write_guard() -> None:
    description = _registry_entries()["model.build"]["descriptor"]["description"]
    assert "Runs at any stage: building is never checked against `flow.stage`." in description
    for word in ("guard", "sandbox", "audit hook", "write_refused"):
        assert word not in description


def test_a_build_payload_with_failed_cancelled_and_not_run_rows_validates() -> None:
    payload = {
        "job_id": "build-01JDQ5",
        "version": "0.1.0",
        "version_commit": "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39",
        "parts": [
            {"pn": "LMP-0001", "state": "built"},
            {"pn": "LMP-0002", "state": "reused"},
            {
                "pn": "LMP-0003",
                "state": "failed",
                "error": {
                    "code": "kernel.model_raised",
                    "message": "boom",
                    "file": "design/parts/LMP-0003/model.py",
                    "line": 7,
                },
            },
            {"pn": "LMP-0004", "state": "cancelled"},
            {"pn": "LMP-0005", "state": "not_run"},
        ],
        "assembly": "not_run",
    }
    assert _paths(f"{BUILD}#/$defs/BuildPayload", payload) == []


@pytest.mark.parametrize(
    "row",
    [
        {"pn": "LMP-0003", "state": "failed"},
        {"pn": "LMP-0003", "state": "built", "error": {"code": "kernel.model_raised", "message": "boom"}},
        {"pn": "LMP-0003", "state": "skipped"},
        {
            "pn": "LMP-0003",
            "state": "failed",
            "error": {"code": "kernel.model_raised", "message": "boom", "line": 3},
        },
    ],
    ids=["failed without error", "error on a built part", "unknown state", "line without file"],
)
def test_a_build_row_that_breaks_its_state_rule_is_refused(row: dict[str, Any]) -> None:
    payload = {"job_id": "build-01JDQ5", "parts": [row], "assembly": "not_run"}
    assert violations(f"{BUILD}#/$defs/BuildPayload", payload)


_PROJECT = "01JDQ5A1B2C3D4E5F6G7H8J9KM"
_V = "3f2a9c1d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39"
_BUILDS = f"refs/benchhand/{_PROJECT}/builds/{_V}"
_FAILED = f"refs/benchhand/{_PROJECT}/build-failed/{_V}/01JDQ5A1B2C3D4E5F6G7H8J9KN"


@pytest.mark.parametrize(
    ("outcome", "ref", "valid"),
    [
        ("attached", _BUILDS, True),
        ("kept", _BUILDS, True),
        ("failed", _FAILED, True),
        ("attached", _FAILED, False),
        ("kept", _FAILED, False),
        ("failed", _BUILDS, False),
    ],
)
def test_a_build_attach_s_outcome_is_bound_to_its_ref_family(outcome: str, ref: str, *, valid: bool) -> None:
    """PR #1381 review r1 (P2): ``failed`` names a ``build-failed/`` ref, ``attached`` and ``kept`` the ``builds/``
    ref, and the schema refuses any other pairing."""
    attach = {"outcome": outcome, "ref": ref, "build_commit": "9" * 40}
    assert (violations(f"{BUILD}#/$defs/BuildAttach", attach) == []) is valid


@pytest.mark.parametrize(
    ("arguments", "valid"),
    [
        ({"version": "v4"}, True),
        ({"version": {"staged": "build-01JDQ4"}, "parts": ["LMP-0003"]}, True),
        ({"step": "design/studies/bracket.step", "select": {"kind": "bounds"}}, True),
        ({"step": "design/studies/bracket.step"}, False),
        ({"select": {"kind": "bounds"}}, False),
        ({"version": "v4", "step": "design/studies/bracket.step", "select": {"kind": "faces"}}, False),
        ({"step": "design/studies/bracket.step", "select": {"kind": "faces"}, "parts": ["LMP-0003"]}, False),
        ({"step": "/etc/passwd", "select": {"kind": "faces"}}, False),
        ({}, False),
    ],
    ids=[
        "a version",
        "a staged build and parts",
        "a step with its select",
        "a step without select",
        "a select without step",
        "a version and a step",
        "a step with parts",
        "an absolute step path",
        "nothing",
    ],
)
def test_model_inspect_takes_a_version_or_a_step_with_its_select(
    arguments: dict[str, Any], valid: bool
) -> None:
    assert (violations(f"{INSPECT}#/$defs/InspectInput", arguments) == []) is valid


@pytest.mark.parametrize(
    ("version", "valid"),
    [
        ("v4", True),
        ({"staged": "build-01JDQ4"}, True),
        ("latest", False),
        ({"staged": "../x"}, False),
        ({}, False),
    ],
)
def test_model_export_takes_a_sealed_label_or_a_staged_job_id(version: Any, valid: bool) -> None:
    assert (violations(EXPORT, {"version": version, "formats": ["stl"]}) == []) is valid


VERSIONS = [
    ("v4", True),
    ("0.1.0", True),
    ("1.2.3-lamp.2", True),
    ("01.1.0", False),
    ("0.1", False),
    ({"staged": "build-01JDQ4"}, True),
    ("latest", False),
    ("v0", False),
    ("v" + "1" * 16, False),
    ({"staged": "../x"}, False),
    ({"staged": "-build"}, False),
    ({"staged": "b" * 65}, False),
    ({"staged": ""}, False),
    ({"staged": "build-01JDQ4", "label": "v4"}, False),
    ({"sealed": "v4"}, False),
    ({}, False),
    (4, False),
]
"""Version selectors, each with whether model.diff accepts it: a sealed label, a saved version's name, a staged build
by its job id, and malformed ones of each kind."""


@pytest.mark.parametrize(("version", "valid"), VERSIONS)
def test_model_diff_takes_a_sealed_label_or_a_staged_job_id_for_each_side(version: Any, valid: bool) -> None:
    assert (violations(f"{DIFF}#/$defs/DiffInput", {"a": "v3", "b": version}) == []) is valid
    assert (violations(f"{DIFF}#/$defs/DiffInput", {"a": version, "b": "v3"}) == []) is valid


def test_model_diff_takes_two_versions_and_nothing_else() -> None:
    assert violations(f"{DIFF}#/$defs/DiffInput", {"a": "v3", "b": {"staged": "build-01JDQ4"}}) == []
    assert violations(f"{DIFF}#/$defs/DiffInput", {"a": "v3"})
    assert violations(f"{DIFF}#/$defs/DiffInput", {"a": "v3", "b": "v4", "budget_s": 5})


def test_a_diff_result_names_a_staged_side_as_the_call_named_it() -> None:
    result = {"a": "v3", "b": {"staged": "build-01JDQ4"}, "parts": [], "budget_s": 0, "complete": True}
    assert violations(DIFF, result) == []
    assert violations(DIFF, {**result, "b": {"staged": "../x"}})


@pytest.mark.parametrize(("version", "valid"), [(v, ok) for v, ok in VERSIONS if isinstance(v, dict)])
def test_the_diff_staged_build_ref_accepts_what_model_exports_does(version: Any, valid: bool) -> None:
    assert (violations(f"{DIFF}#/$defs/DiffStagedBuildRef", version) == []) is valid
    assert (violations(f"{EXPORT}#/$defs/StagedBuildRef", version) == []) is valid


def test_the_diff_job_id_is_the_jobs_job_id() -> None:
    copy_of = {
        k: v for k, v in _schema("model/diff.schema.json")["$defs"]["DiffJobId"].items() if k != "description"
    }
    assert copy_of == _schema("jobs/job.schema.json")["$defs"]["JobId"]


def test_the_diff_saved_version_is_the_manifest_semver() -> None:
    """Bead bhn-hdcaj.4: model.diff names a saved version as store/manifest names it, bounded."""
    copy_of = _schema("model/diff.schema.json")["$defs"]["DiffSavedVersion"]
    semver = _schema("store/manifest.schema.json")["$defs"]["ManifestSemver"]
    assert copy_of["pattern"] == semver["pattern"]
    assert copy_of["maxLength"] == 256  # noqa: PLR2004 - the bound version.diff's sides have


def test_sdk_describe_takes_no_argument_and_lists_each_functions_kernels() -> None:
    assert violations(DESCRIBE, {}) == []
    assert violations(DESCRIBE, {"module": "benchhand_sdk"})
    function = {"module": "benchhand_sdk.safe", "name": "safe_cut", "signature": "(a, b)", "summary": "Cut."}
    description = f"{DESCRIBE}#/$defs/SdkDescription"
    assert (
        violations(
            description, {"sdk_version": "0.3.0", "functions": [{**function, "kernels": ["build123d"]}]}
        )
        == []
    )
    assert violations(description, {"sdk_version": "0.3.0", "functions": [{**function, "kernels": []}]})
    assert violations(
        description, {"sdk_version": "0.3.0", "functions": [{**function, "kernels": ["freecad"]}]}
    )


@dataclass(frozen=True)
class _RunInputs:
    """A run's inputs as a body factory sees them, with no project and no configuration file."""

    project_root: Path | None = None
    config_files: tuple[ConfigRead, ...] = ()
    session: ProjectSession = field(default_factory=lambda: OneShotSession(None))
    jobs: JobServicePort = field(default_factory=NoJobService)
    home: Path | None = None
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)
    providers: ProviderHost | None = None

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


SHIPPED_FLAGS = defined_flags(ROOT / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml")


def _mcp_kernel_view(enabled: set[str], tmp_path: Path) -> list[str]:
    """The kernel tools of the MCP view of a run in a project with a provider host. The model tools that read or write
    a model are bound to the run's host and are neither listed nor dispatched without one (spec 016, FR-053)."""
    paths = ConfigPaths(
        user_file=tmp_path / "user" / "benchhand.toml",
        project_file=tmp_path / "project" / "benchhand.toml",
        home=tmp_path / "home",
    )
    host = ProviderHost(load_config(paths), project_root=tmp_path / "project")
    try:
        registry, _chain = build_chain(
            _RunInputs(providers=host), defined_flags=SHIPPED_FLAGS, enabled_flags=enabled
        )
        return sorted(name for name in registry.view(Surface.mcp) if name.startswith(("model.", "sdk.")))
    finally:
        host.close()


def test_with_kernel_tools_off_the_mcp_view_holds_sdk_describe_and_no_model_tool(tmp_path: Path) -> None:
    assert "kernel-tools" in SHIPPED_FLAGS
    assert _mcp_kernel_view(set(), tmp_path) == ["sdk.describe"]


def test_with_kernel_tools_on_the_mcp_view_holds_all_eight_model_tools(tmp_path: Path) -> None:
    assert _mcp_kernel_view({"kernel-tools"}, tmp_path) == [*KERNEL_TOOLS, "sdk.describe"]


def test_the_kernel_tools_flag_ships_on_with_its_owner_and_removal_date() -> None:
    assert (KERNEL_TOOLS_FLAG.key, KERNEL_TOOLS_FLAG.default, KERNEL_TOOLS_FLAG.owner) == (
        "kernel-tools",
        False,
        "spec 016",
    )
    assert KERNEL_TOOLS_FLAG.remove_by == date(2027, 6, 30)
    assert KERNEL_TOOLS_FLAG in FLAGS
    shipped = yaml.safe_load(FLAGS_FILE.read_text(encoding="utf-8"))["flags"]["kernel-tools"]
    assert shipped["variants"][shipped["defaultVariant"]] is True


def _history() -> str:
    """Every contract's version history page, as one text."""
    return "\n\n".join(page.read_text(encoding="utf-8") for page in sorted(HISTORY_PAGES.rglob("*.md")))


def test_the_versioning_doc_lists_the_five_tool_contracts_at_0_1_0() -> None:
    doc = _history()
    for contract in ("model/build", "model/export", "model/inspect", "sdk/describe"):
        assert f"`{contract}.schema.json` (version `0.2.0`) is provisional." in doc
        assert (
            _schema(f"{contract}.schema.json")["x-version"],
            _schema(f"{contract}.schema.json")["x-status"],
        ) == (
            {"model/build": "0.4.0", "model/export": "0.3.0", "model/inspect": "0.3.0"}.get(
                contract, "0.2.0"
            ),
            "provisional",
        )
    assert "`model/build.schema.json` moves from 0.2.0 to 0.3.0" in doc
    assert "`model/build.schema.json` moves from 0.3.0 to 0.4.0" in doc
    assert "`model/diff.schema.json` 0.1.0 also holds `DiffInput`" in doc
    assert (
        "`model/diff.schema.json` 0.2.0 lets `model.diff` compare a staged build as well as a sealed version"
        in doc
    )


# kernel/build-jobs: the internal child jobs (spec 016, FR-060, FR-061; research R18; bead bhn-d5n0h) ---------------

BUILD_JOBS = f"{CONTRACTS}kernel/build-jobs.schema.json"
JOB = f"{CONTRACTS}jobs/job.schema.json"
INTERNAL_FOLDER = files("benchhand_contracts").joinpath("internal_tools")
CHILD_TOOLS = {
    "kernel.build_parts": f"{BUILD_JOBS}#/$defs/PartsJobInput",
    "kernel.build_assemble": f"{BUILD_JOBS}#/$defs/AssembleJobInput",
}


def _build_jobs() -> dict[str, Any]:
    return _schema("kernel/build-jobs.schema.json")


def _internal_entries() -> dict[str, dict[str, Any]]:
    registry = json.loads(INTERNAL_FOLDER.joinpath("registry.json").read_text())
    return {entry["descriptor"]["name"]: entry for entry in registry["tools"]}


def _child(name: str) -> dict[str, Any]:
    return copy.deepcopy(_build_jobs()["$defs"][name]["examples"][0])


def test_build_jobs_is_provisional_at_0_1_0_and_jobs_job_is_4_1_0() -> None:
    assert (_build_jobs()["x-version"], _build_jobs()["x-status"]) == ("0.2.0", "provisional")
    assert _schema("jobs/job.schema.json")["x-version"] == "5.0.1"
    doc = _history()
    assert "`kernel/build-jobs.schema.json` (version `0.2.0`) is provisional." in doc
    assert "`jobs/job.schema.json` 4.1.0 adds three members to `OwnToolJobKind`" in doc
    assert "`JobKind` admits `_` for the same reason" in doc


def test_every_own_tool_job_kind_is_a_job_kind_the_journal_and_jobs_start_accept() -> None:
    """4.1.0's child kinds hold `_`, which 4.1.0's JobKind pattern lets through (FR-061)."""
    defs = _schema("jobs/job.schema.json")["$defs"]
    kind = re.compile(defs["JobKind"]["pattern"])
    assert [member for member in defs["OwnToolJobKind"]["enum"] if not kind.fullmatch(member)] == []
    assert defs["JobKind"]["pattern"] == "^[a-z][a-z0-9./_-]{0,63}$"


def test_build_jobs_own_tool_job_kinds_hold_the_three_build_kinds() -> None:
    assert _schema("jobs/job.schema.json")["$defs"]["OwnToolJobKind"]["enum"] == [
        "version/seal",
        "release/package",
        "model/build",
        "kernel/build_parts",
        "kernel/build_assemble",
    ]


@pytest.mark.parametrize(
    ("definition", "stage"), [("PartsJobInput", "parts"), ("AssembleJobInput", "assemble")]
)
def test_build_jobs_a_parts_and_an_assemble_example_validate(definition: str, stage: str) -> None:
    example = _child(definition)
    assert example["params"]["stage"] == stage
    assert violations(f"{BUILD_JOBS}#/$defs/{definition}", example) == []


def test_build_jobs_every_result_example_validates_and_names_artifacts_by_part_or_model() -> None:
    examples = _build_jobs()["examples"]
    assert [example["output"]["stage"] for example in examples] == ["parts", "assemble"]
    for example in examples:
        assert violations(BUILD_JOBS, example) == []
    assert [sorted(artifact) for artifact in examples[1]["artifacts"]] == [
        ["bytes", "model", "role", "sha256"]
    ]


@pytest.mark.parametrize(
    ("definition", "field", "target"),
    [
        ("PartsJobInput", "params", "KernelBuildPartsInput"),
        ("AssembleJobInput", "params", "KernelBuildAssembleInput"),
    ],
)
def test_build_jobs_each_input_names_its_stage_params_by_reference_and_copies_no_field(
    definition: str, field: str, target: str
) -> None:
    schema = _build_jobs()["$defs"][definition]
    assert schema["additionalProperties"] is False
    assert sorted(schema["properties"]) == ["params", "parent_job_id", "provider"]
    assert schema["properties"][field] == {"$ref": f"../provider/protocol.schema.json#/$defs/{target}"}
    assert schema["properties"]["parent_job_id"] == {"$ref": "../jobs/job.schema.json#/$defs/JobId"}


def test_build_jobs_the_result_names_a_pathless_output_not_the_providers_raw_one() -> None:
    output = _build_jobs()["properties"]["output"]
    assert {key: value for key, value in output.items() if key != "description"} == {
        "$ref": "#/$defs/BuildJobOutput"
    }
    assert "KernelBuildOutput" not in json.dumps(_build_jobs())


def _property_names(node: Any) -> set[str]:
    """Every property name written anywhere under ``node``, a schema or an example."""
    if isinstance(node, dict):
        names = set(node.get("properties", {})) if isinstance(node.get("properties"), dict) else set()
        return names.union(*(_property_names(value) for value in node.values()))
    if isinstance(node, list):
        return set().union(*(_property_names(value) for value in node))
    return set()


def test_build_jobs_the_output_holds_no_path_or_file_field() -> None:
    output = _build_jobs()["$defs"]
    names = _property_names([output[name] for name in ("BuildJobOutput", "BuildJobPartsOutput")])
    names |= _property_names([output["BuildJobPartResult"], output["BuildJobAssembleOutput"]])
    assert names.isdisjoint({"path", "record", "files", "sha256"})
    assert sorted(output["BuildJobPartResult"]["properties"]) == [
        "error",
        "pn",
        "seconds",
        "status",
        "warnings",
    ]
    assert sorted(output["BuildJobAssembleOutput"]["properties"]["models"]["items"]["properties"]) == [
        "model"
    ]


@pytest.mark.parametrize(
    ("where", "change"),
    [
        ("parts", {"record": "parts/LMP-0003/build.json"}),
        ("parts", {"path": "/work/lamp/out/parts/LMP-0003/part.step"}),
        (
            "assemble",
            {"files": [{"path": "/work/lamp/out/models/LMP-0003/product.step", "sha256": "4" * 64}]},
        ),
    ],
)
def test_build_jobs_a_provider_output_with_a_path_is_refused(where: str, change: dict[str, Any]) -> None:
    result = copy.deepcopy(_build_jobs()["examples"][0 if where == "parts" else 1])
    assert violations(BUILD_JOBS, result) == []
    entry = result["output"]["parts" if where == "parts" else "models"][0]
    entry.update(change)
    assert violations(BUILD_JOBS, result)


def test_build_jobs_a_part_result_keeps_the_providers_diagnostics_rules() -> None:
    result = copy.deepcopy(_build_jobs()["examples"][0])
    part = result["output"]["parts"][0]
    failed = {**part, "status": "fail", "error": {"code": "kernel.model_raised", "message": "ValueError: x"}}
    for accepted in (part, failed):
        assert violations(BUILD_JOBS, {**result, "output": {**result["output"], "parts": [accepted]}}) == []
    for refused in (
        {**part, "status": "fail"},
        {**part, "error": failed["error"]},
        {**failed, "error": {"code": "kernel.agreement_unknown", "message": "m"}},
        {**part, "warnings": ["w"] * 65},
    ):
        assert violations(BUILD_JOBS, {**result, "output": {**result["output"], "parts": [refused]}})


def test_build_jobs_the_part_diagnostics_are_the_protocols_one_definition() -> None:
    protocol = _protocol()["$defs"]
    shared = protocol["KernelPartDiagnostics"]["properties"]
    assert sorted(shared) == ["error", "pn", "seconds", "status", "warnings"]
    assert sorted(protocol["KernelPartResult"]["properties"]) == sorted([*shared, "record"])
    for name in sorted(shared):
        assert protocol["KernelPartResult"]["properties"][name] == shared[name]
        child = json.dumps(_build_jobs()["$defs"]["BuildJobPartResult"]["properties"][name])
        assert json.loads(child.replace("../provider/protocol.schema.json#", "#")) == shared[name]


@pytest.mark.parametrize("definition", ["PartsJobInput", "AssembleJobInput"])
def test_build_jobs_an_input_that_inlines_the_protocols_fields_in_place_of_the_reference_is_refused(
    definition: str,
) -> None:
    example = _child(definition)
    inlined = {
        "parent_job_id": example["parent_job_id"],
        "provider": example["provider"],
        **example["params"],
    }
    assert sorted(_paths(f"{BUILD_JOBS}#/$defs/{definition}", inlined)) == [
        ("", f"{BUILD_JOBS}#/$defs/{definition}/additionalProperties"),
        ("", f"{BUILD_JOBS}#/$defs/{definition}/required"),
    ]


def test_build_jobs_a_parts_input_refuses_the_assemble_stage_and_the_reverse() -> None:
    parts, assemble = _child("PartsJobInput"), _child("AssembleJobInput")
    assert violations(f"{BUILD_JOBS}#/$defs/PartsJobInput", {**parts, "params": assemble["params"]})
    assert violations(f"{BUILD_JOBS}#/$defs/AssembleJobInput", {**assemble, "params": parts["params"]})


@pytest.mark.parametrize(
    "change",
    [
        {"provider": "freecad"},
        {"provider": "kernel-occ"},
        {"parent_job_id": ""},
        {"params": None},
    ],
)
def test_build_jobs_an_input_with_another_provider_or_no_parent_is_refused(change: dict[str, Any]) -> None:
    assert violations(f"{BUILD_JOBS}#/$defs/PartsJobInput", {**_child("PartsJobInput"), **change})


def test_build_jobs_the_result_schema_has_no_path_field() -> None:
    schema = _build_jobs()
    assert sorted(schema["properties"]) == ["artifacts", "output", "provider"]
    assert sorted(schema["$defs"]["BuildJobPartArtifact"]["properties"]) == ["bytes", "pn", "role", "sha256"]
    assert sorted(schema["$defs"]["BuildJobModelArtifact"]["properties"]) == [
        "bytes",
        "model",
        "role",
        "sha256",
    ]
    result = copy.deepcopy(schema["examples"][0])
    result["artifacts"][0]["path"] = "/work/lamp/out/parts/LMP-0003/part.step"
    assert violations(BUILD_JOBS, result)
    result = copy.deepcopy(schema["examples"][0])
    result["path"] = "/work/lamp/out"
    assert violations(BUILD_JOBS, result)


@pytest.mark.parametrize(
    ("artifact", "valid"),
    [
        ({"pn": "LMP-0003", "role": "step", "bytes": 1}, True),
        ({"model": "lamp", "role": "product-step", "bytes": 1}, True),
        ({"model": "LMP-0003", "role": "scene-glb", "bytes": 0}, True),
        ({"pn": "LMP-0003", "model": "lamp", "role": "step", "bytes": 1}, False),
        ({"role": "step", "bytes": 1}, False),
        ({"pn": "LMP-0003", "role": "Step", "bytes": 1}, False),
        ({"pn": "LMP-0003", "role": "step", "bytes": -1}, False),
        ({"pn": "LMP-0003", "role": "step", "bytes": 1, "sha256": "abc"}, False),
    ],
)
def test_build_jobs_an_artifact_names_a_part_or_a_model_with_its_role_digest_and_size(
    artifact: dict[str, Any], valid: bool
) -> None:
    instance = {"sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08", **artifact}
    assert (violations(f"{BUILD_JOBS}#/$defs/BuildJobArtifact", instance) == []) is valid


def test_build_jobs_model_name_is_a_reference_to_the_protocols_kernel_model_name() -> None:
    reference = {"$ref": "../provider/protocol.schema.json#/$defs/KernelModelName"}
    defs = _build_jobs()["$defs"]
    assert "BuildJobModelName" not in defs
    assert defs["BuildJobModelArtifact"]["properties"]["model"] == reference
    assert defs["BuildJobAssembleOutput"]["properties"]["models"]["items"]["properties"]["model"] == reference
    assert (
        _protocol()["$defs"]["KernelModelName"]["pattern"] == "^([a-z][a-z0-9_-]*|[A-Z0-9][A-Z0-9-]{1,31})$"
    )


def test_build_jobs_each_descriptor_has_execution_mode_job_and_the_flag_kernel_tools() -> None:
    entries = _internal_entries()
    assert sorted(entries) == ["kernel.build_assemble", "kernel.build_parts"]
    for name, input_id in CHILD_TOOLS.items():
        entry, descriptor = entries[name], entries[name]["descriptor"]
        assert (descriptor["execution_mode"], descriptor["flag"]) == ("job", "kernel-tools"), name
        assert (descriptor["stage_gate_class"], descriptor["access"], descriptor["phase"]) == (
            "none",
            "write",
            4,
        )
        assert "idempotency_key" not in descriptor
        assert entry["input"] == {"id": input_id, "version": "0.2.0"}
        assert entry["payload"] == {"id": BUILD_JOBS, "version": "0.2.0"}
        assert ToolDescriptor.model_validate(descriptor).name == name


def test_build_jobs_the_public_registry_folder_holds_neither_descriptor() -> None:
    assert not {"kernel.build_parts", "kernel.build_assemble"} & set(_registry_entries())
    public = sorted(path.name for path in TOOLS_FOLDER.iterdir())
    assert [name for name in public if name.startswith("kernel.")] == []
    internal = sorted(path.name for path in INTERNAL_FOLDER.iterdir())
    assert internal == [
        "kernel.build_assemble.input.schema.json",
        "kernel.build_assemble.output.schema.json",
        "kernel.build_parts.input.schema.json",
        "kernel.build_parts.output.schema.json",
        "registry.json",
    ]


def test_build_jobs_the_internal_registry_loads_on_its_own_with_the_schemas_of_each_child() -> None:
    def never(_call: CallState) -> Any:
        raise AssertionError("a child body is never called here")

    registry = ToolRegistry.load(
        dict.fromkeys(CHILD_TOOLS, never),
        defined_flags=SHIPPED_FLAGS,
        enabled_flags={"kernel-tools"},
        folder=INTERNAL_FOLDER,
    )
    for name, input_id in CHILD_TOOLS.items():
        schemas = registry.schemas(name)
        assert schemas.input_schema["x-contract"] == {"id": input_id, "version": "0.2.0"}
        assert schemas.output_schema["x-payload"] == {"id": BUILD_JOBS, "version": "0.2.0"}
        example = _child(input_id.rpartition("/")[2])
        assert list(Draft202012Validator(schemas.input_schema).iter_errors(example)) == []


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.debug, Surface.cli])
def test_build_jobs_no_surface_view_holds_or_dispatches_a_child_descriptor(
    surface: Surface, tmp_path: Path
) -> None:
    registry, chain = build_chain(_RunInputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert "model.build" in registry.view(surface)
    assert not set(CHILD_TOOLS) & set(registry.view(surface))
    where = CallContext(
        project_root=tmp_path, session_id="s", call_id="c", benchhand_version="0.3.0", surface=surface
    )
    for name in CHILD_TOOLS:
        result = chain.call(name, json.dumps(_child(CHILD_TOOLS[name].rpartition("/")[2])).encode(), where)
        assert [finding.code for finding in result.findings] == ["chain.dispatch.unknown_tool"], name


# ---- tool_reach: a pass carries its evidence ------------------------------------------------------------


def _reach_pass_mutations() -> dict[str, dict[str, Any]]:
    """The 50 mm pass example as a `kernel/inspect` output, and each mutation that claims travel without the
    evidence for it."""
    valid = _example("KernelToolReachOutput")

    def changed(edit: Any) -> dict[str, Any]:
        copied = copy.deepcopy(valid)
        edit(copied["values"], copied["values"]["reaches"][0] if copied["values"]["reaches"] else None)
        return copied

    return {
        "the example": valid,
        "no reach": changed(lambda values, _: values.update(reaches=[])),
        "no sample": changed(lambda _, subject: subject.update(samples=0)),
        "one sample": changed(lambda _, subject: subject.update(samples=1)),
        "no interval": changed(lambda _, subject: subject.update(intervals=[])),
        "no travel": changed(lambda _, subject: subject.update(measured=0.0)),
        "an unbounded interval": changed(
            lambda _, subject: subject["intervals"][0].update(status="unbounded", obstacles=["bracket"])
        ),
        "a collision interval": changed(
            lambda _, subject: subject["intervals"][0].update(status="collision", obstacles=["bracket"])
        ),
        "a clear interval with an obstacle": changed(
            lambda _, subject: subject["intervals"][0].update(obstacles=["bracket"])
        ),
        "a clear interval with an omitted obstacle": changed(
            lambda _, subject: subject["intervals"][0].update(obstacles_omitted=1)
        ),
        "a clear interval of zero travel": changed(lambda _, subject: subject["intervals"][0].update(to=0.0)),
        "a clear interval that starts past 0": changed(
            lambda _, subject: subject["intervals"][0].update(**{"from": 10.0})
        ),
        "two clear intervals": changed(
            lambda _, subject: subject.update(
                intervals=[
                    {"from": 0.0, "to": 25.0, "status": "clear", "obstacles": []},
                    {"from": 25.0, "to": 50.0, "status": "clear", "obstacles": []},
                ]
            )
        ),
    }


def test_a_tool_reach_pass_without_its_evidence_is_refused() -> None:
    """A pass needs a reach, two samples at least, positive travel and exactly one interval, clear of every obstacle
    from 0 to a travel above 0: each mutation of the example that lacks one is refused, and the example itself is
    accepted."""
    cases = _reach_pass_mutations()
    assert {name: bool(violations(_def("KernelInspectOutput"), each)) for name, each in cases.items()} == {
        name: name != "the example" for name in cases
    }


@needs_ajv
def test_the_ajv_validator_refuses_a_tool_reach_pass_without_its_evidence() -> None:
    cases = _reach_pass_mutations()
    verdicts = ajv_verdicts(
        VALIDATORS / "provider/protocol.validate.js",
        list(cases.values()),
        export="validateKernelInspectOutput",
    )
    assert dict(zip(cases, verdicts, strict=True)) == {name: name == "the example" for name in cases}
