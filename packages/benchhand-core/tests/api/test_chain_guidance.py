# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Guidance and order follow the findings present at the cut (spec 008 FR-036, spec 011 FR-063; bead bhn-f1ap),
through the real ``Chain.call`` and the real validation and provenance steps over a synthetic registry.

The chain calls the cut site after its outbound provenance step. On the MCP and command-line surfaces it calls the
builder's ``refresh_guidance()`` on a result that meets the envelope contract, so a finding a step added before
that point is ordered by FR-008 and named in the guidance. A finding added after it is appended and changes
neither. The debug surface refreshes nothing, and a malformed result is left for outbound validation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from benchhand_contracts import violations
from benchhand_contracts.envelope import ENVELOPE_SCHEMA_ID
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.envelope import ResultParts, build
from benchhand_core.middleware import (
    CallState,
    Chain,
    ChainSlots,
    Envelope,
    Surface,
    ToolRegistry,
    bounding,
    findings,
)
from benchhand_core.middleware.chain import ChainSteps, ToolBody, _steps_for
from benchhand_core.record.finding import Finding, Severity
from contracts_gen.normalise import LiftedTool
from contracts_gen.sources import MODELS_OUT, REPO_ROOT, SCHEMAS_OUT, load_contracts
from contracts_gen.tools import write_tool_registry
from middleware.conftest import encoded, tool_descriptor, write_registry

from .conftest import READ, TOOLS, context, synthetic_descriptors

ARGUMENTS = encoded({})
VALID_ENVELOPE = {"status": "ok", "warm": False, "warm_reason": "cold", "findings": [], "next_actions": []}
WARNING = Finding(
    code="synthetic.step_warning", severity=Severity.warning, path="benchhand.toml", message="w"
)
LATE_WARNING = Finding(
    code="synthetic.late_warning", severity=Severity.warning, path="hw/x.yaml", message="l"
)
ERROR = Finding(code="synthetic.step_error", severity=Severity.error, path="benchhand.toml", message="e")
INFO = Finding(code="synthetic.body_info", severity=Severity.info, path="benchhand.toml", message="i")
BODY_CODES = ["synthetic.body_info"]
UNDER_THE_BUDGET = 4000


@dataclass
class AddsOnTheWay:
    """A step that adds one finding in its outbound pass and records the owners of the findings it then sees."""

    added: Finding
    owners_seen: list[list[str | None]]

    def inbound(self, call: CallState) -> Envelope | None:
        return None

    def outbound(self, call: CallState) -> None:
        call.add_finding(self.added)
        self.owners_seen.append(call.owners_of_findings())

    def commit(self, call: CallState) -> None:
        return None


@dataclass
class SeesOwners:
    """A step after the cut that records the owners of the findings the envelope holds then."""

    owners_seen: list[list[str | None]]

    def inbound(self, call: CallState) -> Envelope | None:
        return None

    def outbound(self, call: CallState) -> None:
        self.owners_seen.append(call.owners_of_findings())

    def commit(self, call: CallState) -> None:
        return None


def body_with_an_info(call: CallState) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.ok, findings=[INFO]))


def registry_of(tmp_path: Path, body: ToolBody) -> ToolRegistry:
    """A registry of the synthetic tools, each run by ``body``."""
    folder = write_registry(tmp_path / "tools", *synthetic_descriptors())
    return ToolRegistry.load(
        dict.fromkeys(TOOLS, body), defined_flags=set(), enabled_flags=set(), folder=folder
    )


@pytest.fixture
def registry(tmp_path: Path) -> ToolRegistry:
    return registry_of(tmp_path, body_with_an_info)


ENVELOPE_TOOL = "synthetic.envelope_input"
PAYLOAD_CONTRACT = "../tool/descriptor.schema.json#/$defs/ToolAnnotations"
"""The packaged envelope contract, which stands in for an input contract that declares fields, as in
``test_validation_step``. The synthetic tools take none, so no argument of theirs has a pointer."""


