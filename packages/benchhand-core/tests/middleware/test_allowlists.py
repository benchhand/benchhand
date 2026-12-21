# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The output allowlists and the seeded-secret test (spec 011, FR-044, FR-054, FR-066, SC-009; data-model.md,
"Field allowlists"; analyze S3; CWE-532).

One recognisable secret is seeded, each time as a value valid where it is sent: an argument value its input
contract accepts, an unknown tool name that matches the tool-name pattern, a stand-in stage check's refusal
message and reason, and the content of input files read through ``open_input``. It is also seeded around the
metadata the allowlists copy as it is: a folder name above the project and above the user-config root, and a
provider manifest field that isn't on the allowlist. The secret must appear in no audit line, no stamp and no
telemetry record, while each call reaches the output step it targets and the copied metadata stays unchanged.

The audit and stamp allowlists are read from the generated contract models; the telemetry allowlist is the
telemetry record's own fields, since no contract defines it yet."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import typing
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import AuditEntry, ProvenanceStamp, ProviderManifest, schema_at
from benchhand_contracts.models.common import finding_schema
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.tool.descriptor_schema import StageGateClass
from benchhand_contracts.models.tool.provenance_schema import (
    ProvenanceInput,
    ProvenanceProvider,
    ProvenanceStateRow,
)
from benchhand_contracts.provider_manifest import PROVIDER_MANIFEST_SCHEMA_ID
from benchhand_core.middleware import (
    TELEMETRY_FIELDS,
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    Envelope,
    JsonObject,
    ProvenanceStep,
    RegisteredProvider,
    StageRefused,
    Surface,
    TelemetryRecord,
    ToolRegistry,
)
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.chain import _steps_for
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.registry import REGISTRY_FILE
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from benchhand_core.record.finding import Finding, Severity
from contracts_gen.tools import FLAGS_FILE
from pydantic import BaseModel, RootModel

from .conftest import encoded, write_registry
from .test_policy_step import STAND_IN_CODE
from .test_policy_step import descriptor as gated_descriptor

SECRET = "qx7seedmark"
"""The seeded secret: lowercase letters and digits, so it is valid as a folder name, a string argument, a tool-name
segment, file content and a manifest summary."""
COMPILE = "rules.compile"
"""A packaged tool whose input contract accepts a free string, ``root``; it is admin, so it runs on ``cli``."""
GATED = gated_descriptor(StageGateClass.seal).name
UNKNOWN = f"seeded.{SECRET}"
PROJECT_INPUT = "rules/list.celpolicy"
CONFIG_INPUT = "profiles/default.toml"
CONTENT = f"token = {SECRET}\n".encode()
CREDENTIAL_WORDS = frozenset(
    {"cookie", "session", "token", "secret", "password", "passwd", "credential", "credentials", "auth",
     "authorization", "apikey", "bearer"}
)  # fmt: skip
"""Whole name tokens that name a credential. No contract carries a credential classification (no ``@secret``,
``writeOnly`` or ``x-`` marker), so the guard matches the tokens of each property name."""
CREDENTIAL_PAIRS = frozenset({("api", "key"), ("private", "key")})
"""Two adjacent tokens that name a credential together: ``api_key``, ``apiKey``, ``private_key``."""

# The allowlists as the spec writes them, independent of the code under test and of the generated models.
AUDIT_ALLOWLIST = frozenset(
    {"time", "call_id", "tool", "unknown_tool", "access", "stage_gate_class", "arguments_sha256", "status",
     "reason_code", "finding_codes", "duration_ms", "job_id", "provenance"}
)  # fmt: skip
"""FR-043 and data-model.md, "Audit entry"."""
STAMP_ALLOWLIST = frozenset(
    {
        "tool",
        "unknown_tool",
        "benchhand_version",
        "contracts",
        "arguments_sha256",
        "inputs",
        "state_rows",
        "providers",
        "cached",
    }
)
"""FR-049 and data-model.md, "Provenance stamp"."""
STAMP_INPUT_ALLOWLIST = frozenset({"root", "path", "sha256"})
STAMP_STATE_ROW_ALLOWLIST = frozenset({"table", "key", "sha256"})
STAMP_PROVIDER_ALLOWLIST = frozenset({"name", "version", "code_sha256", "runtime"})
TELEMETRY_ALLOWLIST = frozenset(
    {"tool", "access", "stage_gate_class", "status", "finding_codes", "duration_ms", "cached"}
)
"""FR-066's seven telemetry fields: the tool name, access, class, status, finding codes, duration and cached."""


