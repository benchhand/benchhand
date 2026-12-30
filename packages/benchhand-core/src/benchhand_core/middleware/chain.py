# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The chain every tool call passes (spec 011, FR-020, FR-021, FR-026, FR-027, FR-030, FR-064; research R6).

Dispatch acts first: it parses the raw arguments, looks up the tool and checks the surface, and a refusal there
skips every inbound step and the body (``dispatch``). The six steps sit in a fixed order: validation, policy,
audit, provenance, cache, telemetry. Inbound they act in
that order, and the first envelope a step returns, a refusal or a cache answer, ends the inbound pass and skips
the body. Outbound every step acts in reverse on whatever envelope the call has, with the cut between
provenance and audit (FR-063). A result the cut saves for retrieval is first checked by outbound validation, so the
saved whole holds only what passed, with the repairs; the part is checked again after the cut (FR-037). Each body
is told the chain's store and the bytes its stamped reply may take (``CallState.reply``). Then audit, cache and
telemetry commit, in that order, on the final envelope; a
warning a commit adds is placed after the cut, carries ``after_cut: true`` on a call that was cut, and the
envelope is validated once more. After outbound validation and again before telemetry commits, the envelope is
measured against the run's result bound, and cut again when the steps after the cut made it too large
(``bounding.refit``), so no result leaves the MCP surface over the bound. Last, on the MCP surface, the chain notes
the digest of a result the final envelope completes whole, such as ``release.prepare``'s ``view_sha256``, for the
call's project and session (``delivery``), which ``release.approve`` asks before it writes.

Every step call and the body are isolated (FR-031, FR-061). A step that raises, or that removes the call's
envelope, has its changes to the call undone, gets the outcome of ``failures.step_failed`` and acts in no later
pass of that call. A body that raises gives the error envelope of ``failures.tool_failed``, which then takes
the outbound and commit passes like any envelope. A body whose result already carries the cut's marks (``truncated``
or a ``synthetic`` finding), which only the chain's own cut sets, is withheld the same way, as
``chain.result.already_cut``, before the chain's cut runs; ``result.retrieve`` alone may return them.

No step may change the validated arguments or input (FR-067). An inbound step that changes either in place has its
changes undone and the call ends with ``chain.arguments_changed``, before the body runs; a change the body or a
later step makes is undone, so the stamp, the audit and the cache credit the validated value (``_Held``)."""

from __future__ import annotations

import copy
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from benchhand_contracts.models.tool.audit_schema import AuditSettings
from pydantic import BaseModel

from benchhand_core.config import in_force
from benchhand_core.envelope.limits import RESULT_BOUND_BYTES
from benchhand_core.middleware import bounding, delivery, failures
from benchhand_core.middleware.audit import AuditStep, audit_defaults
from benchhand_core.middleware.cache import Cache, CacheStep
from benchhand_core.middleware.descriptors import ToolDescriptor
from benchhand_core.middleware.dispatch import DispatchRefused, dispatch
from benchhand_core.middleware.failures import ChainPass, StepFailure
from benchhand_core.middleware.finaliser import ChainResultFinaliser
from benchhand_core.middleware.findings import CHAIN_RESERVE_BYTES, Placement, holds_findings, place_owned
from benchhand_core.middleware.parse import DEFAULT_BOUNDS, ArgumentBounds
from benchhand_core.middleware.policy import PolicyStep, StageCheck, StageCheckUnavailable
from benchhand_core.middleware.provenance import ProvenanceStep, ProviderHost
from benchhand_core.middleware.step import (
    CacheOutcome,
    CallContext,
    CallFacts,
    CallState,
    Envelope,
    JsonObject,
    RefusedArgument,
    ReplyBound,
    Step,
    ToolReport,
    ValidationStep,
)
from benchhand_core.middleware.telemetry import Telemetry, TelemetryStep
from benchhand_core.middleware.validation import ContractValidation
from benchhand_core.record.finding import Finding

if TYPE_CHECKING:
    from benchhand_core.config.in_force import SettingsInForce
    from benchhand_core.envelope.store import ResultStore
    from benchhand_core.jobs.finalise import ResultFinaliser
    from benchhand_core.middleware.registry import ToolSchemas

ToolBody = Callable[[CallState], Envelope]
"""A tool's body: it reads the validated ``call.arguments``, never the raw value, and returns its envelope."""


