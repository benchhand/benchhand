# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The validation step of spec 011 (FR-035 to FR-037, FR-067; research R4; quickstart.md, scenario 5; SC-002),
run through the chain over a registry the generator writes.

Phase 2 registers no real tool, so two packaged contracts with conformance fixtures stand in for input
contracts, as in research R4's probe: the envelope (with ``ToolAnnotations`` as its payload contract and
``warm_reason`` as its idempotency key field) and the tool descriptor. The fixture test also covers every tool
the packaged ``registry.json`` holds, so it reaches the real tools once Phase 3 registers them."""

from __future__ import annotations

import importlib.util
import json
import math
import shutil
import subprocess
import sys
import types
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from importlib.resources import files
from pathlib import Path
from typing import Any, Generic, TypeVar

import pytest
from benchhand_contracts import Finding as ContractFinding
from benchhand_contracts import violations
from benchhand_contracts.models.envelope import envelope_schema
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus, Verdict
from benchhand_contracts.models.provider.protocol_schema import KernelBuildParams
from benchhand_contracts.models.tool.descriptor_schema import (
    StageGateClass,
    ToolDescriptor,
)
from benchhand_contracts.models.version.parts_schema import VersionPartsPayload
from benchhand_contracts.models.version.seal_schema import VersionSealPayload
from benchhand_core.envelope.store import ResultStore
from benchhand_core.middleware import (
    BoundTool,
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    ContractValidation,
    Envelope,
    InputModelMissing,
    JsonObject,
    StageAllowed,
    StageDecision,
    Surface,
    ToolRegistry,
    bounding,
    findings,
    parse_arguments,
    validation,
)
from benchhand_core.middleware.chain import ChainSteps, PassThroughStep, _steps_for
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.digest import arguments_digest, canonical_json
from benchhand_core.middleware.provenance import without_stamp
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from benchhand_core.middleware.validation import (
    UNREADABLE_RESULT,
    WARMTH_UNKNOWN,
    input_model,
    unreadable_result,
)
from benchhand_core.record.finding import Finding, Severity
from contracts_gen.emit import TSP, read_source
from contracts_gen.normalise import LiftedTool
from contracts_gen.python_models import DATAMODEL_CODEGEN_OPTIONS
from contracts_gen.sources import CONTRACTS_DIR, MODELS_OUT, REPO_ROOT, SCHEMAS_OUT, load_contracts
from contracts_gen.tools import FLAGS_FILE, write_tool_registry
from pydantic import AwareDatetime, BaseModel, ConfigDict, RootModel, ValidationError, create_model
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from .conftest import CONTRACTS, assert_findings_match_contract, encoded, no_argument_schemas, tool_descriptor

T = TypeVar("T")


def json_pointer(parts: Sequence[str | int]) -> str:
    """The expected pointer of ``parts``, written out here so a test asserts the pointer and not the helper that
    builds it. Every key these tests use is plain text."""
    return "".join(f"/{part}" for part in parts)


ENVELOPE_TOOL = "stand_in.envelope"
DESCRIPTOR_TOOL = "stand_in.descriptor"
ENVELOPE_ID = f"{CONTRACTS}envelope/envelope.schema.json"
DESCRIPTOR_ID = f"{CONTRACTS}tool/descriptor.schema.json"
STAND_IN_INPUTS = {ENVELOPE_TOOL: ENVELOPE_ID, DESCRIPTOR_TOOL: DESCRIPTOR_ID}
KEY_FIELD = "warm_reason"
TYPESPEC_READY = shutil.which("node") is not None and (REPO_ROOT / CONTRACTS_DIR / TSP).is_file()
"""Whether ``read_source`` can run: it needs Node and the TypeSpec compiler, which ``just test-fast`` may lack."""
SEED = "seed-5c9e"
"""A value no finding may quote (FR-026 style)."""
VALID_ENVELOPE: JsonObject = {
    "status": "ok",
    "verdict": "pass",
    "warm": False,
    "warm_reason": "the provider started cold",
    "findings": [],
    "next_actions": [],
}
PAYLOAD: JsonObject = {"read_only": True, "destructive": False, "idempotent": True, "open_world": False}


def _examples() -> dict[str, JsonObject]:
    """Every packaged conformance case, by its schema id."""
    found: dict[str, JsonObject] = {}
    pending = [files("benchhand_contracts") / "examples"]
    while pending:
        for entry in pending.pop().iterdir():
            if entry.is_dir():
                pending.append(entry)
            elif entry.name.endswith(".examples.json"):
                found |= {case["schema_id"]: case for case in json.loads(entry.read_text())["cases"]}
    return found


def _registered_inputs() -> dict[str, str]:
    """The input contract of every tool the packaged ``registry.json`` holds, by tool name."""
    registry = json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_text())
    return {tool["descriptor"]["name"]: tool["input"]["id"] for tool in registry["tools"]}


def _malformed_instances(case: JsonObject | None) -> list[Any]:
    """The one invalid instance a tool's call is tried with, as a list: the first object, else the first
    non-object (the wrong-type mutation of an input with no fields). Empty when the tool has no conformance case or
    no invalid fixture."""
    instances = [] if case is None else [fixture["instance"] for fixture in case["invalid"]]
    objects = [instance for instance in instances if isinstance(instance, dict)]
    return (objects or instances)[:1]


def _fixture_params(kind: str) -> Iterator[Any]:
    """Each valid fixture, or, for ``invalid``, exactly one malformed instance per tool (SC-002 asks for one
    malformed call per registered tool; the literal rows below cover each mutation kind). A tool with no
    conformance case, or none that is invalid, yields a ``None`` instance that fails by name."""
    examples = _examples()
    for name, input_id in {**STAND_IN_INPUTS, **_registered_inputs()}.items():
        case = examples.get(input_id)
        if kind == "invalid":
            [instance, *_] = _malformed_instances(case) or [None]
            yield pytest.param(name, instance, id=f"{name}-invalid")
        elif case is None:
            yield pytest.param(name, None, id=f"{name}-no-conformance-case")
        else:
            for index, fixture in enumerate(case[kind]):
                yield pytest.param(name, fixture, id=f"{name}-{index}-valid")


def _descriptor(name: str, key: str | None = None) -> JsonObject:
    descriptor = tool_descriptor(name).model_dump(mode="json", exclude_none=True)
    return descriptor | ({} if key is None else {"idempotency_key": key})


def _write_stand_in_registry(folder: Path) -> Path:
    """The generator's registry and bundles for the two stand-in tools, built from the packaged contracts."""
    tools = [
        LiftedTool(
            "envelope/envelope.schema.json",
            None,
            _descriptor(ENVELOPE_TOOL, KEY_FIELD),
            "../tool/descriptor.schema.json#/$defs/ToolAnnotations",
        ),
        LiftedTool("tool/descriptor.schema.json", None, _descriptor(DESCRIPTOR_TOOL), "#/$defs/NoPayload"),
    ]
    write_tool_registry(tools, load_contracts(REPO_ROOT / SCHEMAS_OUT), REPO_ROOT / MODELS_OUT, folder)
    return folder


@dataclass
class Bodies:
    """Bodies that record each call they run and return what ``result`` holds for their tool, after queueing what
    ``queued`` holds for it with ``add_finding``."""

    calls: list[CallState] = field(default_factory=list)
    result: dict[str, Envelope] = field(default_factory=dict)
    queued: dict[str, list[ContractFinding]] = field(default_factory=dict)

    def body(self, call: CallState) -> Envelope:
        self.calls.append(call)
        assert call.descriptor is not None
        name = call.descriptor.name
        for finding in self.queued.get(name, []):
            call.add_finding(finding)
        return self.result.get(name, RULED_RESULTS[name]() if name in RULED_RESULTS else ok())


def ok(payload: JsonObject | None = None) -> Envelope:
    return Envelope.model_validate(
        {"status": "ok", "warm": True, "warm_reason": NO_PROVIDER_RAN, "findings": [], "next_actions": []}
        | ({} if payload is None else {"payload": payload})
    )


def _passing_check() -> Envelope:
    return ok({"verdict": "pass", "findings": []}).model_copy(update={"verdict": Verdict.pass_})


RULED_RESULTS = {"project.check_profile": _passing_check}
"""The result a body gives by default for each tool whose output schema holds a rule of its own beyond the payload's
contract (x-tool-result): project.check_profile's ok result carries its payload's verdict on the envelope."""


