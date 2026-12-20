# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The chain wiring of spec 011 (FR-021, FR-056, SC-001; quickstart scenario 4): a synthetic read, write and
sync-or-job tool, loaded through the real registry and called through the real chain and dispatch, show each
of the six steps acting inbound, outbound in reverse and at commit, with pass-through steps. No record copy is
read and no server starts."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest
from benchhand_contracts.models.common import finding_schema
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.middleware import (
    CallState,
    Chain,
    ChainSlots,
    Envelope,
    RefusedArgument,
    RegistryRefused,
    Surface,
    ToolRegistry,
    findings,
)
from benchhand_core.middleware.cache import CacheStep
from benchhand_core.middleware.chain import ChainSteps
from benchhand_core.middleware.provenance import ProvenanceStep
from benchhand_core.middleware.registry import BODY_WITHOUT_DESCRIPTOR
from benchhand_core.middleware.step import CacheOutcome, Step
from benchhand_core.middleware.telemetry import TelemetryRecord
from benchhand_core.record.finding import Finding, Severity
from middleware.conftest import encoded, write_registry
from middleware.recording import Log, recording_steps

from .conftest import (
    JOB,
    READ,
    TOOLS,
    WRITE,
    context,
    ok_envelope,
    recording_chain,
    synthetic_descriptors,
)

INBOUND = [
    "validation.check",
    "policy.inbound",
    "audit.inbound",
    "provenance.inbound",
    "cache.inbound",
    "telemetry.inbound",
]
OUTBOUND_BEFORE_CUT = ["telemetry.outbound", "cache.outbound", "provenance.outbound"]
OUTBOUND_AFTER_CUT = ["audit.outbound", "policy.outbound", "validation.outbound"]
COMMIT = ["audit.commit", "cache.commit", "telemetry.commit"]
ARGUMENTS = encoded({"value": "seed-7f3a"})


def refusal() -> Envelope:
    found = Finding(code="synthetic.refused", severity=Severity.error, path="benchhand.toml", message="no")
    return ok_envelope().model_copy(update={"status": EnvelopeStatus.error, "findings": [found]})


@pytest.mark.parametrize("tool", TOOLS)
def test_every_step_acts_on_every_tool_in_the_order_of_fr_021(
    registry: ToolRegistry, cut_log: Log, tool: str
) -> None:
    chain = recording_chain(registry, recording_steps(cut_log))

    result = chain.call(tool, ARGUMENTS, context())

    assert cut_log.events == [
        *INBOUND,
        f"body:{tool}",
        *OUTBOUND_BEFORE_CUT,
        "cut",
        *OUTBOUND_AFTER_CUT,
        *COMMIT,
    ]
    assert result.status is EnvelopeStatus.ok


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("step", ["policy", "cache"])
def test_a_refused_call_skips_the_later_inbound_steps_and_the_body_yet_every_step_acts_outbound(
    registry: ToolRegistry, cut_log: Log, step: str, tool: str
) -> None:
    chain = recording_chain(registry, recording_steps(cut_log, {step: refusal()}))

    result = chain.call(tool, ARGUMENTS, context())

    ended = INBOUND.index(f"{step}.inbound") + 1
    assert cut_log.events == [
        *INBOUND[:ended],
        *OUTBOUND_BEFORE_CUT,
        "cut",
        *OUTBOUND_AFTER_CUT,
        *COMMIT,
    ]
    assert result.status is EnvelopeStatus.error


def test_a_validation_refusal_skips_the_body_and_every_later_inbound_step(
    registry: ToolRegistry, cut_log: Log
) -> None:
    refused = (RefusedArgument(findings.VALIDATION_ARGUMENT_INVALID, "/value"),)
    steps = recording_steps(cut_log, {"validation": refusal()}, refused)

    result = recording_chain(registry, steps).call(WRITE, ARGUMENTS, context())

    assert cut_log.events == ["validation.check", *OUTBOUND_BEFORE_CUT, "cut", *OUTBOUND_AFTER_CUT, *COMMIT]
    assert result.status is EnvelopeStatus.error
    assert [f.code for f in result.findings] == ["synthetic.refused"]


@pytest.mark.parametrize(("tool", "raw"), [("synthetic.unknown", ARGUMENTS), (JOB, b"{not json")])
def test_a_dispatch_refusal_runs_no_inbound_step_and_no_body_yet_audit_and_telemetry_act(
    registry: ToolRegistry, cut_log: Log, tool: str, raw: bytes
) -> None:
    result = recording_chain(registry, recording_steps(cut_log)).call(tool, raw, context())

    assert cut_log.events == [*OUTBOUND_BEFORE_CUT, "cut", *OUTBOUND_AFTER_CUT, *COMMIT]
    assert result.status is EnvelopeStatus.error


@pytest.mark.parametrize("tool", TOOLS)
def test_the_registry_chain_with_empty_slots_runs_each_body(
    registry: ToolRegistry, log: Log, tool: str
) -> None:
    result = registry.chain(ChainSlots()).call(tool, encoded({}), context(Surface.debug))

    assert log.events == [f"body:{tool}"]
    assert result.status is EnvelopeStatus.ok