@dataclass(frozen=True)
class PlaceholderBody:
    """The typed marker of a tool whose descriptor ships but whose body isn't built. It satisfies the registry's
    body check (011 FR-070), so the descriptor stays in the generated registry, but the registry never lists or
    dispatches a tool bound to it: a call to it ends as an unknown tool. Calling it is a bug, so it raises."""

    tool: str

    def __call__(self, call: CallState) -> Envelope:
        raise RuntimeError(f"{self.tool} is a placeholder and is never dispatched")


class LimitsRefused(Exception):
    """The limits of the call's project can't be known: its ``benchhand.toml`` gave no layer, or sets a limit to a
    value that can't be applied. ``findings`` are the loader's or the resolver's own (spec 009, FR-073). The call is
    refused with them (``failures.limits_refused``) and its tool doesn't run."""

    def __init__(self, findings: Sequence[Finding]) -> None:
        self.findings = tuple(findings)
        super().__init__("the limits of the call's project can't be known")


LimitsFor = Callable[[Path | None], "SettingsInForce"]
"""The settings in force for a call on the project at a folder, or on none, its binding's snapshot:
``ChainSlots.limits_for``. Raises ``LimitsRefused`` when they can't be known."""


@dataclass(frozen=True)
class _Bounds:
    """The bounds one call runs under: those of ``ChainSlots``, or the ones its project's limits give."""

    arguments: ArgumentBounds
    result_bound: int


@dataclass(frozen=True)
class BoundTool:
    """A tool's descriptor with the body that runs it."""

    descriptor: ToolDescriptor
    body: ToolBody


@dataclass(frozen=True)
class ChainSlots:
    """The only configurable part of the chain (FR-030). An empty slot passes the call through."""

    stage_check: StageCheck = field(default_factory=StageCheckUnavailable)
    """The policy step's stage check, asked about every ``seal``, ``freeze`` and ``release`` call (FR-040). The
    default refuses each of them (FR-032)."""
    audit: AuditSettings = field(default_factory=audit_defaults, kw_only=True)
    """The audit's retention and rotation size (FR-047), given by keyword only so the positional order stays
    ``stage_check``, ``cache``, ``telemetry``. The default is for a chain built without a configuration; the
    edge passes the run's ``[audit]`` table, resolved by spec 009's loader (FR-072)."""
    arguments: ArgumentBounds = field(default=DEFAULT_BOUNDS, kw_only=True)
    """The byte and depth bounds on a call's arguments (FR-069), the values in force for the run: the registry
    defaults unless the user's file, the project's file or ``--limit`` set them (spec 009, FR-072)."""
    cache: Cache | None = None
    """The cache; None passes every call through (FR-053)."""
    telemetry: Telemetry | None = None
    """The telemetry; None passes every call through (FR-054)."""
    store: ResultStore | None = field(default=None, kw_only=True)
    """The store that keeps the whole of each result the cut leaves out of the part it sends (spec 008, FR-048).
    None is the server process's store (``bounded.process_store``)."""
    result_bound: int = field(default=RESULT_BOUND_BYTES, kw_only=True)
    """The bound in bytes on a result the MCP surface sends, the effective ``envelope.result_bound_bytes`` of the run
    (spec 008 FR-037; spec 009 FR-072). The cut leaves the chain's reserve of it to the steps after the cut."""
    providers: ProviderHost | None = field(default=None, kw_only=True)
    """The provider host the provenance step asks for each provider a body reported (spec 010, FR-066). None
    registers no provider, so the stamp's provider list stays empty."""
    limits_for: LimitsFor | None = field(default=None, kw_only=True)
    """The limits in force for each call, by the project of its context (``CallContext.project_root``), from which a
    call takes its argument bounds, its result bound and its audit settings in place of ``arguments``,
    ``result_bound`` and ``audit``, and which are put in force for it (``benchhand_core.config.in_force``). A server
    that starts with no project resolves a project's limits when its first call after the bind asks (spec 009,
    FR-072; bead bhn-04j49). None: every call takes the slots' own values."""
    enabled_flags: frozenset[str] = field(default=frozenset(), kw_only=True)
    """The flags the edge turned on for the run, which each call's ``CallFacts`` carries to its body;
    ``build_chain`` sets them from its ``enabled_flags``."""