def contract_fields(model: type[BaseModel]) -> frozenset[str]:
    """The wire names of every field a generated model can hold, across each variant of a root union."""
    if issubclass(model, RootModel):
        variants = typing.get_args(model.model_fields["root"].annotation)
        return frozenset().union(*(contract_fields(variant) for variant in variants))
    return frozenset(info.alias or name for name, info in model.model_fields.items())


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Folders:
    project: Path
    config: Path

    def context(self, call_id: str, surface: Surface = Surface.cli) -> CallContext:
        return CallContext(
            project_root=self.project,
            user_config_root=self.config,
            session_id="session",
            call_id=call_id,
            benchhand_version="0.0.0",
            surface=surface,
        )

    def audit_line(self, call_id: str) -> str:
        """The one audit line of ``call_id``, as written."""
        lines = [
            line
            for path in sorted((self.project / AUDIT_PATH).glob("*.jsonl"))
            for line in path.read_text().splitlines()
            if json.loads(line)["call_id"] == call_id
        ]
        assert len(lines) == 1
        return lines[0]


@pytest.fixture
def folders(tmp_path: Path) -> Folders:
    """A project and a user-config root, each under a folder whose name is the secret, with one input in each."""
    project, config = tmp_path / SECRET / "project", tmp_path / f"home-{SECRET}" / "config"
    for path in (project / PROJECT_INPUT, config / CONFIG_INPUT):
        path.parent.mkdir(parents=True)
        path.write_bytes(CONTENT)
    return Folders(project, config)


def manifest() -> ProviderManifest:
    """A registered manifest that carries the secret in ``summary``, a field the stamp's allowlist leaves out."""
    example = schema_at(PROVIDER_MANIFEST_SCHEMA_ID)["examples"][0]
    return ProviderManifest.model_validate({**example, "summary": f"Built by {SECRET}."})


@dataclass
class ManifestHost:
    """A provider-host stand-in that keeps each provider as registered from its manifest."""

    manifests: dict[str, ProviderManifest]

    def provider_use(self, call_id: str, name: str) -> RegisteredProvider | None:
        kept = self.manifests.get(name)
        return None if kept is None else RegisteredProvider.from_manifest(kept)


@dataclass
class Recorder:
    """A telemetry stand-in that keeps every record it gets."""

    records: list[TelemetryRecord] = field(default_factory=list)

    def record(self, record: TelemetryRecord) -> None:
        self.records.append(record)


@dataclass
class SeededRefusal:
    """A stand-in stage check that refuses with the secret in its reason and its next action's reason."""

    def check(self, context: CallContext, stage_gate_class: StageGateClass) -> StageRefused:
        action = EnvelopeNextAction(tool="flow.guide", reason=f"Ask {SECRET}.", needs_user=False)
        return StageRefused(code=STAND_IN_CODE, reason=f"Refused by {SECRET}.", next_actions=(action,))


def reads_inputs(folders: Folders, status: EnvelopeStatus) -> Any:
    """A body that reads both inputs through ``open_input``, reports the manifest's provider and returns
    ``status``; an error quotes what it read in its finding, which no output may copy."""

    def body(call: CallState) -> Envelope:
        read = b""
        for path in (PROJECT_INPUT, folders.config / CONFIG_INPUT):
            with call.report.open_input(path) as handle:
                read += handle.read()
        call.report.provider(manifest().name)
        found: list[finding_schema.Finding] = [
            Finding(
                code="seeded.body_failed", severity=Severity.error, subject=COMPILE, message=read.decode()
            )
        ]
        if status is EnvelopeStatus.error:
            return Envelope(
                status=status, warm=True, warm_reason=NO_PROVIDER_RAN, findings=found, next_actions=[]
            )
        return Envelope(
            status=status,
            warm=True,
            warm_reason=NO_PROVIDER_RAN,
            findings=[],
            next_actions=[],
            payload={"bundles": []},
        )

    return body


def chain_over(registry: ToolRegistry, slots: ChainSlots) -> Chain:
    """The real chain over ``registry``, with a host that registered the manifest's provider."""
    schemas = {name: registry.schemas(name) for name in registry._tools_for_chain()}  # noqa: SLF001
    host = ManifestHost({manifest().name: manifest()})
    steps = _steps_for(slots, schemas)._replace(provenance=ProvenanceStep(schemas, host))
    return Chain._with_steps(registry._tools_for_chain(), steps)  # noqa: SLF001


def packaged(body: Any) -> ToolRegistry:
    """The packaged registry, with ``body`` bound to rules.compile and every other tool's body unused."""
    entries = json.loads(files("benchhand_contracts.tools").joinpath(REGISTRY_FILE).read_text())["tools"]
    names = [entry["descriptor"]["name"] for entry in entries]
    bodies = {name: body if name == COMPILE else reads_nothing for name in names}
    flags = defined_flags(FLAGS_FILE)
    return ToolRegistry.load(bodies, defined_flags=flags, enabled_flags=flags)