@dataclass
class Tools:
    """The stand-in registry and the packaged one, each with recording bodies."""

    bodies: Bodies
    stand_ins: ToolRegistry
    registered: ToolRegistry

    def registry_of(self, name: str) -> ToolRegistry:
        return self.stand_ins if name in STAND_IN_INPUTS else self.registered

    def call(self, name: str, raw: bytes, project: Path | None = None) -> Envelope:
        """Call ``name`` from ``mcp``, or from ``cli`` when it is an admin tool, which only ``cli`` reaches. The
        stage check lets every call run, so a seal tool reaches validation; the policy tests cover refusals."""
        registry = self.registry_of(name)
        surface = Surface.mcp if name in registry.view(Surface.mcp) else Surface.cli
        slots = ChainSlots(stage_check=AnyStage())
        return registry.chain(slots).call(name, raw, context(project, surface))


class AnyStage:
    """A stage check that lets a tool of any class run at any stage."""

    def check(self, context: CallContext, stage_gate_class: StageGateClass) -> StageDecision:
        del context, stage_gate_class
        return StageAllowed()


@pytest.fixture(scope="module")
def stand_in_folder(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _write_stand_in_registry(tmp_path_factory.mktemp("tools"))


@pytest.fixture(scope="module")
def loaded_tools(stand_in_folder: Path) -> Tools:
    """The two registries, loaded once. They are read-only; the tests' state is the recording bodies'."""
    bodies = Bodies()
    flags = defined_flags(FLAGS_FILE)
    stand_ins = ToolRegistry.load(
        dict.fromkeys(STAND_IN_INPUTS, bodies.body),
        defined_flags=flags,
        enabled_flags=flags,
        folder=stand_in_folder,
    )
    registered = ToolRegistry.load(
        dict.fromkeys(_registered_inputs(), bodies.body), defined_flags=flags, enabled_flags=flags
    )
    return Tools(bodies, stand_ins, registered)


@pytest.fixture
def tools(loaded_tools: Tools) -> Tools:
    loaded_tools.bodies.calls.clear()
    loaded_tools.bodies.result.clear()
    loaded_tools.bodies.queued.clear()
    return loaded_tools


def context(project: Path | None = None, surface: Surface = Surface.mcp) -> CallContext:
    return CallContext(
        project_root=project,
        session_id="session-1",
        call_id="call-1",
        benchhand_version="0.0.0",
        surface=surface,
    )


def snapshot(folder: Path) -> dict[str, bytes]:
    """Every file of the project but the logs zone, where each call writes its audit entry (FR-043, FR-045)."""
    logs = folder / ".benchhand" / "logs"
    return {
        path.relative_to(folder).as_posix(): path.read_bytes()
        for path in folder.rglob("*")
        if path.is_file() and not path.is_relative_to(logs)
    }


def argued(found: list[Any]) -> list[tuple[str, str, str]]:
    """Each finding's code, argument pointer and schema path."""
    return [(f.code, f.argument.pointer, f.argument.schema_path) for f in found if f.argument is not None]


@pytest.mark.parametrize(("name", "instance"), list(_fixture_params("invalid")))
def test_every_invalid_fixture_of_every_input_contract_gives_one_finding_per_violation(
    tools: Tools, tmp_path: Path, name: str, instance: Any
) -> None:
    """One malformed call per tool: refused with argument findings, no body run, nothing written. The instance is
    an object, or, for an input with none that is invalid, a non-object that dispatch refuses before validation. The
    findings' own pointers and counts are pinned by the literal rows below, not recomputed from the validator
    here."""
    assert instance is not None, f"{name}'s input contract has no invalid conformance fixture"
    (tmp_path / "hw").mkdir()
    (tmp_path / "hw" / "product.yaml").write_text("record_version: 3\n")
    before = snapshot(tmp_path)

    result = tools.call(name, encoded(instance), tmp_path)

    assert result.status is EnvelopeStatus.error
    assert result.findings
    expected = (
        findings.VALIDATION_ARGUMENT_INVALID
        if isinstance(instance, dict)
        else findings.VALIDATION_ARGUMENT_NOT_JSON
    )
    assert {finding.code for finding in result.findings} == {expected}
    assert len(argued(result.findings)) == len(result.findings)
    assert all(finding.severity is Severity.error for finding in result.findings)
    assert_findings_match_contract(result.findings)
    assert tools.bodies.calls == []
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize(
    ("invalid", "expected"),
    [
        pytest.param(
            [[], {"a": 1}, {"b": 2}], [{"a": 1}], id="the-first-object-of-several-wins-over-an-array"
        ),
        pytest.param([5, [1]], [5], id="with-no-object-the-first-non-object-is-the-fallback"),
        pytest.param([], [], id="no-invalid-fixture-gives-none"),
    ],
)
def test_the_malformed_instance_of_a_tool_is_one_object_else_one_non_object_else_none(
    invalid: list[Any], expected: list[Any]
) -> None:
    assert _malformed_instances({"invalid": [{"instance": instance} for instance in invalid]}) == expected
    assert _malformed_instances(None) == []


LIMIT_GET = f"{CONTRACTS}config/limits.schema.json#/$defs/LimitGetInput"
NAME_SCHEMA = f"{LIMIT_GET}/properties/name"


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        pytest.param({}, [("", f"{LIMIT_GET}/required")], id="remove-property"),
        pytest.param(
            {"name": "providers.hook_timeout_s", "x-unknown": 1},
            [("", f"{LIMIT_GET}/additionalProperties")],
            id="add-unknown-property",
        ),
        pytest.param({"name": 5}, [("/name", f"{NAME_SCHEMA}/type")], id="wrong-type"),
    ],
)
def test_each_kind_of_malformed_call_gives_its_literal_finding(
    tools: Tools, arguments: JsonObject, expected: list[tuple[str, str]]
) -> None:
    result = tools.call("config.get", encoded(arguments))

    assert result.status is EnvelopeStatus.error
    assert len(result.findings) == len(expected)
    assert argued(result.findings) == [(findings.VALIDATION_ARGUMENT_INVALID, *row) for row in expected]
    assert tools.bodies.calls == []


def test_a_call_with_several_violations_gives_one_finding_for_each_in_order(tools: Tools) -> None:
    arguments: JsonObject = {"name": "Not A Limit", "x-unknown": 1}

    result = tools.call("config.get", encoded(arguments))

    assert result.status is EnvelopeStatus.error
    assert len(result.findings) == 2
    assert argued(result.findings) == [
        (findings.VALIDATION_ARGUMENT_INVALID, "", f"{LIMIT_GET}/additionalProperties"),
        (findings.VALIDATION_ARGUMENT_INVALID, "/name", f"{NAME_SCHEMA}/pattern"),
    ]
    assert tools.bodies.calls == []


@pytest.mark.parametrize(("name", "instance"), list(_fixture_params("valid")))
def test_the_body_gets_a_strict_model_built_from_the_canonical_bytes_of_the_whole_object(
    tools: Tools, name: str, instance: Any
) -> None:
    assert instance is not None, f"{name}'s input contract has no conformance fixtures"
    raw = encoded(instance)

    result = tools.call(name, raw)

    [call] = tools.bodies.calls
    assert isinstance(call.input, BaseModel)
    assert call.arguments is not None
    model = type(call.input)
    assert result.status is EnvelopeStatus.ok
    assert call.arguments == parse_arguments(raw)
    assert call.input == model.model_validate_json(canonical_json(call.arguments), strict=True)
    assert call.input.model_dump(mode="json", by_alias=True, exclude_unset=True) == instance


def test_the_stand_ins_get_their_generated_models(tools: Tools) -> None:
    tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE))
    tools.call(DESCRIPTOR_TOOL, encoded(_descriptor("example.tool")))

    assert [type(call.input) for call in tools.bodies.calls] == [
        envelope_schema.Envelope,
        ToolDescriptor,
    ]


def test_an_unknown_argument_is_a_finding_that_quotes_neither_its_name_nor_its_value(tools: Tools) -> None:
    result = tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE | {f"key_{SEED}": SEED}))

    [finding] = result.findings
    assert finding.code == findings.VALIDATION_ARGUMENT_INVALID
    assert finding.argument is not None
    assert (finding.argument.pointer, finding.argument.schema_path) == (
        "",
        f"{ENVELOPE_ID}#/additionalProperties",
    )
    assert SEED not in result.model_dump_json()
    assert tools.bodies.calls == []