@pytest.fixture
def argument_registry(tmp_path: Path) -> ToolRegistry:
    """A registry of one tool whose input contract is the envelope's, so a wrong ``status`` is refused at
    ``/status``."""
    return contract_registry_of(tmp_path, body_with_an_info)


def contract_registry_of(tmp_path: Path, body: ToolBody) -> ToolRegistry:
    """A registry of ``ENVELOPE_TOOL``, run by ``body``, whose bundles the generator built from the packaged
    contracts, so outbound validation checks its result against the envelope contract."""
    descriptor = tool_descriptor(ENVELOPE_TOOL).model_dump(mode="json", exclude_none=True)
    tool = LiftedTool("envelope/envelope.schema.json", None, descriptor, PAYLOAD_CONTRACT)
    folder = tmp_path / "argument-tools"
    write_tool_registry([tool], load_contracts(REPO_ROOT / SCHEMAS_OUT), REPO_ROOT / MODELS_OUT, folder)
    return ToolRegistry.load({ENVELOPE_TOOL: body}, defined_flags=set(), enabled_flags=set(), folder=folder)


def steps_of(registry: ToolRegistry, tools: tuple[str, ...] = TOOLS, **replaced: object) -> ChainSteps:
    """The real six steps over the schemas of ``tools``, with the named steps replaced."""
    schemas = {name: registry.schemas(name) for name in tools}
    return _steps_for(ChainSlots(), schemas)._replace(**replaced)


def chain_over(registry: ToolRegistry, steps: ChainSteps) -> Chain:
    return Chain._with_steps(registry._tools_for_chain(), steps)  # noqa: SLF001 (the chain's test-only constructor)


def assert_valid(result: Envelope) -> None:
    assert violations(ENVELOPE_SCHEMA_ID, result.to_wire()) == []


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.cli])
def test_validation_refusal_first(argument_registry: ToolRegistry, surface: Surface) -> None:
    result = argument_registry.chain(ChainSlots()).call(
        ENVELOPE_TOOL, encoded(VALID_ENVELOPE | {"status": 5}), context(surface)
    )

    assert result.status is EnvelopeStatus.error
    assert result.findings[0].code == findings.VALIDATION_ARGUMENT_INVALID
    assert result.findings[0].argument is not None
    pointer = result.findings[0].argument.pointer
    assert pointer == "/status"
    assert result.guidance is not None
    assert f"{findings.VALIDATION_ARGUMENT_INVALID} " in result.guidance
    assert f'argument "{pointer}"' in result.guidance
    assert_valid(result)


def added_before_the_body_findings(registry: ToolRegistry, surface: Surface) -> Envelope:
    """The result of a call whose body gave an information finding and whose cache step added a warning before
    the cut."""
    steps = steps_of(registry, cache=AddsOnTheWay(WARNING, []))
    return chain_over(registry, steps).call(READ, ARGUMENTS, context(surface))


def assert_warning_first_and_named(result: Envelope) -> None:
    assert [item.code for item in result.findings] == [WARNING.code, *BODY_CODES]
    assert result.guidance is not None
    assert result.guidance.startswith("Nothing blocks: no finding is an error. The first warning: ")
    assert WARNING.code in result.guidance
    assert '"benchhand.toml"' in result.guidance
    assert INFO.code not in result.guidance
    assert_valid(result)


def test_step_added_finding_ordered(registry: ToolRegistry) -> None:
    """A step's error goes ahead of the body's information finding, and the guidance names it as blocking."""
    steps = steps_of(registry, cache=AddsOnTheWay(ERROR, []))

    result = chain_over(registry, steps).call(READ, ARGUMENTS, context(Surface.mcp))

    assert [item.code for item in result.findings] == [ERROR.code, *BODY_CODES]
    assert result.guidance is not None
    assert result.guidance.startswith(f"The first finding blocks: {ERROR.code} ")
    assert '"benchhand.toml"' in result.guidance
    assert_valid(result)