class ChainSteps(NamedTuple):
    """The six steps; the field order is the chain's order (FR-020)."""

    validation: ValidationStep
    policy: Step
    audit: Step
    provenance: Step
    cache: Step
    telemetry: Step


class PassThroughStep:
    """A step that lets every call through and adds nothing."""

    def inbound(self, call: CallState) -> Envelope | None:
        return None

    def outbound(self, call: CallState) -> None:
        return None

    def commit(self, call: CallState) -> None:
        return None


def _steps_for(slots: ChainSlots, schemas: Mapping[str, ToolSchemas]) -> ChainSteps:
    # An empty cache or telemetry slot passes through.
    # Without a ``slots.providers`` the provenance step's host is NoProviderHost, so the provider list is empty.
    return ChainSteps(
        validation=ContractValidation(schemas),
        policy=PolicyStep(slots.stage_check),
        audit=AuditStep(slots.audit),
        provenance=ProvenanceStep(schemas, slots.providers),
        cache=PassThroughStep() if slots.cache is None else CacheStep(slots.cache),
        telemetry=PassThroughStep() if slots.telemetry is None else TelemetryStep(slots.telemetry),
    )


class Chain:
    """The one path by which a tool runs (FR-022)."""

    def __init__(
        self,
        tools: Mapping[str, BoundTool],
        slots: ChainSlots | None = None,
        *,
        schemas: Mapping[str, ToolSchemas] | None = None,
    ) -> None:
        """A chain over ``tools``, whose validation step checks each tool against its ``schemas`` by name. A tool
        with no schemas is refused with ``chain.validation.failed`` (FR-032); ``ToolRegistry.chain`` passes them.
        Raises ``InputModelMissing`` when no generated model answers a tool's input contract."""
        chosen = slots or ChainSlots()
        self._bind(tools, _steps_for(chosen, schemas or {}), chosen)

    @classmethod
    def _with_steps(
        cls,
        tools: Mapping[str, BoundTool],
        steps: ChainSteps,
        store: ResultStore | None = None,
        *,
        result_bound: int = RESULT_BOUND_BYTES,
    ) -> Chain:
        """For tests only: a chain over ``steps`` in place of the steps the slots build."""
        chain = cls.__new__(cls)
        chain._bind(tools, steps, ChainSlots(store=store, result_bound=result_bound))
        return chain

    def _bind(self, tools: Mapping[str, BoundTool], steps: ChainSteps, slots: ChainSlots) -> None:
        self._bounds = _Bounds(slots.arguments, slots.result_bound)
        self._limits_for = slots.limits_for
        self._store = slots.store
        self._enabled_flags = slots.enabled_flags
        self._tools = {
            name: BoundTool(tool.descriptor.model_copy(deep=True), tool.body) for name, tool in tools.items()
        }
        self._steps = steps

        def make_job_finaliser(
            start: CallState, report: ToolReport | None, success_report: bool
        ) -> ResultFinaliser:
            # A closure, not a bound method: a deep copy of the call shares it and copies no chain.
            return ChainResultFinaliser(start, self._finalise_pass, report, success_report=success_report)

        self._make_job_finaliser = make_job_finaliser

    def call(self, tool_name: str, raw_arguments: bytes, context: CallContext) -> Envelope:
        """Run the tool ``tool_name`` on the JSON bytes ``raw_arguments`` through dispatch and the six steps, and
        return its envelope.

        Dispatch refuses an unknown name, an admin tool off the ``cli`` surface, and arguments the parser refuses,
        in that order; a refusal skips the inbound steps and the body, and takes the outbound and commit passes
        (FR-064, FR-067, FR-069). The chain owns what it works on: it copies the registry's descriptor, the body's
        envelope and a step's answer as each comes in, and the envelope it returns, so no step or body can change
        an object the caller, the registry or a step keeps."""
        started = time.monotonic()
        try:
            limits = self._limits_of(context)
        except LimitsRefused as refused:
            return self._refused_call(tool_name, started, context, failures.limits_refused(refused.findings))
        bounds = self._bounds_of(limits)
        with in_force.in_force(limits):
            dispatched = dispatch(self._tools, tool_name, raw_arguments, context.surface, bounds.arguments)
            facts = CallFacts(
                started=started,
                dispatch_refused=isinstance(dispatched, DispatchRefused),
                enabled_flags=self._enabled_flags,
            )
            tool = dispatched.tool
            if tool is None:
                # The raw name stays here: the call's state holds no name of an unknown tool (FR-066).
                call = CallState(descriptor=None, context=context, facts=facts)
            else:
                call = CallState(
                    descriptor=tool.descriptor.model_copy(deep=True), context=context, facts=facts
                )
            call.make_job_finaliser = self._make_job_finaliser
            call.reply = self._reply(call, bounds)
            run = _Run(call, bounds)
            if isinstance(dispatched, DispatchRefused):
                call.envelope = dispatched.envelope.model_copy(deep=True)
            else:
                answer = self._inbound(run, dispatched.arguments)
                call.envelope = (
                    _run_body(dispatched.tool, run) if answer is None else answer.model_copy(deep=True)
                )
            call.finding_owners = call.owners_of_findings()
            self._outbound(run)
            self._commit(run)
            delivery.deliver(call, self._store)
            return _envelope(call).model_copy(deep=True)

    def _limits_of(self, context: CallContext) -> SettingsInForce | None:
        """The settings in force for a call from ``context``, read once as the call is admitted, or None when the
        chain holds none."""
        return None if self._limits_for is None else self._limits_for(context.project_root)

    def _bounds_of(self, settings: SettingsInForce | None) -> _Bounds:
        """The bounds of a call under ``settings``: the run's own with none."""
        if settings is None:
            return self._bounds
        values = settings.limits.values
        return _Bounds(
            ArgumentBounds(
                max_bytes=values["chain.max_arguments_bytes"].value,
                max_depth=values["chain.max_arguments_depth"].value,
            ),
            values["envelope.result_bound_bytes"].value,
        )

    def _refused_call(
        self, tool_name: str, started: float, context: CallContext, envelope: Envelope
    ) -> Envelope:
        """A call whose project's limits can't be known: ``envelope`` in place of the tool's run, taking the outbound
        and commit passes under the chain's own bounds, so it gets its audit entry."""
        tool = self._tools.get(tool_name)
        facts = CallFacts(started=started, dispatch_refused=True, enabled_flags=self._enabled_flags)
        descriptor = None if tool is None else tool.descriptor.model_copy(deep=True)
        call = CallState(descriptor=descriptor, context=context, facts=facts)
        call.make_job_finaliser = self._make_job_finaliser
        call.reply = self._reply(call, self._bounds)
        run = _Run(call, self._bounds)
        call.envelope = envelope.model_copy(deep=True)
        call.finding_owners = call.owners_of_findings()
        self._outbound(run)
        self._commit(run)
        return _envelope(call).model_copy(deep=True)

    def _reply(self, call: CallState, bounds: _Bounds) -> ReplyBound:
        """What a body of ``call`` is told of the reply: the chain's store, and the cut's budget less the stamp the
        provenance step adds, measured when the body asks."""
        provenance = self._steps.provenance

        def stamp_bytes() -> int:
            return bounding.stamp_bytes(call, provenance.outbound)

        budget = bounds.result_bound - CHAIN_RESERVE_BYTES
        return ReplyBound(store=self._store, budget=budget, stamp_bytes=stamp_bytes)

    def _finalise_pass(self, call: CallState) -> Envelope:
        """Run the outbound steps and commit on ``call``, a job's final result, without the cut, and return its
        envelope (FR-062). The job ran, so the body counts as run; no inbound step acts on a job's result."""
        call.finding_owners = call.owners_of_findings()
        try:
            limits = self._limits_of(call.context)
        except LimitsRefused:
            limits = None  # the job ran under limits that were known; its result keeps the chain's own bounds
        run = _Run(call, self._bounds_of(limits), body_ran=True, send=False)
        with in_force.in_force(limits):
            self._outbound(run)
            self._commit(run)
        return _envelope(call).model_copy(deep=True)

    def _inbound(self, run: _Run, raw: JsonObject) -> Envelope | None:
        steps = self._steps
        answer = _attempt(
            run, "validation", ChainPass.inbound, lambda call: steps.validation.check(raw, call)
        )
        for name in ChainSteps._fields[1:]:
            if answer is not None:
                return answer
            answer = _attempt(run, name, ChainPass.inbound, getattr(steps, name).inbound)
        return answer

    def _outbound(self, run: _Run) -> None:
        steps = self._steps
        for name in ("telemetry", "cache", "provenance"):
            _attempt(run, name, ChainPass.outbound, _outbound_of(getattr(steps, name)))
        # On a surface that refreshes, the builder's sort is the one order of the findings present at the cut
        # (spec 008 FR-008), so the findings the steps added are appended in the order they came and sorted there.
        refresh = bounding.refreshes(run.call)
        _place_added(run.call, Placement.after_cut if refresh else Placement.before_cut)
        if refresh and bounding.saves(run.call, run.bounds.result_bound, send=run.send):
            # The cut saves the whole for retrieval, so the whole is checked against the tool's contract first, and
            # the saved whole holds only what passed, with the repairs (FR-037). The part is checked again below.
            _attempt(run, "validation", ChainPass.outbound, _outbound_of(steps.validation))
            refresh = bounding.refreshes(run.call)
        bounding.cut(
            run.call, refresh=refresh, send=run.send, store=self._store, bound_bytes=run.bounds.result_bound
        )
        # From here on a step only appends: the part shown keeps its order, and each finding added carries
        # ``after_cut`` (FR-028). Outbound validation's error goes first.
        for name in ("audit", "policy"):
            _attempt(run, name, ChainPass.outbound, _outbound_of(getattr(steps, name)))
            _mark_later(run)
            _place_added(run.call, Placement.after_cut)
        self._validate(run, len(run.call.added))
        self._fit(run)

    def _validate(self, run: _Run, held: int = 0) -> None:
        """Run outbound validation once more, remove what it withheld from the saved whole of a cut result
        (``bounding.withhold``), mark ``after_cut`` on what it adds and writes, and place what it added, with the
        first ``held`` findings of ``call.added`` behind its error (FR-028, FR-037)."""
        present = bounding.repairs_present(run.call)
        before = run.call.envelope
        _attempt(run, "validation", ChainPass.outbound, _outbound_of(self._steps.validation))
        bounding.withhold(run.call, before, self._store)
        bounding.mark_repairs(run.call, present, send=run.send)
        _mark_later(run)
        _place_validated(run.call, held)

    def _fit(self, run: _Run) -> None:
        """Keep the envelope inside the run's result bound (FR-063): cut it again when it is over, validate the new
        part, and send ``chain.result.cut_failed`` in place of anything still over."""
        if bounding.fits(run.call, run.bounds.result_bound, send=run.send):
            return
        bounding.refit(run.call, run.bounds.result_bound, self._store)
        self._validate(run)
        bounding.enforce(run.call, run.bounds.result_bound, send=run.send)

    def _commit(self, run: _Run) -> None:
        steps = self._steps
        _attempt(run, "audit", ChainPass.commit, _commit_of(steps.audit))
        warned = _place_committed(run)
        _attempt(run, "cache", ChainPass.commit, _commit_of(steps.cache))
        warned = _place_committed(run) or warned
        if warned:
            # A warning added at commit comes after the outbound validation check, so the envelope is checked
            # once more (research R6, "The commit phase").
            self._validate(run)
        self._fit(run)
        _attempt(run, "telemetry", ChainPass.commit, _commit_of(steps.telemetry))