def test_a_registry_load_with_a_body_that_has_no_descriptor_is_refused(tmp_path: Path) -> None:
    folder = write_registry(tmp_path / "tools", *synthetic_descriptors())
    bodies = {name: lambda call: ok_envelope() for name in (*TOOLS, "synthetic.ghost")}

    with pytest.raises(RegistryRefused) as refused:
        ToolRegistry.load(bodies, defined_flags=set(), enabled_flags=set(), folder=folder)

    assert [(f.code, f.subject) for f in refused.value.findings] == [
        (BODY_WITHOUT_DESCRIPTOR, "synthetic.ghost")
    ]


@dataclass
class StandInCache:
    """A recording stand-in for the cache slot. It keeps a deep copy of each envelope it stores, answers a later
    lookup with a copy, and fails a store when told to. ``received`` keeps each object ``store`` got, uncopied,
    so a test can check that the step handed over a copy."""

    lookups: int = 0
    stores: list[Envelope] = field(default_factory=list)
    received: list[Envelope] = field(default_factory=list)
    failing: bool = False

    def lookup(self, call: CallState) -> Envelope | None:
        self.lookups += 1
        return copy.deepcopy(self.stores[-1]) if self.stores else None

    def store(self, envelope: Envelope) -> None:
        self.received.append(envelope)
        if self.failing:
            raise OSError("the store is down")
        self.stores.append(copy.deepcopy(envelope))


@dataclass
class AddsAFindingOnLookup(StandInCache):
    """A cache whose lookup adds a finding to the call it gets and answers a miss."""

    def lookup(self, call: CallState) -> Envelope | None:
        call.added.append(Finding(code="synthetic.lookup", severity=Severity.info, path="x", message="seen"))
        return super().lookup(call)


class MarksAHitThenRaises:
    """A step in the cache's place that marks the call a hit on the way in and then fails."""

    def inbound(self, call: CallState) -> Envelope | None:
        call.cache_outcome = CacheOutcome.hit
        raise RuntimeError("fails after marking a hit")

    def outbound(self, call: CallState) -> None:
        return None

    def commit(self, call: CallState) -> None:
        return None


class FailsOutbound:
    """A step that fails on the way out, as a provenance step that leaves no stamp does."""

    def inbound(self, call: CallState) -> Envelope | None:
        return None

    def outbound(self, call: CallState) -> None:
        raise RuntimeError("no stamp")

    def commit(self, call: CallState) -> None:
        return None


@dataclass
class StandInTelemetry:
    seen: list[TelemetryRecord] = field(default_factory=list)

    def record(self, record: TelemetryRecord) -> None:
        self.seen.append(record)


class EditsInPlaceThenRaises:
    """A step after the cache that edits the call's envelope in place at commit and then fails."""

    def inbound(self, call: CallState) -> Envelope | None:
        return None

    def outbound(self, call: CallState) -> None:
        return None

    def commit(self, call: CallState) -> None:
        assert call.envelope is not None
        call.envelope.findings.append(refusal().findings[0])
        call.envelope.warm = False
        raise RuntimeError("fails after editing in place")


def without_chain_warnings(result: Envelope) -> list[finding_schema.Finding]:
    return [f for f in result.findings if not f.code.startswith("chain.")]


def cache_steps(registry: ToolRegistry, log: Log, cache: Step) -> ChainSteps:
    """Recording steps, with the real provenance step, whose stamp a stored miss needs, and ``cache`` in the
    cache's place."""
    provenance = ProvenanceStep({name: registry.schemas(name) for name in TOOLS})
    return recording_steps(log)._replace(provenance=provenance, cache=cache)


def cache_chain(registry: ToolRegistry, log: Log, cache: StandInCache, tool: str, body: Envelope) -> Chain:
    """The real chain's wiring with the real provenance and cache steps and a recording step in every other
    place, over ``tool`` returning ``body``."""
    bound = registry._tools_for_chain()[tool]  # noqa: SLF001 (the registry's chain-only tool set)
    tools = {tool: replace(bound, body=lambda call: body)}
    return Chain._with_steps(tools, cache_steps(registry, log, CacheStep(cache)))  # noqa: SLF001


@pytest.mark.parametrize("tool", TOOLS)
def test_slots_with_stand_ins_give_the_envelopes_of_empty_slots(registry: ToolRegistry, tool: str) -> None:
    cache, telemetry = StandInCache(), StandInTelemetry()

    empty = registry.chain(ChainSlots()).call(tool, encoded({}), context(Surface.debug))
    filled = registry.chain(ChainSlots(cache=cache, telemetry=telemetry)).call(
        tool, encoded({}), context(Surface.debug)
    )

    assert filled == empty
    assert cache.lookups == 1
    assert cache.stores == [empty]
    [seen] = telemetry.seen
    assert (seen.tool, seen.status, seen.finding_codes, seen.cached) == (
        tool,
        empty.status,
        tuple(finding.code for finding in empty.findings),
        False,
    )