def test_a_boolean_sent_as_a_string_is_a_finding_and_never_reaches_the_model_as_false(tools: Tools) -> None:
    sent = VALID_ENVELOPE | {"warm": "false"}
    lax = envelope_schema.Envelope.model_validate(sent)

    result = tools.call(ENVELOPE_TOOL, encoded(sent))

    assert lax.warm is False  # what a coercing validator would hand the body
    assert result.status is EnvelopeStatus.error
    assert argued(result.findings) == [
        (
            findings.VALIDATION_ARGUMENT_INVALID,
            json_pointer(["warm"]),
            f"{ENVELOPE_ID}#/properties/warm/type",
        )
    ]
    assert tools.bodies.calls == []


@pytest.mark.parametrize("value", [2**53, 2**53 + 1, -(2**53), 10**30])
def test_an_integer_outside_i_json_is_not_json_with_its_pointer_and_the_input_id(
    tools: Tools, value: int
) -> None:
    result = tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE | {"payload": {f"count_{SEED}": value}}))

    assert result.status is EnvelopeStatus.error
    assert argued(result.findings) == [
        (
            findings.VALIDATION_ARGUMENT_NOT_JSON,
            json_pointer(["payload", f"count_{SEED}"]),
            ENVELOPE_ID,
        )
    ]
    assert_findings_match_contract(result.findings)
    assert str(value) not in result.model_dump_json()
    assert tools.bodies.calls == []


def test_a_declared_argument_keeps_its_name_in_the_pointer(tools: Tools) -> None:
    result = tools.call(DESCRIPTOR_TOOL, encoded(_descriptor("example.tool") | {"phase": 2**53}))

    assert argued(result.findings) == [(findings.VALIDATION_ARGUMENT_NOT_JSON, "/phase", DESCRIPTOR_ID)]
    assert tools.bodies.calls == []


def test_the_largest_i_json_integer_passes(tools: Tools) -> None:
    result = tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE | {"payload": {"count": -(2**53 - 1)}}))

    assert result.status is EnvelopeStatus.ok
    [call] = tools.bodies.calls
    assert call.arguments is not None
    assert call.arguments["payload"] == {"count": -(2**53 - 1)}


@pytest.mark.parametrize(
    "raw", [b'{"warm": true, "warm": false}', b'{"payload": {"x": NaN}}', b'{"warm_reason": "\\ud800"}']
)
def test_a_duplicate_key_a_nan_and_a_lone_surrogate_are_not_json_at_dispatch(
    tools: Tools, raw: bytes
) -> None:
    # Dispatch's strict parser refuses these before validation, the earliest point (FR-067); the parser can't
    # give a pointer for them, so the finding names the tool.
    result = tools.call(ENVELOPE_TOOL, raw)

    assert result.status is EnvelopeStatus.error
    assert [(f.code, f.subject) for f in result.findings] == [
        (findings.VALIDATION_ARGUMENT_NOT_JSON, ENVELOPE_TOOL)
    ]
    assert tools.bodies.calls == []


@pytest.mark.parametrize(
    ("arguments", "parts"),
    [
        ({"payload": {"x": math.nan}}, ["payload", "x"]),
        ({"payload": {"x": [1, math.inf]}}, ["payload", "x", 1]),
        ({"warm_reason": "\ud800"}, ["warm_reason"]),
        ({"payload": {"\udc00": 1}}, ["payload", "*"]),
        ({"payload": {"x": (1, 2)}}, ["payload", "x"]),
    ],
)
def test_the_step_refuses_values_outside_i_json_the_parser_never_gives(
    stand_in_folder: Path, arguments: JsonObject, parts: list[str | int]
) -> None:
    step, call = direct_step(stand_in_folder)
    pointer = json_pointer(parts)

    refusal = step.check(VALID_ENVELOPE | arguments, call)

    assert refusal is not None
    assert argued(refusal.findings) == [(findings.VALIDATION_ARGUMENT_NOT_JSON, pointer, ENVELOPE_ID)]
    assert (call.arguments, call.input) == (None, None)
    assert call.refusal is not None
    assert [(r.code, r.pointer) for r in call.refusal] == [(findings.VALIDATION_ARGUMENT_NOT_JSON, pointer)]


def test_every_value_outside_i_json_is_reported_in_document_order(stand_in_folder: Path) -> None:
    step, call = direct_step(stand_in_folder)
    arguments = {"warm_reason": "\ud800", "payload": {"a": 2**60, "b": [math.nan]}}

    refusal = step.check(VALID_ENVELOPE | arguments, call)

    assert refusal is not None
    assert [f.argument.pointer for f in refusal.findings if f.argument] == [
        json_pointer(parts) for parts in (["warm_reason"], ["payload", "a"], ["payload", "b", 0])
    ]


def direct_step(folder: Path) -> tuple[ContractValidation, CallState]:
    """The envelope stand-in's validation step, called directly with values the strict parser never returns."""
    registry = ToolRegistry.load(
        dict.fromkeys(STAND_IN_INPUTS, Bodies().body), defined_flags=set(), enabled_flags=set(), folder=folder
    )
    step = ContractValidation({ENVELOPE_TOOL: registry.schemas(ENVELOPE_TOOL)})
    return step, CallState(descriptor=tool_descriptor(ENVELOPE_TOOL), context=context())


class CoercingPayload(BaseModel):
    """A model that disagrees with the envelope's open payload: lax mode would turn ``"1"`` into ``1``."""

    payload: dict[str, int]


def test_the_model_is_built_in_strict_mode_so_it_converts_no_value_the_schema_let_through(
    stand_in_folder: Path,
) -> None:
    step, call = direct_step(stand_in_folder)
    held = step._contracts[ENVELOPE_TOOL]
    step._contracts[ENVELOPE_TOOL] = replace(held, model=CoercingPayload)
    arguments = VALID_ENVELOPE | {"payload": {"n": "1"}}

    assert CoercingPayload.model_validate(arguments).payload == {"n": 1}  # what lax mode would hand the body
    assert violations(ENVELOPE_ID, arguments) == []
    with pytest.raises(ValidationError):
        step.check(arguments, call)
    assert (call.arguments, call.input) == (None, None)


@dataclass
class Seen:
    checked: list[Any] = field(default_factory=list)
    policy: list[Any] = field(default_factory=list)


class SpiedValidation(ContractValidation):
    def __init__(self, validation: ContractValidation, seen: Seen) -> None:
        self.__dict__.update(validation.__dict__)
        self.seen = seen

    def check(self, raw: JsonObject, call: CallState) -> Envelope | None:
        self.seen.checked.append(raw)
        return super().check(raw, call)


class PolicySpy(PassThroughStep):
    def __init__(self, seen: Seen) -> None:
        self.seen = seen

    def inbound(self, call: CallState) -> Envelope | None:
        self.seen.policy.append(call.arguments)
        return None


def spied_chain(tools: Tools, seen: Seen) -> Chain:
    registry = tools.stand_ins
    schemas = {name: registry.schemas(name) for name in STAND_IN_INPUTS}
    real = _steps_for(ChainSlots(), schemas)
    assert isinstance(real.validation, ContractValidation)
    steps = real._replace(validation=SpiedValidation(real.validation, seen), policy=PolicySpy(seen))
    return Chain._with_steps(registry._tools_for_chain(), ChainSteps(*steps))  # noqa: SLF001


def test_the_policy_step_and_the_body_get_the_very_object_validation_checked(tools: Tools) -> None:
    seen = Seen()

    spied_chain(tools, seen).call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE), context())

    [checked] = seen.checked
    [call] = tools.bodies.calls
    assert seen.policy[0] is checked
    assert call.arguments is checked


def test_a_key_reaches_the_body_and_the_digest_leaves_it_out(tools: Tools) -> None:
    digests: list[str] = []

    def body(call: CallState) -> Envelope:
        assert call.arguments is not None
        digests.append(arguments_digest(call.arguments, KEY_FIELD))
        return tools.bodies.body(call)

    chain = Chain(
        {ENVELOPE_TOOL: BoundTool(tool_descriptor(ENVELOPE_TOOL), body)},
        schemas={ENVELOPE_TOOL: tools.stand_ins.schemas(ENVELOPE_TOOL)},
    )
    for key in ("key-one", "key-two"):
        chain.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE | {KEY_FIELD: key}), context())

    first, second = tools.bodies.calls
    assert isinstance(first.input, envelope_schema.Envelope)
    assert isinstance(second.input, envelope_schema.Envelope)
    assert (first.input.warm_reason, second.input.warm_reason) == ("key-one", "key-two")
    assert digests[0] == digests[1]
    assert first.arguments is not None and second.arguments is not None
    # Recomputed after the bodies returned: the arguments were never changed.
    assert [
        arguments_digest(first.arguments, KEY_FIELD),
        arguments_digest(second.arguments, KEY_FIELD),
    ] == digests
    assert arguments_digest(first.arguments, None) != arguments_digest(second.arguments, None)