def test_cli_surface_refreshed(registry: ToolRegistry, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    real = bounding.refresh_guidance

    def spy(envelope: Envelope) -> Envelope:
        calls.append("refresh")
        return real(envelope)

    monkeypatch.setattr(bounding, "refresh_guidance", spy)

    result = added_before_the_body_findings(registry, Surface.cli)

    assert calls == ["refresh"]
    assert_warning_first_and_named(result)


def test_uncut_mcp_refreshed(registry: ToolRegistry) -> None:
    """An MCP result well under the budget is not cut, and still gets the order and guidance re-derived."""
    result = added_before_the_body_findings(registry, Surface.mcp)

    assert len(result.model_dump_json()) < UNDER_THE_BUDGET
    assert bounding.cuts(context(Surface.mcp))

    assert_warning_first_and_named(result)


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.cli])
def test_a_finding_added_after_the_cut_is_appended_and_changes_neither_order_nor_guidance(
    registry: ToolRegistry, surface: Surface
) -> None:
    without = chain_over(registry, steps_of(registry)).call(READ, ARGUMENTS, context(surface))
    steps = steps_of(registry, audit=AddsOnTheWay(LATE_WARNING, []))

    result = chain_over(registry, steps).call(READ, ARGUMENTS, context(surface))

    assert [item.code for item in result.findings] == [*BODY_CODES, LATE_WARNING.code]
    assert result.guidance == without.guidance
    assert_valid(result)


def test_each_finding_keeps_its_owner_through_the_reorder(registry: ToolRegistry) -> None:
    seen: list[list[str | None]] = []
    steps = steps_of(registry, cache=AddsOnTheWay(WARNING, []), audit=SeesOwners(seen))

    result = chain_over(registry, steps).call(READ, ARGUMENTS, context(Surface.cli))

    assert [item.code for item in result.findings] == [WARNING.code, *BODY_CODES]
    assert seen == [["cache", None]]


BODY_WARNING = Finding(
    code="synthetic.body_warning", severity=Severity.warning, path="hw/x.yaml", message="w"
)
BODY_ERROR = Finding(code="synthetic.body_error", severity=Severity.error, path="hw/x.yaml", message="e")


def body_warning_then_error(call: CallState) -> Envelope:
    """A schema-valid result whose own findings put its warning before its error."""
    built = build(ResultParts(status=EnvelopeStatus.ok, findings=[BODY_ERROR, BODY_WARNING]))
    return built.model_copy(update={"findings": list(reversed(built.findings))})


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.cli])
def test_a_step_error_goes_after_the_body_error_it_follows(tmp_path: Path, surface: Surface) -> None:
    """The builder is the one authority on the order before the cut: a step's error added there goes after the
    body's own error, and the guidance names the body's error."""
    registry = registry_of(tmp_path, body_warning_then_error)
    steps = steps_of(registry, cache=AddsOnTheWay(ERROR, []))

    result = chain_over(registry, steps).call(READ, ARGUMENTS, context(surface))

    assert [item.code for item in result.findings] == [BODY_ERROR.code, ERROR.code, BODY_WARNING.code]
    assert result.guidance is not None
    assert result.guidance.startswith(f"The first finding blocks: {BODY_ERROR.code} ")
    assert_valid(result)


def body_with_a_warning(call: CallState) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.ok, findings=[BODY_WARNING]))


BODY_GUIDANCE = build(ResultParts(status=EnvelopeStatus.ok, findings=[BODY_WARNING])).guidance
"""The guidance ``body_with_a_warning`` gives, which names its warning."""


