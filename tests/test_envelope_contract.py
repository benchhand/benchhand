# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rules of envelope/envelope.schema.json that tie the parts of a tool result to its status."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
from collections.abc import Callable
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import ContractRefusal, Envelope, violations
from benchhand_contracts.models.envelope.envelope_schema import BenchhandMcpToolResultEnvelopeProvisional

ENVELOPE_ID = "https://benchhand.github.io/benchhand/contracts/envelope/envelope.schema.json"
REPO_ROOT = Path(__file__).resolve().parents[1]
AJV_VALIDATOR = REPO_ROOT / "ui" / "shared" / "contracts" / "envelope" / "envelope.validate.js"
AJV_READY = (
    shutil.which("node") is not None and (REPO_ROOT / "ui" / "shared" / "node_modules" / "ajv").is_dir()
)


def _example(status: str) -> dict[str, Any]:
    schema = json.loads((files("benchhand_contracts") / "schemas/envelope/envelope.schema.json").read_text())
    return copy.deepcopy(next(example for example in schema["examples"] if example["status"] == status))


@pytest.mark.parametrize("status", ["ok", "refused", "pending", "error"])
def test_each_status_has_a_valid_example(status: str) -> None:
    assert violations(ENVELOPE_ID, _example(status)) == []


@pytest.mark.parametrize("status", ["refused", "pending", "error"])
def test_a_verdict_belongs_only_to_an_ok_result(status: str) -> None:
    envelope = {**_example(status), "verdict": "pass"}
    assert violations(ENVELOPE_ID, envelope)


def test_a_refusal_gives_a_reason_and_a_next_action() -> None:
    without_reason = _example("refused")
    del without_reason["reason"]
    without_action = {**_example("refused"), "next_actions": []}
    assert violations(ENVELOPE_ID, without_reason)
    assert violations(ENVELOPE_ID, without_action)


def test_a_job_handle_comes_with_a_pending_result_only() -> None:
    without_job = _example("pending")
    del without_job["job"]
    job_on_ok = {**_example("ok"), "job": _example("pending")["job"]}
    assert violations(ENVELOPE_ID, without_job)
    assert violations(ENVELOPE_ID, job_on_ok)


def test_an_error_carries_a_finding() -> None:
    assert violations(ENVELOPE_ID, {**_example("error"), "findings": []})


def test_an_artifact_path_is_absolute() -> None:
    envelope = _example("ok")
    envelope["artifacts"][0]["path"] = "hw/checks/v3/static/result.json"
    assert [violation.pointer for violation in violations(ENVELOPE_ID, envelope)] == ["/artifacts/0/path"]


@pytest.mark.parametrize("status", ["ok", "refused", "pending", "error"])
def test_every_result_says_whether_it_ran_warm(status: str) -> None:
    envelope = _example(status)
    del envelope["warm"]
    assert [violation.pointer for violation in violations(ENVELOPE_ID, envelope)] == [""]


def test_a_cold_result_gives_its_reason() -> None:
    envelope = {**_example("ok"), "warm": False}
    del envelope["warm_reason"]
    assert [violation.pointer for violation in violations(ENVELOPE_ID, envelope)] == [""]


def test_a_result_that_ran_no_provider_is_warm_with_that_reason() -> None:
    envelope = {**_example("ok"), "warm": True, "warm_reason": "no provider ran"}
    assert violations(ENVELOPE_ID, envelope) == []


def test_a_warm_reason_has_at_most_200_characters() -> None:
    at_bound = {**_example("ok"), "warm": False, "warm_reason": "c" * 200}
    over_bound = {**_example("ok"), "warm": False, "warm_reason": "c" * 201}
    assert violations(ENVELOPE_ID, at_bound) == []
    assert [violation.pointer for violation in violations(ENVELOPE_ID, over_bound)] == ["/warm_reason"]


def test_an_ok_result_can_be_not_assessed() -> None:
    assert violations(ENVELOPE_ID, {**_example("ok"), "verdict": "not_assessed"}) == []


def test_an_invalid_verdict_reports_the_named_verdict_rule() -> None:
    # docs/contract/versioning.md, envelope 0.5.0: the rule moved from the inline enum to the named Verdict.
    [violation] = violations(ENVELOPE_ID, {**_example("ok"), "verdict": "passed"})
    assert (violation.pointer, violation.schema_path) == ("/verdict", f"{ENVELOPE_ID}#/$defs/Verdict/enum")


@pytest.mark.parametrize("status", ["refused", "pending", "error"])
def test_not_assessed_belongs_only_to_an_ok_result(status: str) -> None:
    assert violations(ENVELOPE_ID, {**_example(status), "verdict": "not_assessed"})


def _accepted_warm_cases() -> list[dict[str, Any]]:
    examples = [_example(status) for status in ("ok", "refused", "pending", "error")]
    no_provider = {**_example("ok"), "warm": True, "warm_reason": "no provider ran"}
    at_bound = {**_example("ok"), "warm": False, "warm_reason": "c" * 200}
    return [*examples, no_provider, at_bound]