def test_a_payload_its_contract_refuses_gives_error_with_no_payload(tools: Tools) -> None:
    told = Finding.model_validate(
        {"code": "tool.note", "severity": "info", "subject": "tool", "message": "a note"}
    )
    result_of_body = ok({**PAYLOAD, "read_only": SEED}).model_copy(update={"verdict": Verdict.pass_})
    tools.bodies.result[ENVELOPE_TOOL] = result_of_body.model_copy(update={"findings": [told]})

    result = tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE))

    assert len(tools.bodies.calls) == 1
    assert result.status is EnvelopeStatus.error
    assert (result.payload, result.verdict) == (None, None)
    assert [(f.code, f.severity) for f in result.findings] == [
        (findings.VALIDATION_RESULT_INVALID, Severity.error),
        ("tool.note", Severity.info),
    ]
    output = tools.stand_ins.schemas(ENVELOPE_TOOL).output_schema
    where = json_pointer(["payload", "read_only"])
    assert where.endswith("/read_only")
    assert f"at {where} (rule {output['$id']}#/$defs/" in result.findings[0].message
    assert "The tool ran" in result.findings[0].message
    assert SEED not in result.model_dump_json()
    assert violations(output["$id"], result.to_wire(), registry=_registry_of(output)) == []


def test_a_valid_payload_leaves_the_result_as_the_body_gave_it(tools: Tools) -> None:
    tools.bodies.result[ENVELOPE_TOOL] = ok(PAYLOAD)

    result = tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE))

    assert result.provenance is not None
    assert without_stamp(result).model_dump() == ok(PAYLOAD).model_dump()


PARTS_TOOL = "version.parts"
DIGEST = "9f2c4e1a7b3d5f6e8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f7"
SEALED_PARTS: JsonObject = {
    "version": "v4",
    "path": ".benchhand/sealed/versions/v4",
    "manifest_sha256": DIGEST,
    "build_digest": DIGEST,
    "parts": [
        {
            "pn": "LMP-0001",
            "rev": "X2",
            "outputs": [{"path": "build/parts/LMP-0001.step", "sha256": DIGEST, "present": True}],
        }
    ],
    "assembly_outputs": [],
}


def _with_output_path(path: str) -> JsonObject:
    part = {**SEALED_PARTS["parts"][0], "outputs": [{"path": path, "sha256": DIGEST, "present": True}]}
    return {**SEALED_PARTS, "parts": [part]}


@pytest.mark.parametrize(
    ("payload", "model_accepts"),
    [
        pytest.param(_with_output_path(f"build/{SEED}\u0000.step"), False, id="nul-in-output-path"),
        pytest.param(_with_output_path(f"build/{SEED}/../../.git"), True, id="dot-dot-in-output-path"),
        pytest.param({**SEALED_PARTS, "path": "hw/versions/v4"}, True, id="prototype-path-with-build-digest"),
        pytest.param(
            {k: v for k, v in SEALED_PARTS.items() if k != "build_digest"},
            True,
            id="sealed-path-without-digest",
        ),
    ],
)
def test_a_version_parts_payload_its_published_schema_refuses_is_withheld(
    tools: Tools, payload: JsonObject, model_accepts: bool
) -> None:
    output = tools.registered.schemas(PARTS_TOOL).output_schema
    model_refusal = None
    try:
        VersionPartsPayload.model_validate(payload)
    except ValidationError as refusal:
        model_refusal = refusal
    tools.bodies.result[PARTS_TOOL] = ok(payload)

    result = tools.call(PARTS_TOOL, encoded({}))

    # The `not` and `if`/`else` rules are in the published schema only; the generated model passes those payloads.
    assert len(tools.bodies.calls) == 1
    assert result.status is EnvelopeStatus.error
    assert result.payload is None
    assert [f.code for f in result.findings] == [findings.VALIDATION_RESULT_INVALID]
    assert f"(rule {output['$id']}#/$defs/" in result.findings[0].message
    assert SEED not in result.model_dump_json()
    assert_findings_match_contract(result.findings)
    assert violations(output["$id"], result.to_wire(), registry=_registry_of(output)) == []
    assert (model_refusal is None) is model_accepts


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(SEALED_PARTS, id="sealed"),
        pytest.param(
            {
                "version": "v1",
                "path": "hw/versions/v1",
                "manifest_sha256": DIGEST,
                "parts": [{"pn": "LMP-0001", "outputs": []}],
            },
            id="prototype",
        ),
    ],
)
def test_a_version_parts_payload_its_schema_accepts_reaches_the_caller_as_given(
    tools: Tools, payload: JsonObject
) -> None:
    tools.bodies.result[PARTS_TOOL] = ok(payload)

    result = tools.call(PARTS_TOOL, encoded({"version": "v4"}))

    assert result.status is EnvelopeStatus.ok
    assert without_stamp(result).model_dump() == ok(payload).model_dump()


CHECK_PROFILE_TOOL = "project.check_profile"
FAILING_CHECK: JsonObject = {
    "verdict": "fail",
    "findings": [
        {
            "code": "profile.not_asked",
            "severity": "error",
            "path": "design/product.yaml",
            "pointer": "/flow/profile/asked/critique",
            "message": "/flow/profile/critique has no flow.profile.asked entry: its question was never asked",
        }
    ],
}


@pytest.mark.parametrize(
    ("verdict", "withheld"),
    [(Verdict.pass_, True), (None, True), (Verdict.fail, False)],
    ids=["pass-over-fail", "omitted", "fail"],
)
def test_a_check_profile_result_whose_envelope_verdict_is_not_its_payloads_is_withheld(
    tools: Tools, verdict: Verdict | None, withheld: bool
) -> None:
    """project/profile's x-tool-result rule, in the bundled output schema the chain checks each result against."""
    output = tools.registered.schemas(CHECK_PROFILE_TOOL).output_schema
    given = ok(FAILING_CHECK)
    tools.bodies.result[CHECK_PROFILE_TOOL] = (
        given if verdict is None else given.model_copy(update={"verdict": verdict})
    )

    result = tools.call(CHECK_PROFILE_TOOL, encoded({}))

    assert len(tools.bodies.calls) == 1
    if withheld:
        assert (result.status, result.payload) == (EnvelopeStatus.error, None)
        assert [f.code for f in result.findings] == [findings.VALIDATION_RESULT_INVALID]
    else:
        assert (result.status, result.verdict) == (EnvelopeStatus.ok, Verdict.fail)
    assert violations(output["$id"], result.to_wire(), registry=_registry_of(output)) == []


@pytest.mark.parametrize(
    ("queued", "keeps_truncated"),
    [(False, True), (True, True), (True, False)],
    ids=["in-the-envelope", "queued-beside-the-envelope", "queued-alone"],
)
def test_a_check_profile_pass_the_body_already_cut_over_a_failing_payload_is_withheld(
    tools: Tools, queued: bool, keeps_truncated: bool
) -> None:
    """The motivating case of the chain's already-cut guard: a body that bounds its own result sends the fallback's
    wire shape (a pass, no payload, ``chain.result.over_bound``) over a payload whose verdict is ``fail``. The
    contract's rule takes that shape, so the chain withholds it before the contract sees it. A body that leaves
    ``truncated`` out and queues the fallback's synthetic finding with ``add_finding``, which the outbound pass
    places after the check, is withheld the same way, and so is one that sends the full fallback's envelope and
    queues the finding too. The queued finding goes with its result."""
    many = {**FAILING_CHECK, "findings": FAILING_CHECK["findings"] * 100}
    failing = ok(many).model_copy(update={"verdict": Verdict.fail})
    cut = bounding.bound(failing, context(), ResultStore(), tool=CHECK_PROFILE_TOOL, budget=2_048)
    already_cut = cut.model_copy(update={"verdict": Verdict.pass_})
    assert already_cut.truncated is not None
    assert [(f.code, f.synthetic) for f in already_cut.findings] == [(findings.RESULT_OVER_BOUND, True)]
    if queued:
        tools.bodies.queued[CHECK_PROFILE_TOOL] = [
            ContractFinding.model_validate(item.model_dump(exclude_none=True))
            for item in already_cut.findings
        ]
        update: dict[str, object] = {"findings": []}
        if not keeps_truncated:
            update["truncated"] = None
        already_cut = already_cut.model_copy(update=update)
    tools.bodies.result[CHECK_PROFILE_TOOL] = already_cut

    result = tools.call(CHECK_PROFILE_TOOL, encoded({}))

    assert len(tools.bodies.calls) == 1
    assert (result.status, result.verdict, result.payload, result.truncated) == (
        EnvelopeStatus.error,
        None,
        None,
        None,
    )
    assert [f.code for f in result.findings] == [findings.RESULT_ALREADY_CUT]