@dataclass
class _Run:
    """One call as the chain runs it: its state, the steps that failed on it, whether the body ran, and whether
    its result is sent, so the cut applies; a job's final result is kept, not sent (FR-062)."""

    call: CallState
    bounds: _Bounds
    failed: set[str] = field(default_factory=set)
    body_ran: bool = False
    send: bool = True
    held: _Held = field(default_factory=lambda: _Held())


@dataclass
class _Held:
    """The validated arguments and input of one call, deep copied once per object, not once per step (bhn-gs4g4).
    No step may change them after validation (FR-067), and the chain enforces it, not trusts it: after each inbound
    step that passed, a live field still the object the copy was taken of is compared with the copy by ``==``
    (``changed``), and a change refuses the call. A step that put in another object gets a fresh copy of that field.
    After the body and each later step a change is undone (``settle``), so provenance, audit and cache credit the
    value the body was given, not the body's own edit. The copy is also what a failing step's change is undone to.
    The ``source`` fields name the live objects the copy stands for, by identity."""

    source_arguments: JsonObject | None = None
    source_input: BaseModel | None = None
    arguments: JsonObject | None = None
    input: BaseModel | None = None

    def hold(self, call: CallState) -> None:
        """Copy each of the call's arguments and input that the copy doesn't already stand for."""
        if call.arguments is not self.source_arguments:
            self.source_arguments, self.arguments = call.arguments, copy.deepcopy(call.arguments)
        if call.input is not self.source_input:
            self.source_input, self.input = call.input, _model_copy(call.input)

    def changed(self, call: CallState) -> bool:
        """True when a field the copy stands for was changed in place; else copy any field a step replaced."""
        if call.arguments is self.source_arguments and call.arguments != self.arguments:
            return True
        if call.input is self.source_input and call.input != self.input:
            return True
        self.hold(call)
        return False

    def settle(self, call: CallState) -> None:
        """Undo any change to either field since the copy, made in place or by putting in another object."""
        if call.arguments is not self.source_arguments or call.arguments != self.arguments:
            call.arguments = copy.deepcopy(self.arguments)
            self.source_arguments = call.arguments
        if call.input is not self.source_input or call.input != self.input:
            call.input = _model_copy(self.input)
            self.source_input = call.input

    def restore(self, call: CallState) -> None:
        """Give the call its own copies of the held pair, and keep the held pair for a later failure."""
        call.arguments, call.input = copy.deepcopy(self.arguments), _model_copy(self.input)
        self.source_arguments, self.source_input = call.arguments, call.input