def _refused_warm_cases() -> list[dict[str, Any]]:
    cold = {key: value for key, value in _example("ok").items() if key != "warm_reason"}
    over_bound = {**_example("ok"), "warm": False, "warm_reason": "c" * 201}
    return [{**cold, "warm": False}, over_bound]


def _schema_accepts(instances: list[dict[str, Any]]) -> list[bool]:
    return [violations(ENVELOPE_ID, instance) == [] for instance in instances]


def _pydantic_accepts(instances: list[dict[str, Any]]) -> list[bool]:
    accepted = []
    for instance in instances:
        try:
            Envelope.model_validate(instance)
        except ContractRefusal:
            accepted.append(False)
        else:
            accepted.append(True)
    return accepted


def _ajv_accepts(instances: list[dict[str, Any]]) -> list[bool]:
    if not AJV_READY:
        pytest.skip("needs node and `pnpm install` in ui/")
    module = json.dumps(AJV_VALIDATOR.as_uri())
    script = (
        f"const {{ validate }} = await import({module});\n"
        f"console.log(JSON.stringify({json.dumps(instances)}.map((instance) => validate(instance))));\n"
    )
    command = ["node", "--input-type=module", "-e", script]
    return json.loads(subprocess.run(command, capture_output=True, text=True, check=True).stdout)


VALIDATORS: dict[str, Callable[[list[dict[str, Any]]], list[bool]]] = {
    "json schema": _schema_accepts,
    "pydantic Envelope": _pydantic_accepts,
    "ajv": _ajv_accepts,
}


@pytest.mark.parametrize("validator", VALIDATORS.keys())
def test_every_validator_needs_a_reason_of_at_most_200_characters_when_cold(validator: str) -> None:
    accepts = VALIDATORS[validator]
    assert accepts(_accepted_warm_cases()) == [True] * len(_accepted_warm_cases())
    assert accepts(_refused_warm_cases()) == [False, False]


@pytest.mark.parametrize("validator", VALIDATORS.keys())
def test_every_validator_refuses_an_explicit_null_optional_part(validator: str) -> None:
    # The envelope has no null, so a part given as null is not the same as a part left out.
    assert VALIDATORS[validator]([{**_example("error"), "guidance": None}]) == [False]


def test_the_generated_model_alone_accepts_a_cold_result_without_a_reason() -> None:
    # datamodel-codegen drops the schema's if/then, which is why benchhand_contracts.Envelope runs the schema.
    cold_without_reason = _refused_warm_cases()[0]
    BenchhandMcpToolResultEnvelopeProvisional.model_validate(cold_without_reason)
    with pytest.raises(ContractRefusal, match="warm_reason"):
        Envelope.model_validate(cold_without_reason)


def _stamp(name_field: str) -> dict[str, Any]:
    schema = json.loads((files("benchhand_contracts") / "schemas/tool/provenance.schema.json").read_text())
    return copy.deepcopy(next(example for example in schema["examples"] if name_field in example))


def _stamped(status: str, name_field: str) -> dict[str, Any]:
    return {**_example(status), "provenance": _stamp(name_field)}


def _with_tool_and_unknown_tool() -> dict[str, Any]:
    envelope = _stamped("ok", "tool")
    envelope["provenance"]["unknown_tool"] = True
    return envelope


def _known_tool_without_contracts() -> dict[str, Any]:
    envelope = _stamped("ok", "tool")
    del envelope["provenance"]["contracts"]
    return envelope


def _input_digest_in_capitals() -> dict[str, Any]:
    envelope = _stamped("ok", "tool")
    envelope["provenance"]["inputs"][0]["sha256"] = envelope["provenance"]["inputs"][0]["sha256"].upper()
    return envelope


def _next_action_named(name: str) -> dict[str, Any]:
    envelope = _example("refused")
    envelope["next_actions"][0]["tool"] = name
    return envelope


NAMES_OUTSIDE_THE_TOOL_NAME_PATTERN = [
    "Flow.guide",
    "flow..guide",
    "flow.guide.",
    "policy set",
    "1flow.guide",
]


@pytest.mark.parametrize(("status", "name_field"), [("ok", "tool"), ("error", "unknown_tool")])
def test_an_envelope_with_a_provenance_stamp_validates(status: str, name_field: str) -> None:
    assert violations(ENVELOPE_ID, _stamped(status, name_field)) == []


@pytest.mark.parametrize(
    "envelope", [_with_tool_and_unknown_tool(), _known_tool_without_contracts(), _input_digest_in_capitals()]
)
def test_an_envelope_with_an_invalid_provenance_stamp_is_refused(envelope: dict[str, Any]) -> None:
    pointers = [violation.pointer for violation in violations(ENVELOPE_ID, envelope)]
    assert pointers
    assert all(pointer.startswith("/provenance") for pointer in pointers)