@pytest.mark.parametrize("verdict", [Verdict.pass_, Verdict.fail], ids=["pass", "fail"])
def test_a_check_profile_ok_result_without_its_payload_is_withheld(tools: Tools, verdict: Verdict) -> None:
    """project/profile's x-tool-result rule: a body that leaves the payload out, as ``ResultParts.payload``'s
    default does, can't report a bare verdict, so outbound validation withholds it."""
    output = tools.registered.schemas(CHECK_PROFILE_TOOL).output_schema
    tools.bodies.result[CHECK_PROFILE_TOOL] = ok().model_copy(update={"verdict": verdict})

    result = tools.call(CHECK_PROFILE_TOOL, encoded({}))

    assert len(tools.bodies.calls) == 1
    assert (result.status, result.verdict, result.payload) == (EnvelopeStatus.error, None, None)
    assert [f.code for f in result.findings] == [findings.VALIDATION_RESULT_INVALID]
    assert violations(output["$id"], result.to_wire(), registry=_registry_of(output)) == []


def test_a_check_profile_result_over_its_bound_is_sent_as_the_chains_fallback(tools: Tools) -> None:
    """The one ok result that leaves the payload out is the chain's fallback, which the rule takes: the chain
    checks the fallback it sends and sends it, with the verdict, ``truncated`` and ``chain.result.over_bound``."""
    output = tools.registered.schemas(CHECK_PROFILE_TOOL).output_schema
    many = {**FAILING_CHECK, "findings": FAILING_CHECK["findings"] * 100}
    tools.bodies.result[CHECK_PROFILE_TOOL] = ok(many).model_copy(update={"verdict": Verdict.fail})
    slots = ChainSlots(stage_check=AnyStage(), store=ResultStore(), result_bound=8_192)

    result = tools.registered.chain(slots).call(CHECK_PROFILE_TOOL, encoded({}), context())

    assert (result.status, result.verdict, result.payload) == (EnvelopeStatus.ok, Verdict.fail, None)
    assert result.truncated is not None
    assert findings.RESULT_OVER_BOUND in [f.code for f in result.findings]
    assert findings.VALIDATION_RESULT_INVALID not in [f.code for f in result.findings]
    assert violations(output["$id"], result.to_wire(), registry=_registry_of(output)) == []


SEAL_TOOL = "version.seal"
SEALED_V4: JsonObject = {
    "version": "v4",
    "path": ".benchhand/sealed/versions/v4",
    "manifest_sha256": DIGEST,
    "build_digest": DIGEST,
    "carried": [
        {
            "kind": "analysis",
            "subject": "assembly",
            "staged_manifest_sha256": DIGEST,
            "sealed_path": ".benchhand/sealed/analysis/v4/assembly",
        }
    ],
    "not_carried": [
        {"kind": "checks", "subject": "LMP-0001", "staged_manifest_sha256": DIGEST, "reason": "other_build"}
    ],
    "managed_files_restored": [],
    "staging_removed": ["build-01JDQ3"],
    "staging_retained_bytes": 0,
}


def _with_versions_kind(field: str) -> JsonObject:
    entry = {**SEALED_V4[field][0], "kind": "versions"}
    return {**SEALED_V4, field: [entry]}


@pytest.mark.parametrize(
    ("payload", "rule"),
    [
        pytest.param(_with_versions_kind("carried"), "carried_entry/then", id="versions-carried"),
        pytest.param(
            _with_versions_kind("not_carried"), "not_carried_entry/allOf/0/then", id="versions-not-carried"
        ),
    ],
)
def test_a_version_seal_payload_its_published_schema_refuses_is_withheld(
    tools: Tools, payload: JsonObject, rule: str
) -> None:
    output = tools.registered.schemas(SEAL_TOOL).output_schema
    # The `if`/`then` and `not` rules are in the published schema only; the generated model passes the payload.
    VersionSealPayload.model_validate(payload)
    tools.bodies.result[SEAL_TOOL] = ok(payload)

    result = tools.call(SEAL_TOOL, encoded({"idempotency_key": "seal:2026-03-02:01"}))

    assert len(tools.bodies.calls) == 1
    assert result.status is EnvelopeStatus.error
    assert result.payload is None
    assert [f.code for f in result.findings] == [findings.VALIDATION_RESULT_INVALID]
    assert f"{rule}/properties/kind/not)" in result.findings[0].message
    assert_findings_match_contract(result.findings)
    assert violations(output["$id"], result.to_wire(), registry=_registry_of(output)) == []


def test_a_version_seal_payload_its_schema_accepts_reaches_the_caller_as_given(tools: Tools) -> None:
    tools.bodies.result[SEAL_TOOL] = ok(SEALED_V4)

    result = tools.call(SEAL_TOOL, encoded({"idempotency_key": "seal:2026-03-02:01"}))

    assert result.status is EnvelopeStatus.ok
    assert without_stamp(result).model_dump() == ok(SEALED_V4).model_dump()


class AddsAnInvalidFinding(PassThroughStep):
    def outbound(self, call: CallState) -> None:
        call.add_finding(
            ContractFinding.model_construct(
                code="Not A Code", severity=Severity.warning, subject="chain.provenance", message="broken"
            )
        )


def test_a_chain_added_part_that_breaks_the_contract_is_dropped_with_a_warning_naming_its_step(
    tools: Tools,
) -> None:
    registry = tools.stand_ins
    real = _steps_for(ChainSlots(), {ENVELOPE_TOOL: registry.schemas(ENVELOPE_TOOL)})
    chain = Chain._with_steps(registry._tools_for_chain(), real._replace(provenance=AddsAnInvalidFinding()))  # noqa: SLF001
    tools.bodies.result[ENVELOPE_TOOL] = ok(PAYLOAD)

    result = chain.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE), context())

    assert (result.status, result.payload) == (EnvelopeStatus.ok, PAYLOAD)
    [warning] = result.findings
    assert (warning.code, warning.severity, warning.subject) == (
        findings.VALIDATION_RESULT_INVALID,
        Severity.warning,
        "chain.provenance",
    )
    where = json_pointer(["findings", 0, "code"])
    assert f"at {where} (rule " in warning.message
    assert_findings_match_contract(result.findings)


def test_a_chain_built_without_schemas_refuses_every_call() -> None:
    ran: list[CallState] = []

    def body(call: CallState) -> Envelope:
        ran.append(call)
        return ok()

    chain = Chain({"example.tool": BoundTool(tool_descriptor("example.tool"), body)})

    result = chain.call("example.tool", encoded({}), context())

    assert result.status is EnvelopeStatus.error
    # With no contracts to name, the stamp can't be built either, and its warning stands in its place (FR-048).
    assert [f.code for f in result.findings] == [findings.VALIDATION_FAILED, findings.PROVENANCE_NOT_STAMPED]
    assert result.provenance is None
    assert ran == []


def test_a_chain_with_schemas_runs_the_call() -> None:
    chain = Chain(
        {"example.tool": BoundTool(tool_descriptor("example.tool"), lambda call: ok())},
        schemas={"example.tool": no_argument_schemas("example.tool")},
    )

    assert chain.call("example.tool", encoded({}), context()).status is EnvelopeStatus.ok


@pytest.mark.parametrize(
    "input_id",
    [
        f"{CONTRACTS}tool/example.schema.json#/$defs/Input",
        f"{CONTRACTS}tool/descriptor.schema.json#/$defs/NoSuchModel",
        f"{CONTRACTS}tool/descriptor.schema.json#/$defs/Access",
        "https://example.com/tool/descriptor.schema.json",
    ],
)
def test_an_input_contract_with_no_generated_model_refuses_to_build_the_chain(input_id: str) -> None:
    schemas = no_argument_schemas("example.tool")
    schemas.input.id = input_id

    with pytest.raises(InputModelMissing):
        Chain(
            {"example.tool": BoundTool(tool_descriptor("example.tool"), lambda call: ok())},
            schemas={"example.tool": schemas},
        )