def _model_copy(model: BaseModel | None) -> BaseModel | None:
    return None if model is None else model.model_copy(deep=True)


@dataclass(frozen=True)
class _Snapshot:
    """A copy of what a step can change of a call, so that a step that fails leaves no change behind, even one it
    made in place. The arguments and input are the call's ``_Held`` pair, not a copy per snapshot."""

    held: _Held
    refusal: tuple[RefusedArgument, ...] | None
    descriptor: ToolDescriptor | None
    facts: CallFacts
    envelope: Envelope | None
    cache_outcome: CacheOutcome | None
    report: ToolReport
    added: list[Finding]
    added_owners: list[str | None]
    finding_owners: list[str | None]

    @classmethod
    def of(cls, run: _Run) -> _Snapshot:
        call = run.call
        run.held.hold(call)
        descriptor = None if call.descriptor is None else call.descriptor.model_copy(deep=True)
        envelope = None if call.envelope is None else call.envelope.model_copy(deep=True)
        report = copy.deepcopy(call.report)
        added = [finding.model_copy(deep=True) for finding in call.added]
        return cls(
            run.held,
            call.refusal,
            descriptor,
            call.facts,
            envelope,
            call.cache_outcome,
            report,
            added,
            list(call.added_owners),
            list(call.finding_owners),
        )

    def restore(self, call: CallState) -> None:
        self.held.restore(call)
        call.refusal, call.envelope = self.refusal, self.envelope
        call.descriptor, call.facts, call.cache_outcome, call.report = (
            self.descriptor,
            self.facts,
            self.cache_outcome,
            self.report,
        )
        call.added[:] = self.added
        call.added_owners[:] = self.added_owners
        call.finding_owners[:] = self.finding_owners