@pytest.mark.parametrize("name", NAMES_OUTSIDE_THE_TOOL_NAME_PATTERN)
def test_a_next_action_named_outside_the_tool_name_pattern_is_refused(name: str) -> None:
    pointers = [violation.pointer for violation in violations(ENVELOPE_ID, _next_action_named(name))]
    assert pointers == ["/next_actions/0/tool"]


@pytest.mark.parametrize("validator", VALIDATORS.keys())
def test_every_validator_holds_the_provenance_stamp_and_the_tool_name(validator: str) -> None:
    accepts = VALIDATORS[validator]
    valid = [
        _stamped("ok", "tool"),
        _stamped("error", "unknown_tool"),
        _next_action_named("flow.record_provisional"),
    ]
    invalid = [
        _with_tool_and_unknown_tool(),
        _known_tool_without_contracts(),
        _input_digest_in_capitals(),
        *(_next_action_named(name) for name in NAMES_OUTSIDE_THE_TOOL_NAME_PATTERN),
    ]
    assert accepts(valid) == [True] * len(valid)
    assert accepts(invalid) == [False] * len(invalid)


# Spec 008 B6: a result cut short carries truncated, with what it left out and the handle of the next part
# (FR-037 to FR-039; data-model.md, EnvelopeTruncation and RetrieveHandle).

HANDLE = "5d41402abc4b2a76b9719d911017c592"


def _truncated() -> dict[str, Any]:
    schema = json.loads((files("benchhand_contracts") / "schemas/envelope/envelope.schema.json").read_text())
    return copy.deepcopy(next(example for example in schema["examples"] if "truncated" in example))


def test_the_envelope_is_at_0_6_0_provisional() -> None:
    schema = json.loads((files("benchhand_contracts") / "schemas/envelope/envelope.schema.json").read_text())
    assert (schema["x-version"], schema["x-status"]) == ("0.6.0", "provisional")


def test_the_truncated_example_validates_with_its_counts_and_handle() -> None:
    envelope = _truncated()
    assert envelope["truncated"] == {
        "left_out": {"findings": {"error": 411, "warning": 3, "info": 0}, "payload_bytes": 0},
        "handle": HANDLE,
    }
    assert envelope["next_actions"][0]["arguments"] == {"handle": HANDLE}
    assert violations(ENVELOPE_ID, envelope) == []


@pytest.mark.parametrize(
    ("path", "pointer"),
    [
        (("findings", "error"), "/truncated/left_out/findings/error"),
        (("findings", "warning"), "/truncated/left_out/findings/warning"),
        (("findings", "info"), "/truncated/left_out/findings/info"),
        (("payload_bytes",), "/truncated/left_out/payload_bytes"),
    ],
)
def test_a_negative_left_out_count_is_refused(path: tuple[str, ...], pointer: str) -> None:
    envelope = _truncated()
    target = envelope["truncated"]["left_out"]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = -1
    assert [violation.pointer for violation in violations(ENVELOPE_ID, envelope)] == [pointer]


@pytest.mark.parametrize("field", ["left_out", "handle"])
def test_truncated_needs_its_estimate_and_its_handle(field: str) -> None:
    envelope = _truncated()
    del envelope["truncated"][field]
    assert [violation.missing for violation in violations(ENVELOPE_ID, envelope)] == [field]


@pytest.mark.parametrize(
    "handle",
    [
        "0123456789abcdef0123456789abcdef",
        "ffffffffffffffffffffffffffffffff",
    ],
)
def test_a_handle_of_32_lowercase_hexadecimal_digits_is_accepted(handle: str) -> None:
    envelope = _truncated()
    envelope["truncated"]["handle"] = handle
    assert violations(ENVELOPE_ID, envelope) == []


@pytest.mark.parametrize(
    "handle",
    [
        HANDLE[:-1],
        HANDLE + "0",
        HANDLE.upper(),
        "g" + HANDLE[1:],
        HANDLE + "\n",
        "/home/user/lamp/5d41402abc4b2a7",
        "",
    ],
)
def test_a_handle_that_isnt_32_lowercase_hexadecimal_digits_is_refused(handle: str) -> None:
    # Security review S1: the handle is opaque, so its pattern admits no project path, separator or count.
    envelope = _truncated()
    envelope["truncated"]["handle"] = handle
    assert {violation.pointer for violation in violations(ENVELOPE_ID, envelope)} == {"/truncated/handle"}


@pytest.mark.parametrize("validator", VALIDATORS.keys())
def test_every_validator_holds_the_truncation_counts_and_the_handle(validator: str) -> None:
    negative = _truncated()
    negative["truncated"]["left_out"]["findings"]["error"] = -1
    upper = _truncated()
    upper["truncated"]["handle"] = HANDLE.upper()
    accepts = VALIDATORS[validator]
    assert accepts([_truncated()]) == [True]
    assert accepts([negative, upper]) == [False, False]
