# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The env/doctor, env/setup, env/warm and rules/compile contracts and their tool descriptors (spec 009, plan
Contracts 2 to 5 and Spec 011 conformance; data-model.md, "Doctor input and report", "Setup input and result",
"Warm-up", "Rules compile")."""

from __future__ import annotations

import copy
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_core.middleware import Surface, ToolRegistry
from benchhand_core.middleware.descriptors import (
    DeclaredTool,
    ToolDescriptor,
    check_descriptors,
    defined_flags,
)
from registry_bodies import shipped_bodies

BASE = "https://benchhand.dev/contracts"
DOCTOR_ID = f"{BASE}/env/doctor.schema.json"
SETUP_ID = f"{BASE}/env/setup.schema.json"
COMPILE_ID = f"{BASE}/rules/compile.schema.json"
WARM_ID = f"{BASE}/env/warm.schema.json"
WARM_REPORT_ID = f"{WARM_ID}#/$defs/WarmReport"
WARM_ENVIRONMENT_ID = f"{WARM_ID}#/$defs/WarmEnvironment"
REPORT_ID = f"{DOCTOR_ID}#/$defs/DoctorReport"
CHECK_ID = f"{DOCTOR_ID}#/$defs/DoctorCheck"
RESULT_ID = f"{SETUP_ID}#/$defs/SetupResult"
STEP_ID = f"{SETUP_ID}#/$defs/SetupStep"
PAYLOAD_ID = f"{COMPILE_ID}#/$defs/RulesCompilePayload"
RULE_LIST_COMPILE_REF = "../cel/bundle.schema.json#/$defs/RuleListCompile"
SHA256_REF = "../provider/protocol.schema.json#/$defs/Sha256"
DIGEST = "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c4b5a69788796a5b4c3d2e1f0"
REPO_ROOT = Path(__file__).resolve().parents[1]
FLAGS_FILE = REPO_ROOT / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml"
TOOLS = files("benchhand_contracts") / "tools"

# plan.md, Spec 011 conformance: each tool's descriptor fields.
CONFORMANCE = {
    "env.doctor": {
        "title": "Check the machine",
        "access": "read",
        "input": DOCTOR_ID,
        "payload": REPORT_ID,
        "version": "0.3.0",
        "phase": 3,
        "annotations": {"read_only": True, "destructive": False, "idempotent": True, "open_world": False},
    },
    "env.setup": {
        "title": "Set up the machine",
        "access": "admin",
        "input": SETUP_ID,
        "payload": RESULT_ID,
        "version": "0.4.0",
        "phase": 3,
        "annotations": {"read_only": False, "destructive": False, "idempotent": True, "open_world": True},
    },
    "rules.compile": {
        "title": "Compile rule lists",
        "access": "admin",
        "input": COMPILE_ID,
        "payload": PAYLOAD_ID,
        "version": "0.3.0",
        "phase": 3,
        "annotations": {"read_only": False, "destructive": False, "idempotent": True, "open_world": False},
    },
    "env.warm": {
        "title": "Warm the provider environments",
        "access": "admin",
        "input": WARM_ID,
        "payload": WARM_REPORT_ID,
        "version": "0.2.0",
        "phase": 4,
        "annotations": {"read_only": False, "destructive": False, "idempotent": True, "open_world": True},
    },
}
ADMIN_TOOLS = ["env.setup", "env.warm", "rules.compile"]
MAIN_LINE = "record.main_line"
# plan.md, Spec 011 conformance: the descriptions (FR-057), copied by hand so the test doesn't read the contract.
DESCRIPTIONS = {
    "env.doctor": (
        "Reports each prerequisite on this machine with its status, and the fix for each that isn't met: uv, "
        "`benchhand.toml`, the provider manifests and environments, Chromium and the viewer cache, FreeCAD "
        "against the supported list, and the registered hosts. In a project whose profile enables FEA, it also "
        "checks the solver. Installs, downloads and starts nothing."
    ),
    "env.setup": (
        "Plans the steps that would install what is missing, and runs them when consent is given. Downloads "
        "FreeCAD only with its own consent. A step that needs FreeCAD is skipped when the download is declined "
        "or fails. Registers no host."
    ),
    "env.warm": (
        "Starts building the missing provider environments in the background, or reuses a warm-up that already "
        "runs, and reports each environment's state and progress."
    ),
    "rules.compile": (
        "Compiles each rule list under a directory with the pinned compile tool. Writes each bundle next to its "
        "list. Needs that tool installed. Downloads nothing."
    ),
}


def _schema(path: str) -> dict[str, Any]:
    return json.loads((files("benchhand_contracts") / f"schemas/{path}.schema.json").read_text())


def _entries() -> dict[str, dict[str, Any]]:
    registry = json.loads((TOOLS / "registry.json").read_text())
    return {entry["descriptor"]["name"]: entry for entry in registry["tools"]}


def _examples(path: str, definition: str) -> list[dict[str, Any]]:
    return copy.deepcopy(_schema(path)["$defs"][definition]["examples"])


def _example(path: str, definition: str, index: int) -> dict[str, Any]:
    return _examples(path, definition)[index]


def _pointers(schema_id: str, instance: Any) -> list[str]:
    return [violation.pointer for violation in violations(schema_id, instance)]


def _schema_paths(schema_id: str, instance: Any) -> list[str]:
    """The fragment of each violation's schema path, in the contract that holds the rule."""
    return [violation.schema_path.rsplit("#", 1)[1] for violation in violations(schema_id, instance)]