def reads_nothing(call: CallState) -> Envelope:
    raise AssertionError("not called")


@dataclass
class Outputs:
    """What one call emitted: its audit line, its stamp and its telemetry record, each as written."""

    audit: JsonObject
    stamp: JsonObject
    telemetry: JsonObject
    record: TelemetryRecord
    texts: tuple[str, ...]


def outputs_of(result: Envelope, folders: Folders, call_id: str, recorder: Recorder) -> Outputs:
    line = folders.audit_line(call_id)
    assert result.provenance is not None
    stamp = ProvenanceStamp.model_validate(result.provenance).to_wire()
    [record] = recorder.records
    texts = (line, json.dumps(stamp), json.dumps(record.to_json()), repr(record))
    return Outputs(json.loads(line), stamp, record.to_json(), record, texts)


def assert_allowlisted(
    outputs: Outputs, audit_absent: set[str], stamp_absent: set[str], telemetry_absent: set[str]
) -> None:
    """No output holds the secret, and each output's keys are its allowlist less the fields the call lacks."""
    for text in outputs.texts:
        assert SECRET not in text
    assert set(outputs.audit) == AUDIT_ALLOWLIST - audit_absent
    # No call here reports a state row, and a stamp with none leaves `state_rows` out.
    assert set(outputs.stamp) == STAMP_ALLOWLIST - stamp_absent - {"state_rows"}
    assert outputs.audit.get("provenance", outputs.stamp) == outputs.stamp
    # The record the callback received holds the seven fields and no other, whatever its JSON form leaves out.
    assert {item.name for item in dataclasses.fields(outputs.record)} == TELEMETRY_ALLOWLIST
    assert set(vars(outputs.record)) == TELEMETRY_ALLOWLIST
    assert set(outputs.telemetry) == TELEMETRY_ALLOWLIST - telemetry_absent
    for entry in outputs.stamp.get("inputs", []):
        assert set(entry) <= STAMP_INPUT_ALLOWLIST
    for entry in outputs.stamp.get("providers", []):
        assert set(entry) <= STAMP_PROVIDER_ALLOWLIST


def assert_metadata_unchanged(stamp: JsonObject) -> None:
    """The stamp carries the relative paths, the root's name and the manifest's name and version as they are."""
    assert stamp["inputs"] == [
        {"path": PROJECT_INPUT, "sha256": sha256(CONTENT)},
        {"root": "user-config", "path": CONFIG_INPUT, "sha256": sha256(CONTENT)},
    ]
    assert stamp["providers"] == [{"name": manifest().name, "version": manifest().version}]


# --- the registry's input contracts (FR-066) ------------------------------------------------------------------