@pytest.mark.parametrize(("tool", "raw"), [("synthetic.unknown", ARGUMENTS), (JOB, b"{not json")])
def test_slots_a_refused_call_never_reaches_the_cache(registry: ToolRegistry, tool: str, raw: bytes) -> None:
    cache, telemetry = StandInCache(), StandInTelemetry()

    result = registry.chain(ChainSlots(cache=cache, telemetry=telemetry)).call(tool, raw, context())

    assert result.status is EnvelopeStatus.error
    assert (cache.lookups, cache.stores) == (0, [])
    assert len(telemetry.seen) == 1  # telemetry still sees the refusal at commit


def test_slots_an_error_result_is_looked_up_but_never_stored(registry: ToolRegistry, log: Log) -> None:
    cache = StandInCache()

    result = cache_chain(registry, log, cache, READ, refusal()).call(READ, ARGUMENTS, context())

    assert result.status is EnvelopeStatus.error
    assert (cache.lookups, cache.stores) == (1, [])


def test_slots_a_cache_hit_differs_from_its_miss_only_in_the_cached_flag(
    registry: ToolRegistry, log: Log
) -> None:
    cache = StandInCache()
    chain = registry.chain(ChainSlots(cache=cache))
    miss = chain.call(READ, encoded({}), context(Surface.debug))
    log.events.clear()

    hit = chain.call(READ, encoded({}), context(Surface.debug))

    assert log.events == []  # the body didn't run on the hit
    assert cache.lookups == 2
    assert miss.provenance is not None
    assert hit.provenance is not None
    assert (miss.provenance.cached, hit.provenance.cached) == (False, True)
    assert hit.provenance.model_dump() == miss.provenance.model_dump() | {"cached": True}
    assert hit.model_dump(exclude={"provenance", "findings"}) == miss.model_dump(
        exclude={"provenance", "findings"}
    )
    assert without_chain_warnings(hit) == without_chain_warnings(miss)


def test_slots_a_failed_store_stores_nothing_and_warns_after_the_envelope_is_validated_once_more(
    registry: ToolRegistry, log: Log
) -> None:
    cache = StandInCache(failing=True)

    result = cache_chain(registry, log, cache, READ, ok_envelope()).call(READ, ARGUMENTS, context())

    assert cache.stores == []
    assert result.status is EnvelopeStatus.ok
    assert [f.code for f in result.findings] == [findings.CACHE_FAILED]
    assert result.findings[0].after_cut is True  # added at commit, after the MCP cut (FR-028)
    assert log.events.count("validation.outbound") == 2  # the warning is checked, after the first pass
    assert log.events[-2:] == ["validation.outbound", "telemetry.commit"]


def test_slots_an_ok_result_with_no_stamp_leaves_the_cache_empty(registry: ToolRegistry, log: Log) -> None:
    cache = StandInCache()
    steps = cache_steps(registry, log, CacheStep(cache))._replace(provenance=FailsOutbound())
    chain = recording_chain(registry, steps)

    first = chain.call(READ, ARGUMENTS, context())
    second = chain.call(READ, ARGUMENTS, context())

    assert cache.stores == []
    assert (first.status, first.provenance) == (EnvelopeStatus.ok, None)
    assert log.events.count(f"body:{READ}") == 2  # the second call missed too
    for result in (first, second):
        assert [f.code for f in result.findings] == [findings.PROVENANCE_NOT_STAMPED]


def test_slots_a_cache_step_that_marks_a_hit_and_raises_leaves_the_call_a_stamped_miss(
    registry: ToolRegistry, log: Log
) -> None:
    chain = recording_chain(registry, cache_steps(registry, log, MarksAHitThenRaises()))

    result = chain.call(READ, ARGUMENTS, context())

    assert f"body:{READ}" in log.events
    assert [f.code for f in result.findings] == [findings.CACHE_FAILED]
    assert result.provenance is not None  # the failed step's hit mark was undone, so the result is stamped
    assert result.provenance.cached is False


def test_slots_a_lookup_gets_a_copy_of_the_call(registry: ToolRegistry, log: Log) -> None:
    cache = AddsAFindingOnLookup()

    result = cache_chain(registry, log, cache, READ, ok_envelope()).call(READ, ARGUMENTS, context())

    assert cache.lookups == 1
    assert result.findings == []  # the finding the lookup added to its copy never reached the call
    assert len(cache.stores) == 1


def test_slots_a_step_after_the_cache_that_edits_the_envelope_in_place_and_raises_leaves_the_stored_entry_unchanged(
    registry: ToolRegistry, log: Log
) -> None:
    cache = StandInCache()
    steps = cache_steps(registry, log, CacheStep(cache))._replace(telemetry=EditsInPlaceThenRaises())

    result = recording_chain(registry, steps).call(READ, ARGUMENTS, context())

    assert len(cache.stores) == 1
    # The step handed the store a copy, which the later step's edit in place didn't reach.
    assert (cache.received[0].findings, cache.received[0].warm) == ([], True)
    assert cache.stores[0].findings == []
    assert cache.stores[0].warm is True
    assert result.warm is True  # the chain undid the failed step's edit too