def _check(status: str, **fields: Any) -> dict[str, Any]:
    return {"id": "uv", "title": "uv", "owner": "cli", "required": True, "status": status} | fields


def _step(state: str, **fields: Any) -> dict[str, Any]:
    step = {
        "id": "provider.environment.kernel_cadquery",
        "title": "Build the CadQuery kernel's environment",
        "reason": "The CadQuery kernel's environment is missing.",
        "kind": "automatic",
        "needs_freecad": False,
        "state": state,
    }
    return step | fields


# The doctor report


def _folded(checks: list[dict[str, Any]]) -> str:
    """FR-022's fold, written out from the spec: only required checks count."""
    required = [check["status"] for check in checks if check["required"]]
    if "fail" in required:
        return "fail"
    if "unknown" in required or all(status == "skip" for status in required):
        return "unknown"
    return "pass"


@pytest.mark.parametrize("index", [0, 1, 2])
def test_each_example_reports_the_fold_of_its_checks(index: int) -> None:
    report = _example("env/doctor", "DoctorReport", index)

    assert report["status"] == _folded(report["checks"])


def test_the_failing_example_fails_on_a_contract_invalid_config() -> None:
    checks = {check["id"]: check for check in _example("env/doctor", "DoctorReport", 1)["checks"]}

    assert checks["config"]["required"] is True
    assert checks["config"]["status"] == "fail"
    passing = {check["id"]: check for check in _example("env/doctor", "DoctorReport", 0)["checks"]}
    assert passing["config"]["status"] == "pass"


@pytest.mark.parametrize(("index", "status"), [(0, "pass"), (1, "fail"), (2, "unknown")])
def test_the_passing_failing_and_unknown_reports_validate(index: int, status: str) -> None:
    report = _example("env/doctor", "DoctorReport", index)

    assert report["status"] == status
    assert violations(REPORT_ID, report) == []


def test_the_report_says_its_status_covers_the_required_checks_and_uses_the_shared_unknown() -> None:
    description = _schema("env/doctor")["$defs"]["DoctorReport"]["description"]

    assert "status covers the required checks only" in description
    assert "every required check is skipped" in description
    assert "An optional check never changes status" in description
    assert "shared unknown verdict of the envelope" in description


@pytest.mark.parametrize("status", ["skip", "unknown"])
def test_a_check_that_skips_or_is_unknown_without_a_reason_is_refused(status: str) -> None:
    check = _check(status, fix="Run benchhand setup.")

    assert violations(CHECK_ID, check | {"reason": "FEA is off."}) == []
    assert [v.schema_path.rsplit("#", 1)[1] for v in violations(CHECK_ID, check)] == [
        "/$defs/DoctorCheck/allOf/0/then/required"
    ]


@pytest.mark.parametrize("status", ["warn", "fail", "unknown"])
def test_a_check_that_warns_fails_or_is_unknown_without_a_fix_is_refused(status: str) -> None:
    check = _check(status, reason="The provider runtime isn't installed.")

    assert violations(CHECK_ID, check | {"fix": "Run benchhand setup."}) == []
    assert [v.schema_path.rsplit("#", 1)[1] for v in violations(CHECK_ID, check)] == [
        "/$defs/DoctorCheck/allOf/1/then/required"
    ]


def test_a_passing_check_needs_neither_reason_nor_fix() -> None:
    assert violations(CHECK_ID, _check("pass")) == []