def _registry_of(schema: JsonObject) -> Registry:
    """A registry of the one self-contained bundled schema ``schema``."""
    return Registry().with_resource(
        schema["$id"], Resource.from_contents(schema, default_specification=DRAFT202012)
    )


def bundled_violations(tools: Tools, result: Envelope) -> list[Any]:
    """The violations of ``result`` against the envelope stand-in's bundled output schema."""
    output = tools.stand_ins.schemas(ENVELOPE_TOOL).output_schema
    return violations(output["$id"], result.to_wire(), registry=_registry_of(output))


def output_pointer(tools: Tools, *parts: str | int) -> str:
    """The pointer of ``parts`` in a result of the envelope stand-in."""
    return json_pointer(parts)


def test_a_wrong_type_and_a_missing_argument_give_exactly_two_findings(tools: Tools) -> None:
    sent = _descriptor("example.tool") | {"phase": "two"}
    del sent["title"]

    result = tools.call(DESCRIPTOR_TOOL, encoded(sent))

    assert result.status is EnvelopeStatus.error
    assert sorted(argued(result.findings)) == [
        (findings.VALIDATION_ARGUMENT_INVALID, "", f"{DESCRIPTOR_ID}#/required"),
        (findings.VALIDATION_ARGUMENT_INVALID, "/phase", f"{DESCRIPTOR_ID}#/properties/phase/type"),
    ]
    assert len(result.findings) == 2
    assert tools.bodies.calls == []


@pytest.mark.parametrize("noncharacter", ["\ufdd0", "\ufdef", "\ufffe", "\uffff", "\U0001fffe", "\U0010ffff"])
def test_a_noncharacter_in_a_string_or_a_key_is_not_json(tools: Tools, noncharacter: str) -> None:
    in_value = tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE | {"warm_reason": f"cold{noncharacter}"}))
    in_key = tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE | {"payload": {f"k{noncharacter}": 1}}))

    assert argued(in_value.findings) == [
        (findings.VALIDATION_ARGUMENT_NOT_JSON, json_pointer(["warm_reason"]), ENVELOPE_ID)
    ]
    assert argued(in_key.findings) == [
        (findings.VALIDATION_ARGUMENT_NOT_JSON, json_pointer(["payload", "*"]), ENVELOPE_ID)
    ]
    assert tools.bodies.calls == []


def test_the_characters_next_to_the_noncharacters_pass(tools: Tools) -> None:
    tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE | {"warm_reason": "\ufdcf\ufdf0\ufffd\U0001fffd"}))

    assert len(tools.bodies.calls) == 1


def test_a_number_the_model_would_read_back_as_another_is_refused_before_the_body(tools: Tools) -> None:
    # RFC 8785 writes this float as 1000000000000000100, which the payload's open model reads as that integer.
    raw = encoded(VALID_ENVELOPE | {"payload": {"n": "N"}}).replace(b'"N"', b"1000000000000000128.0")
    parsed = parse_arguments(raw)

    result = tools.call(ENVELOPE_TOOL, raw)

    assert violations(ENVELOPE_ID, parsed) == []
    assert argued(result.findings) == [
        (findings.VALIDATION_ARGUMENT_NOT_JSON, json_pointer(["payload", "n"]), ENVELOPE_ID)
    ]
    assert b"1000000000000000" not in result.model_dump_json().encode()
    assert tools.bodies.calls == []


@pytest.mark.parametrize("number", [b"1e18", b"2.5", b"-0.0", b"9007199254740991"])
def test_a_number_the_model_holds_unchanged_passes(tools: Tools, number: bytes) -> None:
    raw = encoded(VALID_ENVELOPE | {"payload": {"n": "N"}}).replace(b'"N"', number)

    tools.call(ENVELOPE_TOOL, raw)

    [call] = tools.bodies.calls
    assert call.arguments == parse_arguments(raw)


def test_a_root_model_input_is_built_and_reaches_the_body() -> None:
    protocol = f"{CONTRACTS}provider/protocol.schema.json"
    schemas = no_argument_schemas("example.kernel")
    schemas.input.id = f"{protocol}#/$defs/KernelBuildParams"
    [instance, *_] = _examples()[f"{protocol}#/$defs/HookParamsBase"]["valid"]
    seen: list[CallState] = []

    def body(call: CallState) -> Envelope:
        seen.append(call)
        return ok()

    chain = Chain(
        {"example.kernel": BoundTool(tool_descriptor("example.kernel"), body)},
        schemas={"example.kernel": schemas},
    )
    result = chain.call("example.kernel", encoded(instance), context())

    assert input_model(schemas.input.id) is KernelBuildParams
    assert result.status is EnvelopeStatus.ok
    [call] = seen
    assert isinstance(call.input, KernelBuildParams)
    assert call.input.model_dump(mode="json", by_alias=True) == instance


def test_two_root_candidates_after_normalisation_raise_rather_than_pick_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = "benchhand_contracts.models.tool.collision_schema"
    module = types.ModuleType(name)
    vars(module).update(
        Root=create_model("Root", __module__=name), Other=create_model("Other", __module__=name)
    )
    monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(validation, "schema_at", lambda _document: {"$defs": {"sealed_part": {}}})

    with pytest.raises(InputModelMissing):
        input_model(f"{CONTRACTS}tool/collision.schema.json")


# The pinned generator's own output for each of these test-only schemas, made together in one run. The generator
# numbers a class name that another module of the run already has, so the definitions of two schemas differ.
COLLISION_SCHEMAS: dict[str, dict[str, Any]] = {
    # A root titled FOOBAR with the definitions foo_bar and fooBar: the generator emits FooBar, FooBar1 and FOOBAR,
    # so no class name tells one definition from the other.
    "defs_collide": {
        "title": "FOOBAR",
        "type": "object",
        "properties": {"a": {"$ref": "#/$defs/foo_bar"}, "b": {"$ref": "#/$defs/fooBar"}},
        "$defs": {
            "foo_bar": {"type": "object", "properties": {"x": {"type": "string"}}},
            "fooBar": {"type": "object", "properties": {"y": {"type": "string"}}},
        },
    },
    # The generator emits BarBaz for bar_baz and BarBaz1 for BarBaz, so a chain that bound the class named after
    # #/$defs/BarBaz would validate against the wrong model.
    "fragment_collide": {
        "title": "Root",
        "type": "object",
        "properties": {"a": {"$ref": "#/$defs/bar_baz"}, "b": {"$ref": "#/$defs/BarBaz"}},
        "$defs": {
            "bar_baz": {"type": "object", "properties": {"x": {"type": "string"}}},
            "BarBaz": {"type": "object", "properties": {"y": {"type": "string"}}},
        },
    },
    # As if flow/guide's root were retitled "Guide payload" (see the test): it generates under the title
    # GuideRequest.
    "guide_request": {
        "title": "GuideRequest",
        "type": "object",
        "properties": {"payload": {"$ref": "#/$defs/GuidePayload"}},
        "$defs": {"GuidePayload": {"type": "object", "properties": {"x": {"type": "string"}}}},
    },
}
COLLISION_MODULE = "benchhand_contracts.models.tool.collision_schema"