StepAct = Callable[[CallState], Envelope | None]


def _outbound_of(step: Step) -> StepAct:
    def act(call: CallState) -> None:
        step.outbound(call)

    return act


def _commit_of(step: Step) -> StepAct:
    def act(call: CallState) -> None:
        step.commit(call)

    return act


def _attempt(run: _Run, name: str, chain_pass: ChainPass, act: StepAct) -> Envelope | None:
    """The envelope that ends the inbound pass, or None, from one step call run in isolation."""
    if name in run.failed:
        return None
    before = _Snapshot.of(run)
    try:
        answer = act(run.call)
        if before.envelope is not None and run.call.envelope is None:
            raise RuntimeError("the step removed the call's envelope")
    except Exception as error:
        before.restore(run.call)
        run.failed.add(name)
        return failures.step_failed(run.call, StepFailure(name, chain_pass, error), body_ran=run.body_ran)
    else:
        return _arguments_kept(run, name, chain_pass, before, answer)
    finally:
        _attribute_added(run.call, name)


def _arguments_kept(
    run: _Run, name: str, chain_pass: ChainPass, before: _Snapshot, answer: Envelope | None
) -> Envelope | None:
    """``answer``, after FR-067 is checked on the step ``name`` that passed (bhn-gs4g4, lead ruling). Before the
    body, a step that changed the validated arguments or input in place has its changes undone and the call is
    refused with ``chain.arguments_changed``, so the body never runs on a value validation didn't pass. After the
    body a call can't be refused, so any change is undone."""
    if chain_pass is not ChainPass.inbound:
        run.held.settle(run.call)
        return answer
    if not run.held.changed(run.call):
        return answer
    before.restore(run.call)
    return failures.arguments_changed(name)


