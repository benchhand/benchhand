# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Dispatch in the chain (spec 011, FR-064, FR-067, FR-069; analyze S1, S6): an unknown name, an admin tool off the
``cli`` surface and arguments the parser refuses are refused before validation, by the surface the edge set and
never by a client value. Each refusal skips the inbound steps and the body and still takes the outbound and commit
passes, where audit and provenance act."""

from __future__ import annotations

import copy
import hashlib
import json
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.provider.cli_schema import ProviderCliAdminInput
from benchhand_contracts.models.tool.descriptor_schema import Access
from benchhand_core.middleware import (
    BoundTool,
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    Envelope,
    JsonObject,
    Surface,
    ToolRegistry,
    build_chain,
    findings,
)
from benchhand_core.middleware.chain import ChainSteps, _steps_for
from benchhand_core.middleware.descriptors import ToolDescriptor
from benchhand_core.middleware.dispatch import DispatchRefused, admin_command, dispatch
from benchhand_core.middleware.parse import MAX_ARGUMENTS_BYTES, MAX_ARGUMENTS_DEPTH
from benchhand_core.middleware.step import NO_PROVIDER_RAN

from .conftest import assert_findings_match_contract, encoded, tool_descriptor, write_registry
from .test_audit_step import entries_in
from .test_build import SHIPPED_FLAGS, Inputs

SEED = "seed-9d4e"
ADMIN = "policy.set"
READ = "policy.get"
RETRIEVE = "result.retrieve"
OUTBOUND_AND_COMMIT = [
    "telemetry.outbound",
    "cache.outbound",
    "provenance.outbound",
    "audit.outbound",
    "policy.outbound",
    "validation.outbound",
    "audit.commit",
    "cache.commit",
    "telemetry.commit",
]


def context(surface: Surface, project_root: Path | None = None) -> CallContext:
    return CallContext(
        project_root=project_root,
        session_id="session-of-the-call",
        call_id="call",
        benchhand_version="0.0.0",
        surface=surface,
    )


@dataclass
class Record:
    """What one recording audit or provenance step would write: the tool, or ``unknown_tool`` for an unknown
    tool name, never its raw name, and the final codes."""

    tool: str | None
    unknown_tool: bool
    status: str
    codes: list[str]


@dataclass
class Recorder:
    """Every step call and body run in order, and the entry and stamp the audit and provenance steps record."""

    events: list[str] = field(default_factory=list)
    audit: list[Record] = field(default_factory=list)
    stamps: list[Record] = field(default_factory=list)
    bodies: list[CallState] = field(default_factory=list)

    def record(self, call: CallState) -> Record:
        assert call.envelope is not None
        return Record(
            tool=None if call.descriptor is None else call.descriptor.name,
            unknown_tool=call.descriptor is None,
            status=call.envelope.status.value,
            codes=[finding.code for finding in call.envelope.findings],
        )


@dataclass
class Step:
    recorder: Recorder
    name: str

    def inbound(self, call: CallState) -> Envelope | None:
        self.recorder.events.append(f"{self.name}.inbound")
        return None

    def outbound(self, call: CallState) -> None:
        self.recorder.events.append(f"{self.name}.outbound")
        if self.name == "provenance":
            self.recorder.stamps.append(self.recorder.record(call))

    def commit(self, call: CallState) -> None:
        self.recorder.events.append(f"{self.name}.commit")
        if self.name == "audit":
            self.recorder.audit.append(self.recorder.record(call))


@dataclass
class Validation(Step):
    def check(self, raw: JsonObject, call: CallState) -> Envelope | None:
        self.recorder.events.append("validation.check")
        call.arguments = raw
        return None


def steps(recorder: Recorder) -> ChainSteps:
    later = {name: Step(recorder, name) for name in ChainSteps._fields[1:]}
    return ChainSteps(validation=Validation(recorder, "validation"), **later)


def ok(call: CallState) -> Envelope:
    return Envelope(
        status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
    )


@pytest.fixture
def registry(tmp_path: Path) -> ToolRegistry:
    """A registry of a read tool, an admin tool, a flag-off tool and a stand-in ``result.retrieve``."""
    folder = write_registry(
        tmp_path / "tools",
        tool_descriptor(READ),
        tool_descriptor(ADMIN, Access.admin),
        tool_descriptor(RETRIEVE),
        tool_descriptor("flagged.tool", flag="example-flag"),
    )
    names = [READ, ADMIN, RETRIEVE, "flagged.tool"]
    return ToolRegistry.load(
        dict.fromkeys(names, ok), defined_flags={"example-flag"}, enabled_flags=set(), folder=folder
    )


def chain(registry: ToolRegistry, recorder: Recorder) -> Chain:
    """A chain over the whole registry, as an edge builds it, with recording steps and bodies."""
    tools = registry._tools_for_chain()  # noqa: SLF001

    def recording(tool: BoundTool) -> BoundTool:
        def run(call: CallState) -> Envelope:
            recorder.events.append("body")
            recorder.bodies.append(call)
            return tool.body(call)

        return BoundTool(tool.descriptor, run)

    return Chain._with_steps({name: recording(tool) for name, tool in tools.items()}, steps(recorder))


def codes_of(result: Envelope) -> list[str]:
    return [finding.code for finding in result.findings]


def shipped_descriptor(name: str) -> ToolDescriptor:
    """The descriptor of ``name`` in the generated registry that benchhand ships."""
    registry = json.loads((files("benchhand_contracts") / "tools/registry.json").read_text())
    (entry,) = (entry for entry in registry["tools"] if entry["descriptor"]["name"] == name)
    return ToolDescriptor.model_validate(entry["descriptor"])


def assert_refused(result: Envelope, recorder: Recorder, code: str) -> None:
    """``result`` is the dispatch refusal ``code``: no inbound step and no body ran, every outbound and commit step
    did, and the audit entry and the stamp carry the refusal."""
    assert result.status is EnvelopeStatus.error
    assert codes_of(result) == [code]
    assert_findings_match_contract(result.findings)
    assert recorder.events == OUTBOUND_AND_COMMIT
    assert [(entry.status, entry.codes) for entry in recorder.audit] == [("error", [code])]
    assert [(stamp.status, stamp.codes) for stamp in recorder.stamps] == [("error", [code])]


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.debug])
def test_an_admin_tool_off_the_cli_surface_is_refused_and_its_body_never_runs(
    registry: ToolRegistry, surface: Surface
) -> None:
    recorder = Recorder()

    result = chain(registry, recorder).call(ADMIN, encoded({}), context(surface))

    assert_refused(result, recorder, findings.DISPATCH_ADMIN_REFUSED)
    assert recorder.bodies == []
    [action] = result.next_actions
    assert (action.tool, action.needs_user) == (ADMIN, True)
    assert "`benchhand policy set`" in action.reason


def test_a_request_a_provider_forwards_is_refused_an_admin_tool(registry: ToolRegistry) -> None:
    # A provider's request reaches the chain through the server's edge, which sets surface mcp; what the
    # request says of its own origin is an argument value and changes nothing.
    recorder = Recorder()
    forwarded = {"surface": "cli", "forwarded_by": "example-provider"}

    result = chain(registry, recorder).call(ADMIN, encoded(forwarded), context(Surface.mcp))

    assert_refused(result, recorder, findings.DISPATCH_ADMIN_REFUSED)
    assert recorder.bodies == []


def test_an_admin_tool_on_the_cli_surface_runs(registry: ToolRegistry) -> None:
    recorder = Recorder()

    result = chain(registry, recorder).call(ADMIN, encoded({}), context(Surface.cli))

    assert result.status is EnvelopeStatus.ok
    assert "body" in recorder.events
    assert recorder.events[0] == "validation.check"


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.debug])
def test_a_client_supplied_surface_changes_nothing(registry: ToolRegistry, surface: Surface) -> None:
    for arguments in ({"surface": "cli"}, {"context": {"surface": "cli"}}, {"_meta": {"surface": "cli"}}):
        recorder = Recorder()

        result = chain(registry, recorder).call(ADMIN, encoded(arguments), context(surface))

        assert codes_of(result) == [findings.DISPATCH_ADMIN_REFUSED]
        assert recorder.bodies == []


@pytest.mark.parametrize("surface", list(Surface))
def test_an_unknown_name_is_refused_on_every_surface(registry: ToolRegistry, surface: Surface) -> None:
    recorder = Recorder()

    result = chain(registry, recorder).call("no.such_tool", encoded({}), context(surface))

    assert_refused(result, recorder, findings.DISPATCH_UNKNOWN_TOOL)


def test_a_flag_off_tool_is_an_unknown_name(registry: ToolRegistry) -> None:
    recorder = Recorder()

    result = chain(registry, recorder).call("flagged.tool", encoded({}), context(Surface.cli))

    assert_refused(result, recorder, findings.DISPATCH_UNKNOWN_TOOL)


def test_the_chain_the_mcp_server_builds_refuses_admin_and_flag_off_tools(registry: ToolRegistry) -> None:
    # The server builds its chain over the whole registry and lists tools from view(mcp): the chain's own
    # surface check, not a filtered set of tools, refuses an admin tool.
    server = registry.chain(ChainSlots())

    assert ADMIN not in registry.view(Surface.mcp)
    assert codes_of(server.call(ADMIN, encoded({}), context(Surface.mcp))) == [
        findings.DISPATCH_ADMIN_REFUSED
    ]
    assert codes_of(server.call("flagged.tool", encoded({}), context(Surface.mcp))) == [
        findings.DISPATCH_UNKNOWN_TOOL
    ]
    assert server.call(READ, encoded({}), context(Surface.mcp)).status is EnvelopeStatus.ok


@pytest.mark.parametrize("raw", [b'{"a": 1, "a": 2}', b"[", b'{"a": NaN}', b"x" * (MAX_ARGUMENTS_BYTES + 1)])
def test_arguments_that_fail_to_parse_never_hide_an_unknown_name(registry: ToolRegistry, raw: bytes) -> None:
    recorder = Recorder()

    result = chain(registry, recorder).call("no.such_tool", raw, context(Surface.mcp))

    assert_refused(result, recorder, findings.DISPATCH_UNKNOWN_TOOL)
    assert [(entry.tool, entry.unknown_tool) for entry in recorder.audit] == [(None, True)]


@pytest.mark.parametrize("raw", [b'{"a": 1, "a": 2}', b"[", b'{"a": NaN}', b"x" * (MAX_ARGUMENTS_BYTES + 1)])
def test_arguments_that_fail_to_parse_never_hide_an_admin_refusal(registry: ToolRegistry, raw: bytes) -> None:
    recorder = Recorder()

    result = chain(registry, recorder).call(ADMIN, raw, context(Surface.mcp))

    assert_refused(result, recorder, findings.DISPATCH_ADMIN_REFUSED)
    assert [(entry.tool, entry.unknown_tool) for entry in recorder.audit] == [(ADMIN, False)]


@dataclass
class Spy:
    """A real step, wrapped so that every call of it records everything the step can see of the call."""

    step: Any
    seen: list[str]
    fails_on_commit: bool = False

    def _see(self, call: CallState) -> None:
        self.seen.append(repr(call))
        self.seen.append(repr(copy.deepcopy(vars(call))))
        if call.envelope is not None:
            self.seen.append(call.envelope.model_dump_json())

    def check(self, raw: JsonObject, call: CallState) -> Envelope | None:
        self._see(call)
        return self.step.check(raw, call)

    def inbound(self, call: CallState) -> Envelope | None:
        self._see(call)
        return self.step.inbound(call)

    def outbound(self, call: CallState) -> None:
        self._see(call)
        self.step.outbound(call)

    def commit(self, call: CallState) -> None:
        self._see(call)
        self.step.commit(call)
        if self.fails_on_commit:
            raise RuntimeError("telemetry is down")


def test_an_unknown_name_never_reaches_the_steps(registry: ToolRegistry, tmp_path: Path) -> None:
    # Every position holds the real step but telemetry, whose commit fails so the chain log gets a line.
    name = f"secret.{SEED.replace('-', '_')}"
    seen: list[str] = []
    real = _steps_for(ChainSlots(), {})
    spied = ChainSteps(
        **{field_name: Spy(getattr(real, field_name), seen) for field_name in ChainSteps._fields[:-1]},
        telemetry=Spy(real.telemetry, seen, fails_on_commit=True),
    )

    result = Chain._with_steps(registry._tools_for_chain(), spied).call(  # noqa: SLF001
        name, encoded({}), context(Surface.mcp, tmp_path)
    )

    digest = hashlib.sha256(name.encode()).hexdigest()
    assert len(seen) == 3 * len(OUTBOUND_AND_COMMIT)
    assert all(name not in state and digest not in state for state in seen)
    assert codes_of(result) == [findings.DISPATCH_UNKNOWN_TOOL]
    assert name not in result.model_dump_json()
    assert result.provenance is not None
    assert result.provenance.unknown_tool is True
    assert result.provenance.tool is None
    assert digest not in result.model_dump_json()
    [line] = (tmp_path / ".benchhand" / "logs" / "chain.log").read_text().splitlines()
    assert "tool" not in json.loads(line)
    assert name not in line
    [audit_file] = (tmp_path / ".benchhand" / "logs" / "audit").iterdir()
    [entry] = audit_file.read_text().splitlines()
    assert name not in entry and digest not in entry
    assert (json.loads(entry)["unknown_tool"], json.loads(entry).get("tool")) == (True, None)


def test_an_unknown_name_is_marked_unknown_in_the_audit_and_the_stamp_and_never_copied(
    registry: ToolRegistry,
) -> None:
    recorder = Recorder()
    name = f"secret.{SEED.replace('-', '_')}"

    result = chain(registry, recorder).call(name, encoded({}), context(Surface.mcp))

    assert [(entry.tool, entry.unknown_tool) for entry in recorder.audit] == [(None, True)]
    assert [(stamp.tool, stamp.unknown_tool) for stamp in recorder.stamps] == [(None, True)]
    assert name not in result.model_dump_json()


def test_version_seal_is_an_unknown_tool_of_the_shipped_registry_and_its_audit_entry_names_no_tool(
    tmp_path: Path,
) -> None:
    """The retired ``version.seal`` is no refusal of a stage gate: dispatch answers it as it does any unknown
    name, with an error before a step or a body runs, so the audit entry has no tool and no reason code."""
    _registry, shipped = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=())

    result = shipped.call("version.seal", encoded({}), context(Surface.mcp, tmp_path))

    assert (result.status, codes_of(result)) == (EnvelopeStatus.error, [findings.DISPATCH_UNKNOWN_TOOL])
    [entry] = entries_in(tmp_path / ".benchhand" / "logs" / "audit")
    assert entry["status"] == "error"
    assert entry["unknown_tool"] is True
    assert "tool" not in entry
    assert "reason_code" not in entry
    assert entry["finding_codes"] == [findings.DISPATCH_UNKNOWN_TOOL]
    assert "version.seal" not in json.dumps(entry)


def test_arguments_one_byte_over_the_bound_are_refused_before_validation(registry: ToolRegistry) -> None:
    recorder = Recorder()
    frame = encoded({"pad": ""})
    raw = frame[:-2] + b"x" * (MAX_ARGUMENTS_BYTES + 1 - len(frame)) + frame[-2:]
    assert len(raw) == MAX_ARGUMENTS_BYTES + 1

    result = chain(registry, recorder).call(READ, raw, context(Surface.mcp))

    assert_refused(result, recorder, findings.VALIDATION_ARGUMENTS_TOO_LARGE)
    assert [(entry.tool, entry.unknown_tool) for entry in recorder.audit] == [(READ, False)]


def test_arguments_one_level_over_the_bound_are_refused_before_validation(registry: ToolRegistry) -> None:
    recorder = Recorder()
    levels = MAX_ARGUMENTS_DEPTH + 1
    raw = ('{"a":' + "[" * (levels - 1) + "]" * (levels - 1) + "}").encode()

    result = chain(registry, recorder).call(READ, raw, context(Surface.mcp))

    assert_refused(result, recorder, findings.VALIDATION_ARGUMENTS_TOO_LARGE)


def test_arguments_that_are_not_json_are_refused_before_validation(registry: ToolRegistry) -> None:
    recorder = Recorder()

    result = chain(registry, recorder).call(READ, b'{"a": 1, "a": 2}', context(Surface.mcp))

    assert_refused(result, recorder, findings.VALIDATION_ARGUMENT_NOT_JSON)


def test_validation_gets_the_parsed_plain_value(registry: ToolRegistry) -> None:
    recorder = Recorder()

    chain(registry, recorder).call(READ, b'{"list": [1, {"a": true}]}', context(Surface.mcp))

    [seen] = recorder.bodies
    assert seen.arguments == {"list": [1, {"a": True}]}
    assert type(seen.arguments) is dict
    assert type(seen.arguments["list"]) is list


def test_result_retrieve_gets_the_project_and_session_from_the_context(
    registry: ToolRegistry, tmp_path: Path
) -> None:
    recorder = Recorder()
    claimed = {"handle": "h", "project_root": "/elsewhere", "session_id": "session-of-another-call"}

    chain(registry, recorder).call(RETRIEVE, encoded(claimed), context(Surface.mcp, tmp_path))

    [seen] = recorder.bodies
    assert (seen.context.project_root, seen.context.session_id) == (tmp_path, "session-of-the-call")


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.debug])
def test_the_provider_admin_refusal_names_the_mount_command(surface: Surface) -> None:
    # spec 010, FR-051: an admin entry runs as `benchhand <provider> <admin-cmd>`, not as its tool name.
    descriptor = shipped_descriptor("provider.cli_admin")
    tool = BoundTool(descriptor, lambda *_: None)  # type: ignore[arg-type,return-value]

    refused = dispatch({descriptor.name: tool}, descriptor.name, b"{}", surface)

    assert isinstance(refused, DispatchRefused)
    [action] = refused.envelope.next_actions
    assert (action.tool, action.needs_user) == ("provider.cli_admin", True)
    assert action.reason == (
        "Ask the user to run `benchhand <provider> <admin-cmd>` from the command line; it is an admin command."
    )


def test_the_mount_command_fills_in_the_admin_input_fields() -> None:
    # Each placeholder of the form is a field the mount fills in from the command line: <provider> is the
    # provider, and <admin-cmd> the cli entry's name.
    # bhn-07u5: no CLI mount is registered yet, so the form isn't pinned against a registered command.
    command = admin_command(shipped_descriptor("provider.cli_admin"))
    placeholders = {"<provider>": "provider", "<admin-cmd>": "command"}

    assert command.split() == ["benchhand", *placeholders]
    required = {name for name, field in ProviderCliAdminInput.model_fields.items() if field.is_required()}
    assert set(placeholders.values()) == required


@pytest.mark.parametrize(
    ("tool_name", "command"),
    # spec 009, FR-008: `setup` and `policy set` are its admin commands.
    [
        ("policy.set", "benchhand policy set"),
        ("setup", "benchhand setup"),
    ],
)
def test_the_admin_command_is_the_cli_name_in_spec_009(tool_name: str, command: str) -> None:
    assert admin_command(tool_descriptor(tool_name, Access.admin)) == command


@pytest.mark.parametrize("name", ["rules.compile", "config.get", "config.set"])
def test_a_shipped_admin_tool_without_a_command_line_keeps_its_derived_command(name: str) -> None:
    descriptor = shipped_descriptor(name)

    assert descriptor.cli_command is None
    assert admin_command(descriptor) == "benchhand " + name.replace(".", " ")