def name_tokens(name: str) -> list[str]:
    """The lowercase words of a property name, split at ``_``, ``-``, ``.`` and camelCase boundaries."""
    return [word.lower() for word in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", name)]


def names_credential(name: str) -> bool:
    """Whether a token of ``name``, or two adjacent tokens, name a credential."""
    tokens = name_tokens(name)
    pairs = set(zip(tokens, tokens[1:], strict=False))
    return bool(CREDENTIAL_WORDS.intersection(tokens)) or bool(CREDENTIAL_PAIRS & pairs)


def credential_fields(schema: Any) -> list[str]:
    """Every property name anywhere in ``schema`` that names a credential."""
    if isinstance(schema, list):
        return [name for item in schema for name in credential_fields(item)]
    if not isinstance(schema, dict):
        return []
    named = [name for name in schema.get("properties", {}) if names_credential(name)]
    return named + [name for value in schema.values() for name in credential_fields(value)]


def test_no_input_contract_in_the_registry_declares_a_credential_field() -> None:
    registry = packaged(reads_nothing)
    names = list(registry._tools_for_chain())  # noqa: SLF001

    assert COMPILE in names
    assert {name: credential_fields(registry.schemas(name).input_schema) for name in names} == dict.fromkeys(
        names, []
    )
    # The check finds a credential field where one is declared, nested or not.
    assert credential_fields({"properties": {"x": {"properties": {"api_key": {}}}}}) == ["api_key"]


@pytest.mark.parametrize(
    "name",
    ["cookie", "sessionToken", "session_id", "api_key", "apiKey", "APIKey", "private_key", "password", "passwd",
     "authorization", "bearer", "client_secret", "auth", "credentials"],
)  # fmt: skip
def test_the_credential_guard_refuses_a_name_that_names_a_credential(name: str) -> None:
    assert credential_fields({"properties": {name: {}}}) == [name]


@pytest.mark.parametrize("name", ["author", "authored_by", "root", "keyboard", "passage", "tokenizer_kind"])
def test_the_credential_guard_passes_a_name_that_only_contains_a_credential_word(name: str) -> None:
    assert credential_fields({"properties": {name: {}}}) == []


def test_the_spec_allowlists_are_the_contracts_fields() -> None:
    """The literal allowlists match the generated contract models and the record, so neither drifts."""
    assert contract_fields(AuditEntry) == AUDIT_ALLOWLIST
    assert contract_fields(ProvenanceStamp) == STAMP_ALLOWLIST
    assert contract_fields(ProvenanceInput) == STAMP_INPUT_ALLOWLIST
    assert contract_fields(ProvenanceStateRow) == STAMP_STATE_ROW_ALLOWLIST
    assert contract_fields(ProvenanceProvider) == STAMP_PROVIDER_ALLOWLIST
    assert TELEMETRY_FIELDS == TELEMETRY_ALLOWLIST


# --- the seeded calls (SC-009) --------------------------------------------------------------------------------


def test_a_secret_argument_value_and_input_content_reach_no_output_of_an_ok_call(folders: Folders) -> None:
    recorder = Recorder()
    chain = chain_over(packaged(reads_inputs(folders, EnvelopeStatus.ok)), ChainSlots(telemetry=recorder))
    arguments = {"root": f"design/{SECRET}"}

    result = chain.call(COMPILE, encoded(arguments), folders.context("call-ok"))

    assert result.status is EnvelopeStatus.ok
    assert result.findings == []
    out = outputs_of(result, folders, "call-ok", recorder)
    assert_allowlisted(
        out,
        audit_absent={"unknown_tool", "reason_code", "job_id"},
        stamp_absent={"unknown_tool"},
        telemetry_absent=set(),
    )
    assert out.audit["arguments_sha256"] == out.stamp["arguments_sha256"]
    assert_metadata_unchanged(out.stamp)


def test_a_secret_input_content_reaches_no_output_of_an_error_call(folders: Folders) -> None:
    recorder = Recorder()
    chain = chain_over(packaged(reads_inputs(folders, EnvelopeStatus.error)), ChainSlots(telemetry=recorder))

    result = chain.call(COMPILE, encoded({"root": "design"}), folders.context("call-error"))

    assert result.status is EnvelopeStatus.error
    assert [finding.code for finding in result.findings] == ["seeded.body_failed"]
    assert SECRET in result.findings[0].message  # the seed reached the chain
    out = outputs_of(result, folders, "call-error", recorder)
    assert_allowlisted(
        out,
        audit_absent={"unknown_tool", "reason_code", "job_id"},
        stamp_absent={"unknown_tool"},
        telemetry_absent=set(),
    )
    assert out.audit["finding_codes"] == out.telemetry["finding_codes"] == ["seeded.body_failed"]
    assert_metadata_unchanged(out.stamp)


def test_a_secret_unknown_tool_name_reaches_the_outputs_only_as_its_digest(folders: Folders) -> None:
    recorder = Recorder()
    chain = chain_over(packaged(reads_nothing), ChainSlots(telemetry=recorder))

    result = chain.call(UNKNOWN, encoded({}), folders.context("call-unknown"))

    assert result.status is EnvelopeStatus.error
    out = outputs_of(result, folders, "call-unknown", recorder)
    assert_allowlisted(
        out,
        audit_absent={"tool", "access", "stage_gate_class", "arguments_sha256", "reason_code", "job_id"},
        stamp_absent={"tool", "contracts", "arguments_sha256"},
        telemetry_absent={"tool", "access", "stage_gate_class"},
    )
    assert out.audit["unknown_tool"] is True and out.stamp["unknown_tool"] is True


def test_a_secret_refusal_message_and_reason_reach_no_output_of_a_refused_call(
    folders: Folders, tmp_path: Path
) -> None:
    recorder = Recorder()
    folder = write_registry(tmp_path / "tools", gated_descriptor(StageGateClass.seal))
    registry = ToolRegistry.load(
        {GATED: reads_nothing}, defined_flags=set(), enabled_flags=set(), folder=folder
    )
    chain = chain_over(registry, ChainSlots(stage_check=SeededRefusal(), telemetry=recorder))

    result = chain.call(GATED, encoded({}), folders.context("call-refused", Surface.mcp))

    assert result.status is EnvelopeStatus.refused
    assert SECRET in (result.reason or "")  # the seed reached the chain
    out = outputs_of(result, folders, "call-refused", recorder)
    assert_allowlisted(
        out,
        audit_absent={"unknown_tool", "job_id"},
        stamp_absent={"unknown_tool"},
        telemetry_absent=set(),
    )
    assert out.audit["reason_code"] == STAND_IN_CODE
    assert out.telemetry["finding_codes"] == [STAND_IN_CODE]