def _attribute_added(call: CallState, owner: str | None) -> None:
    """Give ``owner`` each finding in ``call.added`` that has none yet: the step whose call just ended added it,
    in its pass or in the outcome of its failure (FR-037)."""
    owners = call.added_owners
    del owners[len(call.added) :]
    owners.extend([owner] * (len(call.added) - len(owners)))


def _run_body(tool: BoundTool, run: _Run) -> Envelope:
    """The body's envelope, or the error envelope of a body that raised or returned no envelope."""
    before = _Snapshot.of(run)
    run.body_ran = True
    try:
        envelope = tool.body(run.call)
        if not isinstance(envelope, Envelope):
            raise TypeError("the tool body returned no envelope")
    except Exception as error:
        # The body's other changes are undone, but what it read and reported stands: the stamp names each input
        # it read and each refusal it hit, raised or caught (FR-048, FR-065).
        reported = copy.deepcopy(run.call.report)
        before.restore(run.call)
        if isinstance(reported, ToolReport):
            run.call.report = reported
        return failures.tool_failed(run.call, error)
    finally:
        # The digests are fixed as the body returns, before any outbound step copies the report.
        if isinstance(run.call.report, ToolReport):
            run.call.report.freeze()
        _attribute_added(run.call, None)
    # The body's own change to its arguments isn't credited as its input: the stamp, the audit and the cache take
    # the validated value (FR-067).
    run.held.settle(run.call)
    if _already_cut(tool, envelope, run.call.added[len(before.added) :]):
        return _withhold_body(before, run.call)
    return envelope.model_copy(deep=True)