@pytest.mark.parametrize("check_id", ["provider.environment.kernel-cadquery", "Uv", "uv.", ".uv"])
def test_a_check_id_outside_the_finding_code_segments_is_refused(check_id: str) -> None:
    assert _pointers(CHECK_ID, _check("pass", id=check_id)) == ["/id"]


def test_the_doctor_report_has_no_status_beyond_pass_fail_and_unknown() -> None:
    report = _example("env/doctor", "DoctorReport", 0) | {"status": "not_assessed"}

    assert _pointers(REPORT_ID, report) == ["/status"]


# The setup plan


@pytest.mark.parametrize("index", [0, 1, 2])
def test_the_empty_planned_and_declined_download_results_validate(index: int) -> None:
    assert violations(RESULT_ID, _example("env/setup", "SetupResult", index)) == []


def test_the_declined_download_run_skips_the_step_that_needs_freecad() -> None:
    result = _example("env/setup", "SetupResult", 2)

    needing = [step for step in result["steps"] if step["needs_freecad"]]
    assert needing
    assert all(step["state"] == "skipped" and step["skip_reason"] for step in needing)


def test_a_skipped_step_without_a_skip_reason_is_refused() -> None:
    assert violations(STEP_ID, _step("skipped", skip_reason="Not a git repository.")) == []
    assert [v.schema_path.rsplit("#", 1)[1] for v in violations(STEP_ID, _step("skipped"))] == [
        "/$defs/SetupStep/allOf/0/then/required"
    ]


def test_a_failed_step_without_a_fix_is_refused() -> None:
    assert violations(STEP_ID, _step("failed", fix="Run benchhand setup again.")) == []
    assert [v.schema_path.rsplit("#", 1)[1] for v in violations(STEP_ID, _step("failed"))] == [
        "/$defs/SetupStep/allOf/1/then/required"
    ]


def test_a_manual_step_names_no_destination() -> None:
    step = _step("planned", kind="manual")

    assert violations(STEP_ID, step) == []
    assert _pointers(STEP_ID, step | {"destination": "~/x"}) == [""]


@pytest.mark.parametrize("state", ["done", "skipped", "failed"])
def test_a_manual_step_is_never_reported_as_run(state: str) -> None:
    step = _step(state, kind="manual", skip_reason="Not needed.", fix="Run it by hand.")

    assert _schema_paths(STEP_ID, step) == ["/$defs/SetupStep/allOf/2/then/properties/state/const"]


def test_the_main_line_step_names_its_branch() -> None:
    step = _step("planned", id=MAIN_LINE, destination="~/projects/lamp/hw/product.yaml")

    assert violations(STEP_ID, step | {"branch": "main"}) == []
    assert _schema_paths(STEP_ID, step) == ["/$defs/SetupStep/allOf/3/then/required"]


def test_a_plan_whose_main_line_step_omits_the_branch_is_refused() -> None:
    result = _example("env/setup", "SetupResult", 1)
    [main_line] = [step for step in result["steps"] if step["id"] == MAIN_LINE]
    del main_line["branch"]

    assert _pointers(RESULT_ID, result) == ["/steps/0"]


def test_a_step_other_than_the_main_line_names_no_branch() -> None:
    assert _schema_paths(STEP_ID, _step("planned", branch="main")) == ["/$defs/SetupStep/allOf/3/else/not"]


def test_an_apply_without_the_reviewed_plan_digest_is_refused() -> None:
    assert violations(SETUP_ID, {"apply": True, "consent": True, "plan_sha256": DIGEST}) == []
    assert [v.missing for v in violations(SETUP_ID, {"apply": True, "consent": True})] == ["plan_sha256"]


@pytest.mark.parametrize("arguments", [{}, {"apply": False}, {"apply": True, "plan_sha256": DIGEST}])
def test_a_plan_call_and_an_apply_without_consent_pass_the_contract_for_the_body_to_judge(
    arguments: dict[str, Any],
) -> None:
    assert violations(SETUP_ID, arguments | {"download_freecad": True}) == []


def test_the_agreement_to_a_gmsh_and_calculix_download_is_no_longer_an_argument() -> None:
    """Both tools come from the FreeCAD install or PATH (bead bhn-u9dh5), so there is no download to agree to."""
    assert violations(SETUP_ID, {"download_solver": True}) != []