def test_debug_neither_reorders_nor_refreshes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The debug surface prints the result with no cut and no refresh (spec 011 FR-028): a step's error goes
    after the body's errors and before its warning, and the guidance stays the body's."""
    calls: list[str] = []
    real = bounding.refresh_guidance

    def spy(envelope: Envelope) -> Envelope:
        calls.append("refresh")
        return real(envelope)

    monkeypatch.setattr(bounding, "refresh_guidance", spy)
    registry = registry_of(tmp_path, body_with_a_warning)
    steps = steps_of(registry, cache=AddsOnTheWay(ERROR, []))

    result = chain_over(registry, steps).call(READ, ARGUMENTS, context(Surface.debug))

    assert calls == []
    assert [item.code for item in result.findings] == [ERROR.code, BODY_WARNING.code]
    assert result.guidance == BODY_GUIDANCE
    assert result.guidance is not None
    assert BODY_WARNING.code in result.guidance
    assert ERROR.code not in result.guidance


def body_with_no_finding_but_none(call: CallState) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.ok)).model_copy(update={"findings": [None]})


def body_with_empty_guidance(call: CallState) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.ok, findings=[INFO])).model_copy(update={"guidance": ""})


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.cli])
@pytest.mark.parametrize("body", [body_with_no_finding_but_none, body_with_empty_guidance])
@pytest.mark.parametrize(
    "added", [None, WARNING, ERROR], ids=["nothing-added", "a-step-warning", "a-step-error"]
)
def test_an_invalid_body_result_is_left_for_outbound_validation(
    tmp_path: Path, surface: Surface, body: ToolBody, added: Finding | None
) -> None:
    """The cut call site refreshes only a result that meets the contract, so it neither crashes on a malformed
    one nor repairs it: outbound validation reports it first (spec 011 FR-028, FR-037), and a finding a step
    added while the findings were malformed follows its error."""
    registry = contract_registry_of(tmp_path, body)
    replaced = {} if added is None else {"cache": AddsOnTheWay(added, [])}
    steps = steps_of(registry, (ENVELOPE_TOOL,), **replaced)

    result = chain_over(registry, steps).call(ENVELOPE_TOOL, encoded(VALID_ENVELOPE), context(surface))

    assert result.status is EnvelopeStatus.error
    assert result.findings[0].code == findings.VALIDATION_RESULT_INVALID
    if added is not None:
        assert added.code in [item.code for item in result.findings[1:]]
    assert_valid(result)


WIRE_ERROR = ERROR.model_copy(update={"severity": "error"})
"""``ERROR`` with its severity the wire string, not the enum member: it meets the contract but skipped the model's
validation."""


def body_with_an_info_and_a_wire_error(call: CallState) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.ok, findings=[INFO])).model_copy(
        update={"findings": [INFO, WIRE_ERROR]}
    )


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.cli])
@pytest.mark.parametrize("source", ["body", "step"])
@pytest.mark.filterwarnings("ignore:Pydantic serializer warnings")  # the wire string where the enum belongs
def test_a_finding_that_skipped_validation_is_ordered_and_keeps_its_owner(
    tmp_path: Path, surface: Surface, source: str
) -> None:
    """A wire-valid finding whose severity is a string is rebuilt before the refresh sorts it, so it goes first
    as the error it is and keeps the owner it had."""
    seen: list[list[str | None]] = []
    if source == "body":
        registry = registry_of(tmp_path, body_with_an_info_and_a_wire_error)
        steps = steps_of(registry, audit=SeesOwners(seen))
        owners: list[str | None] = [None, None]
    else:
        registry = registry_of(tmp_path, body_with_an_info)
        steps = steps_of(registry, cache=AddsOnTheWay(WIRE_ERROR, []), audit=SeesOwners(seen))
        owners = ["cache", None]

    result = chain_over(registry, steps).call(READ, ARGUMENTS, context(surface))

    assert [item.code for item in result.findings] == [ERROR.code, INFO.code]
    assert result.findings[0].severity is Severity.error
    assert result.guidance is not None
    assert result.guidance.startswith(f"The first finding blocks: {ERROR.code} ")
    assert seen == [owners]
    assert_valid(result)


@pytest.mark.parametrize("surface", [Surface.mcp, Surface.cli])
def test_a_valid_body_result_through_the_contract_registry_leaves_as_ok(
    tmp_path: Path, surface: Surface
) -> None:
    """The control for the invalid results: the same tool and steps pass a valid result through."""
    registry = contract_registry_of(tmp_path, body_with_an_info)

    result = chain_over(registry, steps_of(registry, (ENVELOPE_TOOL,))).call(
        ENVELOPE_TOOL, encoded(VALID_ENVELOPE), context(surface)
    )

    assert result.status is EnvelopeStatus.ok
    assert [item.code for item in result.findings] == BODY_CODES