def _withhold_body(before: _Snapshot, call: CallState) -> Envelope:
    """The error envelope that stands for a body's result withheld as already cut. The findings the body queued
    with ``add_finding`` go with it, so none reaches the caller beside the error; the findings queued before the
    body, by inbound steps, stay."""
    call.added[:] = before.added
    call.added_owners[:] = before.added_owners
    return failures.already_cut(call)


def _already_cut(tool: BoundTool, envelope: Envelope, queued: list[Finding]) -> bool:
    """Whether a body's ``envelope`` carries a mark only the chain's own cut and fallback set: ``truncated`` or a
    ``synthetic`` finding, in the envelope or among the ``queued`` findings the body added, which the outbound pass
    appends after the check. No honest body cuts its own result, and one that does can send the fallback's wire shape
    (a verdict, no payload, ``chain.result.over_bound``) over a payload that contradicts it, which outbound
    validation accepts. ``result.retrieve`` is the one body that sets both: a retrieved part carries ``truncated``
    with the handle of the next part, and ``envelope.part_unshowable`` stand-ins are ``synthetic``."""
    from benchhand_core.envelope.bounded import RETRIEVE_TOOL  # noqa: PLC0415 - bounded imports the store, which imports this package

    if tool.descriptor.name == RETRIEVE_TOOL:
        return False
    if envelope.truncated is not None:
        return True
    found = envelope.findings
    if isinstance(found, list) and any(_is_synthetic(item) for item in found):
        return True
    return any(_is_synthetic(item) for item in queued)


def _is_synthetic(item: object) -> bool:
    """Whether a finding of a body's result is ``synthetic``; a malformed one, a mapping, is read the same way."""
    mark = item.get("synthetic") if isinstance(item, Mapping) else getattr(item, "synthetic", None)
    return bool(mark)


def _mark_later(run: _Run) -> None:
    """Mark each finding steps added since the cut with ``after_cut: true``, because the saved result doesn't
    hold it (FR-028; plan A9). The debug surface and a job's final result carry none."""
    if bounding.marks_later(run.call, send=run.send):
        run.call.added[:] = [finding.model_copy(update={"after_cut": True}) for finding in run.call.added]


def _place_committed(run: _Run) -> bool:
    """Place the findings a commit added after the cut, each marked ``after_cut`` (FR-028). True when it placed
    any."""
    _mark_later(run)
    return _place_added(run.call, Placement.after_cut)


def _place_validated(call: CallState, held: int) -> None:
    """Place the findings outbound validation added first (FR-028), then append the first ``held`` findings of
    ``call.added``, which waited before validation ran because the envelope's findings were malformed, behind its
    error. Each finding keeps its owner."""
    waiting, waiting_owners = call.added[:held], call.added_owners[:held]
    del call.added[:held], call.added_owners[:held]
    _place_added(call, Placement.validation_first)
    call.added[:0] = waiting
    call.added_owners[:0] = waiting_owners
    _place_added(call, Placement.after_cut)


def _place_added(call: CallState, placement: Placement) -> bool:
    """Move the findings steps added into the envelope by ``placement``, dropping none (FR-028, FR-029), and keep
    the owner of each finding beside it. An envelope whose ``findings`` is no list of findings keeps them waiting,
    so outbound validation still sees the malformed result, and rebuilds it with them. True when it placed any."""
    envelope = _envelope(call)
    placed = bool(call.added) and holds_findings(envelope.findings)
    if placed:
        findings, owners = place_owned(
            envelope.findings, call.owners_of_findings(), call.added, call.added_owners, placement
        )
        call.envelope = envelope.model_copy(update={"findings": findings})
        call.finding_owners = owners
        call.added.clear()
        call.added_owners.clear()
    return placed


def _envelope(call: CallState) -> Envelope:
    if call.envelope is None:
        raise RuntimeError("a step removed the call's envelope")
    return call.envelope