def test_the_plan_digest_is_on_the_input_and_the_result_as_the_protocol_sha256() -> None:
    schema = _schema("env/setup")

    assert schema["properties"]["plan_sha256"] == {
        "description": schema["properties"]["plan_sha256"]["description"],
        "$ref": SHA256_REF,
    }
    result = schema["$defs"]["SetupResult"]
    assert result["properties"]["plan_sha256"]["$ref"] == SHA256_REF
    assert "plan_sha256" in result["required"]


def test_the_plan_shows_the_root_each_destination_the_branch_and_each_download_identity() -> None:
    defs = _schema("env/setup")["$defs"]

    assert "project_root" in defs["SetupResult"]["required"]
    assert {"destination", "branch", "downloads"} <= set(defs["SetupStep"]["properties"])
    download = defs["SetupDownload"]
    assert download["properties"]["url"]["$ref"] == "../common/url.schema.json#/$defs/https_url"
    assert download["properties"]["sha256"]["$ref"] == SHA256_REF
    assert {"name", "url", "sha256"} <= set(download["required"])


def test_a_download_url_that_is_not_https_is_refused() -> None:
    result = _example("env/setup", "SetupResult", 1)
    result["steps"][1]["downloads"][0]["url"] = "http://example.com/FreeCAD.AppImage"

    assert _pointers(RESULT_ID, result) == ["/steps/1/downloads/0/url"]


# Rules compile


def test_rules_compile_payload_references_rule_list_compile() -> None:
    payload = _schema("rules/compile")["$defs"]["RulesCompilePayload"]

    assert payload["properties"]["bundles"]["items"] == {"$ref": RULE_LIST_COMPILE_REF}
    narrowing = payload["then"]["properties"]["bundles"]["items"]
    assert narrowing == {"properties": {"reason": {"const": "requested"}}}
    assert payload["if"] == {"required": ["bundles"]}


@pytest.mark.parametrize("index", [0, 1])
def test_the_compile_payload_examples_validate(index: int) -> None:
    assert violations(PAYLOAD_ID, _example("rules/compile", "RulesCompilePayload", index)) == []


def test_a_compile_for_any_reason_but_requested_is_refused() -> None:
    payload = _example("rules/compile", "RulesCompilePayload", 1)
    payload["bundles"][1]["reason"] = "source_changed"

    assert _pointers(PAYLOAD_ID, payload) == ["/bundles/1/reason"]


def test_a_compile_entry_keeps_spec_002s_rules() -> None:
    payload = _example("rules/compile", "RulesCompilePayload", 1)
    payload["bundles"][0]["sha256"] = "not-a-digest"

    assert _pointers(PAYLOAD_ID, payload) == ["/bundles/0/sha256"]


# The warm-up report


def _environment(state: str, *, reused: bool = False, **warm: Any) -> dict[str, Any]:
    return {"environment": "kernel-cadquery", "warm": {"state": state} | warm, "reused": reused}


@pytest.mark.parametrize("index", [0, 1, 2])
def test_the_empty_started_and_reused_warm_reports_validate(index: int) -> None:
    assert violations(WARM_REPORT_ID, _example("env/warm", "WarmReport", index)) == []


def test_the_warm_examples_cover_the_four_warm_up_states_and_both_reuse_values() -> None:
    entries = [entry for report in _examples("env/warm", "WarmReport") for entry in report["environments"]]

    assert {entry["warm"]["state"] for entry in entries} == {"missing", "running", "stopped", "finished"}
    assert {entry["reused"] for entry in entries} == {False, True}


def test_env_warm_takes_no_arguments() -> None:
    assert _schema("env/warm")["examples"] == [{}]
    assert violations(WARM_ID, {}) == []
    assert _pointers(WARM_ID, {"environments": ["kernel-cadquery"]}) == [""]


def test_the_warm_state_is_spec_010s_by_reference() -> None:
    properties = _schema("env/warm")["$defs"]["WarmEnvironment"]["properties"]

    assert properties["warm"]["$ref"] == "../provider/warm-state.schema.json"
    assert properties["environment"]["$ref"] == "../provider/manifest.schema.json#/$defs/ProviderName"
    assert set(_schema("env/warm")["$defs"]["WarmEnvironment"]["required"]) == {
        "environment",
        "warm",
        "reused",
    }


@pytest.mark.parametrize("state", ["missing", "running", "stopped", "finished"])
def test_each_of_spec_010s_four_warm_up_states_is_accepted(state: str) -> None:
    assert violations(WARM_ENVIRONMENT_ID, _environment(state)) == []