@pytest.fixture(scope="module")
def generated_collisions(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The folder the generator wrote ``<key>_schema.py`` into for each of ``COLLISION_SCHEMAS``."""
    root = tmp_path_factory.mktemp("collisions")
    (root / "in").mkdir()
    for key, schema in COLLISION_SCHEMAS.items():
        (root / "in" / f"{key}.schema.json").write_text(json.dumps(schema), encoding="utf-8")
    command = [sys.executable, "-m", "datamodel_code_generator", "--input", str(root / "in")]
    command += ["--output", str(root / "out"), *DATAMODEL_CODEGEN_OPTIONS]
    subprocess.run(command, cwd=root, capture_output=True, text=True, check=True)  # noqa: S603
    return root / "out"


def _install_generated_collision(
    monkeypatch: pytest.MonkeyPatch, generated: Path, key: str, published: dict[str, Any] | None = None
) -> types.ModuleType:
    """Install the generated module of ``COLLISION_SCHEMAS[key]`` as ``tool.collision_schema``, and ``published``
    (by default the schema it was generated from) as the contract it publishes."""
    spec = importlib.util.spec_from_file_location(COLLISION_MODULE, generated / f"{key}_schema.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, COLLISION_MODULE, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(validation, "schema_at", lambda _document: published or COLLISION_SCHEMAS[key])
    return module


def test_defs_that_collide_after_normalisation_raise_on_a_generated_module(
    monkeypatch: pytest.MonkeyPatch, generated_collisions: Path
) -> None:
    module = _install_generated_collision(monkeypatch, generated_collisions, "defs_collide")
    assert {"FooBar", "FooBar1", "FOOBAR"} <= set(vars(module))

    with pytest.raises(InputModelMissing, match="collide"):
        input_model(f"{CONTRACTS}tool/collision.schema.json")


def test_a_fragment_lookup_that_collides_after_normalisation_refuses_at_chain_construction(
    monkeypatch: pytest.MonkeyPatch, generated_collisions: Path
) -> None:
    module = _install_generated_collision(monkeypatch, generated_collisions, "fragment_collide")
    assert {"BarBaz", "BarBaz1"} <= set(vars(module))
    schemas = no_argument_schemas("example.kernel")
    schemas.input.id = f"{CONTRACTS}tool/collision.schema.json#/$defs/BarBaz"

    with pytest.raises(InputModelMissing, match="collide"):
        Chain(
            {"example.kernel": BoundTool(tool_descriptor("example.kernel"), lambda _call: ok())},
            schemas={"example.kernel": schemas},
        )


def test_a_root_whose_published_title_reads_as_a_defs_name_is_not_refused(
    monkeypatch: pytest.MonkeyPatch, generated_collisions: Path
) -> None:
    # The title is prose and names no class, since the generator names the root GuideRequest after its TypeSpec
    # declaration, not after the title.
    published = COLLISION_SCHEMAS["guide_request"] | {"title": "Guide payload"}
    _install_generated_collision(monkeypatch, generated_collisions, "guide_request", published)
    document = f"{CONTRACTS}tool/collision.schema.json"
    schemas = no_argument_schemas("example.kernel")
    schemas.input.id = document

    Chain(
        {"example.kernel": BoundTool(tool_descriptor("example.kernel"), lambda _call: ok())},
        schemas={"example.kernel": schemas},
    )
    assert input_model(document).__name__ == "GuideRequest"
    assert input_model(f"{document}#/$defs/GuidePayload").__name__ == "GuidePayload"


def test_every_registry_input_resolves_to_the_class_of_its_own_schema() -> None:
    # The root's model is the one whose JSON Schema carries the contract's published title (bhn-difs).
    inputs = _registered_inputs()
    assert inputs
    for schema_id in inputs.values():
        document, _, fragment = schema_id.partition("#")
        model = input_model(schema_id)
        if fragment:
            assert model.__name__ == fragment.rsplit("/", 1)[-1]
        else:
            assert model.model_json_schema()["title"] == validation.schema_at(document)["title"]


@pytest.mark.skipif(not TYPESPEC_READY, reason="needs node and `pnpm install` in contracts/")
def test_every_registry_input_root_resolves_to_the_class_of_its_typespec_name() -> None:
    # A root's model takes the name of its TypeSpec declaration (bhn-difs), which only the compiler reads.
    root_names = read_source(REPO_ROOT / CONTRACTS_DIR).root_names
    for schema_id in _registered_inputs().values():
        document, _, fragment = schema_id.partition("#")
        if not fragment:
            assert input_model(schema_id).__name__ == root_names[document.removeprefix(CONTRACTS)]


def test_a_contract_with_a_one_of_definition_resolves_to_its_root_not_the_parametrised_root_model() -> None:
    # flow/guide's GuidePayload is a RootModel of a union; pydantic adds RootModel[...] to the module too.
    guide = "https://benchhand.github.io/benchhand/contracts/flow/guide.schema.json"
    assert input_model(guide).__name__ == "GuideRequest"
    assert input_model(f"{guide}#/$defs/GuidePayload").__name__ == "GuidePayload"


class AddsAFinding(PassThroughStep):
    """A provenance stand-in that adds a copy of ``finding`` on the way out."""

    def __init__(self, finding: Finding) -> None:
        self.finding = finding

    def outbound(self, call: CallState) -> None:
        call.add_finding(self.finding)


def malformed(message: str = "broken") -> Finding:
    return ContractFinding.model_construct(
        code="Not A Code", severity=Severity.warning, subject="chain.provenance", message=message
    )


def provenance_chain(tools: Tools, finding: Finding) -> Chain:
    registry = tools.stand_ins
    real = _steps_for(ChainSlots(), {ENVELOPE_TOOL: registry.schemas(ENVELOPE_TOOL)})
    return Chain._with_steps(registry._tools_for_chain(), real._replace(provenance=AddsAFinding(finding)))  # noqa: SLF001


def test_each_of_two_equal_findings_keeps_its_own_owner(tools: Tools) -> None:
    # The body's malformed finding is the tool's; the equal one the step adds is the step's.
    tools.bodies.result[ENVELOPE_TOOL] = ok(PAYLOAD).model_copy(update={"findings": [malformed()]})

    result = provenance_chain(tools, malformed()).call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE), context())

    assert (result.status, result.payload) == (EnvelopeStatus.error, None)
    error, warning = result.findings
    assert (error.code, error.severity, error.subject) == (
        findings.VALIDATION_RESULT_INVALID,
        Severity.error,
        ENVELOPE_TOOL,
    )
    assert f"at {output_pointer(tools, 'findings', 0, 'code')} (rule " in error.message
    assert (warning.code, warning.severity, warning.subject) == (
        findings.VALIDATION_RESULT_INVALID,
        Severity.warning,
        "chain.provenance",
    )
    assert f"at {output_pointer(tools, 'findings', 1, 'code')} (rule " in warning.message
    assert bundled_violations(tools, result) == []


@pytest.mark.filterwarnings("ignore:Pydantic serializer warnings:UserWarning")
def test_a_finding_with_a_malformed_severity_added_before_the_cut_reaches_outbound_validation(
    tools: Tools,
) -> None:
    # bhn-lplr r1: the builder's ordering once raised on an unhashable severity outside step containment.
    bad = ContractFinding.model_construct(
        code="chain.provenance.bad", severity=[], subject="chain.provenance", message="broken"
    )
    tools.bodies.result[ENVELOPE_TOOL] = ok(PAYLOAD)

    result = provenance_chain(tools, bad).call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE), context())

    assert result.status is EnvelopeStatus.ok
    assert [finding.code for finding in result.findings] == [findings.VALIDATION_RESULT_INVALID]
    assert result.findings[0].subject == "chain.provenance"


@pytest.mark.parametrize(
    ("update", "field_name", "repaired"),
    [
        ({"warm_reason": ""}, "warm_reason", None),
        ({"warm": False, "warm_reason": ""}, "warm_reason", WARMTH_UNKNOWN),
        (
            {
                "next_actions": [
                    EnvelopeNextAction.model_construct(tool="Not A Tool", reason="go", needs_user=False)
                ]
            },
            "next_actions",
            [],
        ),
    ],
)
def test_an_invalid_field_besides_the_payload_never_leaves_the_chain(
    tools: Tools, update: dict[str, Any], field_name: str, repaired: Any
) -> None:
    tools.bodies.result[ENVELOPE_TOOL] = ok(PAYLOAD).model_copy(update=update)

    result = tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE))

    wire = result.to_wire()
    assert (result.status, result.payload) == (EnvelopeStatus.error, None)
    assert wire.get(field_name) == repaired
    assert [(f.code, f.severity) for f in result.findings] == [
        (findings.VALIDATION_RESULT_INVALID, Severity.error)
    ]
    assert "The tool ran" in result.findings[0].message
    assert bundled_violations(tools, result) == []


def test_a_violation_no_field_names_falls_back_to_a_plain_error() -> None:
    schemas = no_argument_schemas("example.tool")
    schemas.output_schema["not"] = {"required": ["reason"]}  # a rule of the whole result, at its root
    step = ContractValidation({"example.tool": schemas})
    call = CallState(descriptor=tool_descriptor("example.tool"), context=context())
    call.envelope = Envelope.model_validate(
        {
            "status": "refused",
            "reason": "out of stage",
            "warm": True,
            "warm_reason": NO_PROVIDER_RAN,
            "findings": [],
            "next_actions": [{"tool": "flow.guide", "reason": "See the stage.", "needs_user": False}],
        }
    )

    step.outbound(call)

    result = call.envelope
    assert result is not None
    assert result.to_wire() == {
        "status": "error",
        "warm": False,
        "warm_reason": WARMTH_UNKNOWN,
        "findings": [result.findings[0].model_dump(mode="json", exclude_unset=True)],
        "next_actions": [],
    }
    assert result.findings[0].code == findings.VALIDATION_RESULT_INVALID
    assert call.finding_owners == ["validation"]
    output = schemas.output_schema
    assert violations(output["$id"], result.to_wire(), registry=_registry_of(output)) == []


def test_a_rule_no_schema_keyword_judges_is_named_by_the_bundled_schema(tools: Tools) -> None:
    tools.bodies.result[ENVELOPE_TOOL] = ok().model_copy(update={"payload": {"x": "\ud800"}})
    output_id = tools.stand_ins.schemas(ENVELOPE_TOOL).output_schema["$id"]

    from_tool = tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE))
    from_step = provenance_chain(tools, malformed("\ud800")).call(
        ENVELOPE_TOOL, encoded(VALID_ENVELOPE), context()
    )

    messages = [from_tool.findings[0].message, from_step.findings[-1].message]
    assert all(f"(rule {output_id}, i-json)" in message for message in messages)
    assert all("(rule )" not in message for message in messages)


BARE_ERROR_FIELDS = {"status", "warm", "warm_reason", "findings", "next_actions"}


@pytest.mark.parametrize("update", [{"payload": object()}, {"findings": None}], ids=["payload", "findings"])
def test_a_result_the_step_cant_write_or_check_is_rebuilt_from_nothing_the_body_gave(
    tools: Tools, update: dict[str, Any]
) -> None:
    tools.bodies.result[ENVELOPE_TOOL] = ok(PAYLOAD).model_copy(update=update)

    result = tools.call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE))

    wire = result.to_wire()
    assert result.status is EnvelopeStatus.error
    assert set(wire) == BARE_ERROR_FIELDS
    assert (wire["warm"], wire["warm_reason"], wire["next_actions"]) == (False, WARMTH_UNKNOWN, [])
    [error] = result.findings
    assert (error.code, error.severity, error.subject) == (
        findings.VALIDATION_RESULT_INVALID,
        Severity.error,
        ENVELOPE_TOOL,
    )
    assert bundled_violations(tools, result) == []


def test_a_result_with_no_findings_list_keeps_the_findings_steps_added(tools: Tools) -> None:
    note = findings.chain_finding("chain.provenance.note", Severity.warning, "chain.provenance", "A note.")
    tools.bodies.result[ENVELOPE_TOOL] = ok(PAYLOAD).model_copy(update={"findings": None})

    result = provenance_chain(tools, note).call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE), context())

    assert result.status is EnvelopeStatus.error
    assert [f.code for f in result.findings] == [findings.VALIDATION_RESULT_INVALID, "chain.provenance.note"]
    assert bundled_violations(tools, result) == []


def test_the_result_of_last_resort_is_pinned_and_matches_the_contracts(tools: Tools) -> None:
    assert UNREADABLE_RESULT == {
        "status": "error",
        "warm": False,
        "warm_reason": WARMTH_UNKNOWN,
        "findings": [
            {
                "code": "chain.validation.result_invalid",
                "severity": "error",
                "message": "The tool's result breaks its output contract and can't be repaired. The tool ran; its "
                "result is an error and every part of it is withheld.",
                "subject": "chain.validation",
            }
        ],
        "next_actions": [],
    }
    assert unreadable_result().to_wire() == UNREADABLE_RESULT
    assert violations(ENVELOPE_ID, UNREADABLE_RESULT) == []
    assert bundled_violations(tools, unreadable_result()) == []


def test_the_result_of_last_resort_leaves_when_no_repair_matches() -> None:
    schemas = no_argument_schemas("example.tool")
    schemas.output_schema["not"] = {"required": ["status"]}  # no result can match
    step = ContractValidation({"example.tool": schemas})
    call = CallState(descriptor=tool_descriptor("example.tool"), context=context())
    call.envelope = ok()

    step.outbound(call)

    assert call.envelope == unreadable_result()
    assert call.finding_owners == ["validation"]


def lone_surrogate(step: str) -> Finding:
    return ContractFinding.model_construct(
        code=f"chain.{step}.note", severity=Severity.warning, subject=f"chain.{step}", message="\ud800"
    )


def test_each_step_finding_the_validator_reports_one_at_a_time_is_dropped_and_the_result_stays(
    tools: Tools,
) -> None:
    registry = tools.stand_ins
    real = _steps_for(ChainSlots(), {ENVELOPE_TOOL: registry.schemas(ENVELOPE_TOOL)})
    steps = real._replace(
        cache=AddsAFinding(lone_surrogate("cache")), provenance=AddsAFinding(lone_surrogate("provenance"))
    )
    tools.bodies.result[ENVELOPE_TOOL] = ok(PAYLOAD)

    result = Chain._with_steps(registry._tools_for_chain(), steps).call(  # noqa: SLF001
        ENVELOPE_TOOL, encoded(VALID_ENVELOPE), context()
    )

    assert (result.status, result.payload) == (EnvelopeStatus.ok, PAYLOAD)
    assert [(f.code, f.severity, f.subject) for f in result.findings] == [
        (findings.VALIDATION_RESULT_INVALID, Severity.warning, "chain.cache"),
        (findings.VALIDATION_RESULT_INVALID, Severity.warning, "chain.provenance"),
    ]
    assert f"at {output_pointer(tools, 'findings', 1, 'message')} " in result.findings[1].message
    assert bundled_violations(tools, result) == []


JOB_ENTRY_ID = f"{CONTRACTS}jobs/job.schema.json#/$defs/JobJournalEntry"


class TimedPayload(BaseModel):
    """A model over the envelope stand-in whose payload holds timestamps, as ``AwareDatetime`` does in the
    generated models. The packaged object contracts allow at most 3 fractional digits; ``jobs/job``'s
    ``Timestamp``, which allows any number, is reached only through the non-object ``OptionalTimestamp``."""

    model_config = ConfigDict(extra="allow")
    payload: dict[str, AwareDatetime]


def timed_step(folder: Path) -> tuple[ContractValidation, CallState]:
    step, call = direct_step(folder)
    step._contracts[ENVELOPE_TOOL] = replace(step._contracts[ENVELOPE_TOOL], model=TimedPayload)
    return step, call


def test_a_timestamp_finer_than_the_model_holds_is_not_json(stand_in_folder: Path) -> None:
    step, call = timed_step(stand_in_folder)
    sent: JsonObject = VALID_ENVELOPE | {"payload": {"at": "2026-03-02T09:14:07.4120001Z"}}
    model = TimedPayload.model_validate_json(canonical_json(sent), strict=True)

    refusal = step.check(sent, call)

    assert model.payload["at"].microsecond == 412000  # the seventh digit is lost
    assert violations(ENVELOPE_ID, sent) == []
    assert refusal is not None
    assert argued(refusal.findings) == [
        (findings.VALIDATION_ARGUMENT_NOT_JSON, json_pointer(["payload", "at"]), ENVELOPE_ID)
    ]
    assert (call.arguments, call.input) == (None, None)


@pytest.mark.parametrize(
    "at",
    [
        "2026-03-02T09:14:07Z",
        "2026-03-02T09:14:07.412345Z",
        "2026-03-02T09:14:07.4100+00:00",
        "2026-03-02T09:14:07.412-05:30",
    ],
)
def test_a_timestamp_the_model_holds_exactly_passes(stand_in_folder: Path, at: str) -> None:
    step, call = timed_step(stand_in_folder)

    assert step.check(VALID_ENVELOPE | {"payload": {"at": at}}, call) is None
    assert isinstance(call.input, TimedPayload)


def test_a_timestamp_of_a_generated_model_passes() -> None:
    schemas = no_argument_schemas("example.journal")
    schemas.input.id = JOB_ENTRY_ID
    step = ContractValidation({"example.journal": schemas})
    call = CallState(descriptor=tool_descriptor("example.journal"), context=context())
    [instance, *_] = _examples()[JOB_ENTRY_ID]["valid"]

    assert step.check(instance | {"createdAt": "2026-03-02T09:14:07.412Z"}, call) is None
    assert call.input is not None


def test_models_of_skips_the_synthetic_root_model_binding_but_keeps_a_named_generic_specialisation() -> None:
    name = "benchhand_contracts.models.tool.generic_schema"
    module = types.ModuleType(name)

    class Box(BaseModel, Generic[T]):
        item: T

    named = Box[int]
    named.__module__ = name
    binding = RootModel[int]
    binding.__module__ = name
    vars(module).update(Named=named, Binding=binding, Box=Box)

    kept = validation._models_of(module)  # noqa: SLF001

    assert named in kept
    assert binding not in kept