@pytest.mark.parametrize("state", ["ready", "built", "failed", ""])
def test_a_warm_up_state_outside_spec_010s_four_is_refused(state: str) -> None:
    assert _pointers(WARM_ENVIRONMENT_ID, _environment(state)) == ["/warm/state"]


def test_a_running_environment_carries_its_progress_line() -> None:
    entry = _environment("running", progress="Downloading cadquery (1.2 MiB)")

    assert violations(WARM_ENVIRONMENT_ID, entry) == []
    assert _pointers(WARM_ENVIRONMENT_ID, _environment("running", progress="one\ntwo")) == ["/warm/progress"]


@pytest.mark.parametrize("state", ["missing", "stopped", "finished"])
def test_progress_on_a_warm_up_that_is_not_running_is_refused(state: str) -> None:
    assert _pointers(WARM_ENVIRONMENT_ID, _environment(state, progress="resolving")) == ["/warm"]


@pytest.mark.parametrize("state", ["running", "stopped", "finished"])
def test_a_reused_warm_up_reports_its_state(state: str) -> None:
    assert violations(WARM_ENVIRONMENT_ID, _environment(state, reused=True)) == []


def test_a_reused_warm_up_is_never_missing() -> None:
    assert _schema_paths(WARM_ENVIRONMENT_ID, _environment("missing", reused=True)) == [
        "/$defs/WarmEnvironment/then/properties/warm/properties/state/not"
    ]


def test_an_environment_without_the_reuse_flag_is_refused() -> None:
    entry = _environment("running")
    del entry["reused"]

    assert [v.missing for v in violations(WARM_ENVIRONMENT_ID, entry)] == ["reused"]
    assert _pointers(WARM_ENVIRONMENT_ID, entry | {"reused": "yes"}) == ["/reused"]


def test_an_environment_named_outside_the_provider_name_pattern_is_refused() -> None:
    assert _pointers(WARM_ENVIRONMENT_ID, _environment("running") | {"environment": "Kernel_CadQuery"}) == [
        "/environment"
    ]


# The descriptors


@pytest.mark.parametrize("name", list(CONFORMANCE))
def test_each_descriptor_has_its_conformance_values_in_the_registry(name: str) -> None:
    expected = CONFORMANCE[name]
    entry = _entries()[name]
    descriptor = entry["descriptor"]

    assert {key: descriptor[key] for key in ("title", "access", "annotations")} == {
        key: expected[key] for key in ("title", "access", "annotations")
    }
    assert descriptor["stage_gate_class"] == "none"
    assert descriptor["execution_mode"] == "sync"
    assert descriptor["phase"] == expected["phase"]
    assert {"idempotency_key", "flag"}.isdisjoint(descriptor)
    assert entry["input"] == {"id": expected["input"], "version": expected["version"]}
    assert entry["payload"] == {"id": expected["payload"], "version": expected["version"]}


@pytest.mark.parametrize("name", list(CONFORMANCE))
def test_each_descriptor_passes_spec_011s_descriptor_check(name: str) -> None:
    entry = _entries()[name]
    input_schema = json.loads((TOOLS / entry["input_schema"]).read_text())
    declared = DeclaredTool(
        ToolDescriptor.model_validate(entry["descriptor"]),
        entry["input_schema"],
        list(input_schema.get("properties", {})),
        entry["payload"]["id"],
    )

    assert check_descriptors([declared], defined_flags(FLAGS_FILE)) == []


@pytest.mark.parametrize("name", list(DESCRIPTIONS))
def test_each_description_is_the_plans_verbatim(name: str) -> None:
    assert _entries()[name]["descriptor"]["description"] == DESCRIPTIONS[name]


def test_the_admin_tools_are_offered_on_the_cli_only_and_doctor_everywhere() -> None:
    flags = defined_flags(FLAGS_FILE)
    registry = ToolRegistry.load(shipped_bodies(), defined_flags=flags, enabled_flags=flags)

    assert set(registry.view(Surface.cli)) >= set(CONFORMANCE)
    for surface in (Surface.mcp, Surface.debug):
        offered = set(registry.view(surface))
        assert "env.doctor" in offered
        assert offered.isdisjoint(ADMIN_TOOLS)


def test_versioning_lists_env_warm_at_0_1_0_provisional() -> None:
    text = (REPO_ROOT / "docs/contract/generated/versions/env/warm.md").read_text(encoding="utf-8")

    assert "`env/warm.schema.json` (version `0.2.0`) is provisional" in text
