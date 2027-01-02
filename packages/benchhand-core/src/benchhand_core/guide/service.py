# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The guide service: the body of ``flow.guide`` (spec 008, B5; FR-014 to FR-018, FR-020, FR-028, FR-032, FR-051,
FR-052; research R15).

``guide`` returns where the project is: the stage, its goal, the steps of the role's fragment, the tools relevant
now with their notes, the open gates and the next actions, built through the envelope builder. It reads the flow's
state once per call through a ``FlowStateSource``, which stands for spec 001's engine: the stage, the gate states
that its gate-state reader gives (pending decisions ignored, pending VOIDs applied; 001 FR-017, FR-061), its next
actions, the checks the checks-by-iteration rule list selects now, the checks the approved profile or the policy
turns off, the open findings and the running jobs. The guide derives none of them a second way (FR-017).

``render_fragment`` is the one path from the guide files to text (FR-028). The steps come only from a fragment,
and the next actions only from the engine or, for a refusal and a running job, from the tool registry's own calls
(``flow.guide`` and ``jobs.status``). A record value or a diagnostic reaches the result only as a finding, which the
envelope builder quotes as data in the guidance (FR-051).

A role that the flow doesn't name is refused with ``guide.role_unknown`` and a next action that calls the guide as
the lead (FR-015). A role with no fragment at the stage gets the lead's. With no open project the guide renders
``guides/open-project.md`` with status ``ok`` and the engine's next actions (FR-020).

A request may name a stage (bhn-tu5g8). A stage other than the project's current one, or any stage with no project
open, gets reference guidance: the stage's goal, the role's steps and the tools its fragment lists, with
``reference`` true, and no open gate, next action or finding, because the engine's gate advice concerns only where
the project is. The stage named as the current one gets the live guide.

The live guide also lists ``transitions``, the stages ``flow.advance`` may move to (bhn-6p7we). A request with
``compact`` leaves out the steps and the tools and says so (bhn-ymorx). A request with ``overview`` gets the agent
map of :mod:`~benchhand_core.guide.overview` instead, whatever else it names (bhn-4nv94), with the topics and the
stage the open project is at, read from the source once. A
request with a ``topic`` gets that topic's text of :mod:`~benchhand_core.guide.topics`, whatever it names besides
``overview``, or ``guide.topic_unknown`` with the overview as the next action (bhn-ve3j8). Every fragment is rendered
with its made parts filled in: its contract examples, its shipped example files and the kernel facts
(:mod:`~benchhand_core.guide.generated`).

A unit names one item of the record (FR-016; research R15). The guide then lists only the open gates and next
actions that the engine's state says concern that item, and the findings whose subject is the unit; a value in a
next action's arguments that equals the unit doesn't count. A unit that names no item is refused with
``guide.unit_unknown``, and one that names more than one with ``guide.unit_ambiguous``, each with a next action that
calls the guide without the unit. With nothing open for the item, an info finding ``guide.unit_nothing_open`` says
so, and no other item's next action is listed.
"""

from __future__ import annotations

import errno
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

import pydantic
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.flow.gate_state_schema import GateState, State
from benchhand_contracts.models.flow.guide_schema import (
    Fidelity,
    GuideCondition,
    GuideNoProjectPayload,
    GuideOverviewPayload,
    GuideProjectPayload,
    GuideRequest,
    GuideTool,
    GuideTopicEntry,
    GuideTopicPayload,
)
from benchhand_contracts.models.jobs.job_schema import JobHandle
from benchhand_contracts.models.jobs.tools_schema import JobStatusInput
from benchhand_contracts.models.project.flow_schema import FlowStagePhase
from benchhand_contracts.models.record.common_schema import Stage

from benchhand_core.envelope.builder import JOB_FOLLOW_UP_TOOL, ResultParts, build
from benchhand_core.flow.loader import read_stages
from benchhand_core.guide.fragments import SHIPPED_FLOW, FragmentInvalid, GuidePackage, GuideReader
from benchhand_core.guide.overview import overview
from benchhand_core.guide.tools import relevant_tools
from benchhand_core.guide.topics import lead_goal, render, topic_list, topic_text
from benchhand_core.record.finding import Finding, Severity

__all__ = [
    "FLOW_GUIDE",
    "LEAD",
    "OPEN_PROJECT",
    "ROLE_UNKNOWN",
    "TOPIC_UNKNOWN",
    "UNIT_AMBIGUOUS",
    "UNIT_NOTHING_OPEN",
    "UNIT_UNKNOWN",
    "ActionConcern",
    "FlowState",
    "FlowStateSource",
    "GateConcern",
    "NoProject",
    "RecordItem",
    "guide",
    "render_fragment",
]

ItemKind = Literal["part", "concept_variant"]


@dataclass(frozen=True)
class RecordItem:
    """One item of the record that a unit can name: a part by its part number, or a concept variant by its
    candidate id."""

    kind: ItemKind
    name: str


FLOW_GUIDE = "flow.guide"
LEAD = "lead"
"""The lead agent's role, whose fragment every stage has."""
OPEN_PROJECT = "guides/open-project.md"
"""The fragment rendered with no open project (FR-020)."""
ROLE_UNKNOWN = "guide.role_unknown"
"""A role that the flow doesn't name (FR-015)."""
TOPIC_UNKNOWN = "guide.topic_unknown"
"""A topic that the guide doesn't hold (bead bhn-ve3j8)."""
UNIT_UNKNOWN = "guide.unit_unknown"
"""A unit that the record doesn't hold (FR-016)."""
UNIT_AMBIGUOUS = "guide.unit_ambiguous"
"""A unit that names more than one item of the record (FR-016)."""
UNIT_NOTHING_OPEN = "guide.unit_nothing_open"
"""No open gate and no next action concerns the unit's item (FR-016)."""

_FLOW_SUBJECT = "shipped flow"
_FLOW_UNREADABLE = "The shipped flow could not be read ({errno})."
_FLOW_INVALID = "The shipped flow is not valid TOML of the flow contract's stages."
_ROLE_MESSAGE = "The flow names no such role."
_TOPIC_MESSAGE = "The guide holds no such topic."
_TOPIC_REASON = "The guide holds no such topic; the overview lists every topic."
_TOPIC_AGAIN = "read the overview, which lists the topics"
_ROLE_REASON = "The flow names no such role; call the guide as the lead."
_ROLE_AGAIN = "call the guide as the lead"
_UNIT_UNKNOWN_MESSAGE = "The record holds no item of this name."
_UNIT_UNKNOWN_REASON = "The record holds no item named {unit}; call the guide without the unit."
_UNIT_AMBIGUOUS_MESSAGE = "The unit names more than one item of the record."
_UNIT_AMBIGUOUS_REASON = (
    "The unit {unit} names more than one item of the record: {items}; call the guide without the unit."
)
_UNIT_AGAIN = "call the guide without the unit"
_UNIT_NOTHING_OPEN_MESSAGE = "No open gate or next action concerns this unit."
_KIND_NAMES = {"part": "part", "concept_variant": "concept variant"}
_JOB_FOLLOW_UP = "a job runs; follow it until it finishes"


@dataclass(frozen=True)
class _Refusal:
    """A refusal's finding code and message, its reason, and the argument its next action leaves out of the call
    with why."""

    code: str
    message: str
    reason: str
    without: str
    again: str


_ROLE_REFUSAL = _Refusal(ROLE_UNKNOWN, _ROLE_MESSAGE, _ROLE_REASON, "role", _ROLE_AGAIN)


@dataclass(frozen=True, kw_only=True)
class GateConcern:
    """One gate state as spec 001's gate-state reader gives it, and the record item it concerns, or None for the
    project as a whole. A gate that concerns two items comes once for each."""

    gate: GateState
    item: RecordItem | None = None


@dataclass(frozen=True, kw_only=True)
class ActionConcern:
    """One of the engine's next actions and the record item it concerns. An action that concerns two items comes
    once for each."""

    action: EnvelopeNextAction
    item: RecordItem


@dataclass(frozen=True, kw_only=True)
class FlowState:
    """The flow's state for an open project, as spec 001's engine gives it (FR-016 to FR-018).

    ``next_actions`` are the engine's, most useful first: the ones a transition result in this state carries.
    ``checks`` are the check tools that the checks-by-iteration rule list selects now, and ``checks_off`` the check
    tools that the approved profile or the policy turns off. ``findings`` are the open findings, and ``jobs`` the
    jobs that run. ``items`` are the record's items, as the engine reads them through the record service, and
    ``item_actions`` the engine's next actions for each item, most useful first for each.

    STUB(bhn-zpzs): ``items`` and ``item_actions`` arrive with spec 001's engine reader; until then a test fixture
    fills them."""

    stage: Stage
    gates: Sequence[GateConcern] = ()
    next_actions: Sequence[EnvelopeNextAction] = ()
    checks: Sequence[str] = ()
    checks_off: frozenset[str] = field(default_factory=frozenset)
    findings: Sequence[Finding] = ()
    jobs: Sequence[JobHandle] = ()
    items: Sequence[RecordItem] = ()
    item_actions: Sequence[ActionConcern] = ()
    conditions: Sequence[GuideCondition] | None = None
    """The advisory flow engine's evaluation of each condition out of the stage, None when no engine gave one."""
    fidelity: Fidelity | None = None
    """The form-check fidelity the fidelity rule list gives the stage, None when it gives none."""
    flow_stage: str | None = None
    """The stage the project's own flow is at when the shipped flow holds no stage of that id, such as
    ``prototype``; ``stage`` is then the shipped stage whose guide fragment stands in. None when ``stage`` is the
    project's stage itself."""
    phase: FlowStagePhase | None = None
    """The phase of the stage the project is at, as the flow in force gives it; None when no flow loaded."""
    transitions: Sequence[str] | None = None
    """The stages ``flow.advance`` may move to from the stage the project is at, in flow order; None when no flow
    loaded."""

    @property
    def current(self) -> str:
        """The id of the stage the project is at: ``flow_stage``, else ``stage``'s."""
        return self.stage.value if self.flow_stage is None else self.flow_stage


@dataclass(frozen=True)
class _View:
    """What one call lists of the state: the whole project's, or one unit's."""

    open_gates: list[GateState]
    next_actions: list[EnvelopeNextAction]
    findings: list[Finding]
    unit: str | None = None


@dataclass(frozen=True, kw_only=True)
class NoProject:
    """No project is open in the session; ``next_actions`` are the calls that open one (FR-020)."""

    next_actions: Sequence[EnvelopeNextAction]


class FlowStateSource(Protocol):
    """Where the guide reads the flow's state: spec 001's engine (swap bead ``bhn-zpzs``)."""

    def read(self) -> FlowState | NoProject:
        """The state of the session's project, read once for the call, or ``NoProject``."""
        ...


def render_fragment(stage: Stage | None, role: str, *, reader: GuideReader | None = None) -> str:
    """The Markdown of ``role``'s fragment at ``stage``, or of the lead's where the role has none, or of
    ``guides/open-project.md`` for no stage: the one path from the guide files to text (FR-028). Raises
    ``FragmentInvalid`` for a fragment that can't be read."""
    reader = reader or GuideReader(GuidePackage.shipped(), lambda _: None, ())
    return _render(reader, _reference(_stages(reader), stage, role))


def guide(request: GuideRequest, source: FlowStateSource, reader: GuideReader) -> Envelope:
    """The result of one ``flow.guide`` call: ``ok`` with the guide payload, ``refused`` for a role the flow
    doesn't name or a unit that names no item or more than one, or ``error`` with ``guide.fragment_invalid`` for a
    guide file that can't be read. ``source`` is read once, and only for a call it isn't refused before."""
    try:
        return _guide(request, source, reader)
    except FragmentInvalid as invalid:
        return build(ResultParts(status=invalid.status, findings=[invalid.finding]))


def _guide(request: GuideRequest, source: FlowStateSource, reader: GuideReader) -> Envelope:
    if request.overview:
        return _overview(source, reader)
    if request.topic is not None:
        return _topic(request.topic, reader)
    stages = _stages(reader)
    role = request.role or LEAD
    if role not in _roles(stages):
        return _refused(request, _ROLE_REFUSAL, role)
    state = source.read()
    if isinstance(state, NoProject):
        return _without_project(request, reader, stages, role, state)
    return _with_project(request, reader, stages, role, state)


def _overview(source: FlowStateSource, reader: GuideReader) -> Envelope:
    """The agent map, the topics, and the shipped stage whose topic is the open project's guide, with the project's
    own stage as ``flow_stage`` when the shipped flow doesn't hold it."""
    text = overview(reader)
    topics = [GuideTopicEntry(topic=each.topic, summary=each.summary) for each in topic_list(reader)]
    state = source.read()
    if not isinstance(state, FlowState):
        return _ok(GuideOverviewPayload(overview=text, topics=topics), (), ())
    payload = GuideOverviewPayload(
        overview=text, stage=state.stage, flow_stage=state.flow_stage, topics=topics
    )
    return _ok(payload, (), ())


def _topic(topic: str, reader: GuideReader) -> Envelope:
    """The text of ``topic``, or ``guide.topic_unknown`` with the overview, which lists the topics, as the next
    action (bead bhn-ve3j8)."""
    text = topic_text(reader, topic)
    if text is not None:
        return _ok(GuideTopicPayload(topic=topic, text=text), (), ())
    finding = Finding(code=TOPIC_UNKNOWN, severity=Severity.error, subject=topic, message=_TOPIC_MESSAGE)
    action = EnvelopeNextAction(
        tool=FLOW_GUIDE, arguments={"overview": True}, reason=_TOPIC_AGAIN, needs_user=False
    )
    parts = ResultParts(
        status=EnvelopeStatus.refused, findings=[finding], reason=_TOPIC_REASON, next_actions=[action]
    )
    return build(parts)


def _without_project(
    request: GuideRequest, reader: GuideReader, stages: _Stages, role: str, state: NoProject
) -> Envelope:
    if request.unit is not None:
        return _refused(request, _unit_refusal(request.unit, ()), request.unit)
    if request.stage is not None:
        return _reference_guide(reader, stages, role, request, None)
    return _no_project(reader, stages, role, state)


def _with_project(
    request: GuideRequest, reader: GuideReader, stages: _Stages, role: str, state: FlowState
) -> Envelope:
    unit = request.unit
    item = None
    if unit is not None:
        named = [item for item in state.items if item.name == unit]
        if len(named) != 1:
            return _refused(request, _unit_refusal(unit, named), unit)
        item = named[0]
    if request.stage is not None and request.stage.value != state.current:
        return _reference_guide(reader, stages, role, request, unit)
    view = _whole(state) if unit is None or item is None else _narrowed(state, unit, item)
    return _project(reader, stages, (role, request.compact is True), state, view)


def _reference_guide(
    reader: GuideReader, stages: _Stages, role: str, request: GuideRequest, unit: str | None
) -> Envelope:
    """The guidance of a stage that isn't the project's current one, or of any stage with no project open: the
    stage's goal, the role's steps and the tools its fragment lists, marked ``reference``. It holds no open gate,
    no next action and no finding, because the project isn't at the stage and the engine's gate advice concerns
    only where it is (bhn-tu5g8). ``unit`` is validated by the caller and echoed; it narrows nothing here, because
    the steps and tools depend only on the stage and the role. ``compact`` leaves the steps and tools out."""
    stage = request.stage or _FIRST
    fragment = _reference(stages, stage, role)
    steps = _render(reader, fragment)
    goal = _goal(_render(reader, _reference(stages, stage, LEAD)))
    tools = relevant_tools(reader, checks=(), fragment=steps, next_actions=(), checks_off=())
    payload = GuideProjectPayload(
        stage=stage,
        goal=goal,
        role=role,
        fragment=fragment,
        reference=True,
        unit=unit,
        open_gates=[],
        **_shown(steps, tools, compact=request.compact is True),
    )
    return _ok(payload, (), ())


def _shown(steps: str, tools: list[GuideTool], *, compact: bool) -> dict[str, Any]:
    """The payload's ``steps`` and ``tools``, or, for a ``compact`` request, only ``compact`` (bead bhn-ymorx)."""
    return {"compact": True} if compact else {"steps": steps, "tools": tools}


def _project(
    reader: GuideReader, stages: _Stages, asked: tuple[str, bool], state: FlowState, view: _View
) -> Envelope:
    """The live guide of ``state`` for ``asked``, the role and whether the request set ``compact``."""
    role, compact = asked
    fragment = _reference(stages, state.stage, role)
    steps = _render(reader, fragment)
    goal = _goal(_render(reader, _reference(stages, state.stage, LEAD)))
    tools = relevant_tools(
        reader,
        checks=state.checks,
        fragment=steps,
        next_actions=view.next_actions,
        checks_off=state.checks_off,
    )
    payload = GuideProjectPayload(
        stage=state.stage,
        goal=goal,
        role=role,
        fragment=fragment,
        unit=view.unit,
        open_gates=view.open_gates,
        **_shown(steps, tools, compact=compact),
        flow_stage=state.flow_stage,
        phase=state.phase,
        conditions=None if state.conditions is None else list(state.conditions),
        transitions=None if state.transitions is None else list(state.transitions),
        fidelity=state.fidelity,
    )
    return _ok(payload, view.findings, view.next_actions)


def _whole(state: FlowState) -> _View:
    """The whole project's view: every open gate, the transition result's next actions with each running job's
    follow-up, and every finding (FR-017)."""
    engine = _turned_on(state.next_actions, state.checks_off)
    return _View(_open_gates(state.gates), engine + _follow_ups(state.jobs, engine), list(state.findings))


def _narrowed(state: FlowState, unit: str, item: RecordItem) -> _View:
    """``item``'s view, which ``unit`` names: the open gates and the engine's next actions that concern it, and
    the findings whose subject is the unit, with ``guide.unit_nothing_open`` when no gate or action is open for it
    (FR-016). Project-wide gates and job follow-ups concern no one item, so neither is listed."""
    gates = _open_gates([concern for concern in state.gates if concern.item == item])
    concerning = [concern.action for concern in state.item_actions if concern.item == item]
    actions = _turned_on(concerning, state.checks_off)
    findings = [finding for finding in state.findings if finding.subject == unit]
    if not gates and not actions:
        findings.append(
            Finding(
                code=UNIT_NOTHING_OPEN,
                severity=Severity.info,
                subject=unit,
                message=_UNIT_NOTHING_OPEN_MESSAGE,
            )
        )
    return _View(gates, actions, findings, unit)


def _turned_on(actions: Sequence[EnvelopeNextAction], checks_off: frozenset[str]) -> list[EnvelopeNextAction]:
    return [action for action in actions if action.tool not in checks_off]


def _no_project(reader: GuideReader, stages: _Stages, role: str, state: NoProject) -> Envelope:
    fragment = _reference(stages, None, role)
    steps = _render(reader, fragment)
    tools = relevant_tools(reader, checks=(), fragment=steps, next_actions=state.next_actions, checks_off=())
    payload = GuideNoProjectPayload(goal=_goal(steps), role=role, fragment=fragment, steps=steps, tools=tools)
    return _ok(payload, (), state.next_actions)


def _ok(
    payload: GuideProjectPayload | GuideNoProjectPayload | GuideOverviewPayload | GuideTopicPayload,
    findings: Sequence[Finding],
    next_actions: Sequence[EnvelopeNextAction],
) -> Envelope:
    wire = payload.model_dump(mode="json", exclude_none=True)
    return build(
        ResultParts(status=EnvelopeStatus.ok, findings=findings, payload=wire, next_actions=next_actions)
    )


def _refused(request: GuideRequest, refusal: _Refusal, subject: str) -> Envelope:
    """``refusal`` of ``request``, about ``subject``, whose next action calls the guide again without the argument
    the refusal names."""
    finding = Finding(code=refusal.code, severity=Severity.error, subject=subject, message=refusal.message)
    arguments: dict[str, Any] = request.model_dump(mode="json", exclude_none=True, exclude={refusal.without})
    action = EnvelopeNextAction(tool=FLOW_GUIDE, arguments=arguments, reason=refusal.again, needs_user=False)
    parts = ResultParts(
        status=EnvelopeStatus.refused, findings=[finding], reason=refusal.reason, next_actions=[action]
    )
    return build(parts)


def _unit_refusal(unit: str, named: Sequence[RecordItem]) -> _Refusal:
    """The refusal of ``unit``, which names the items ``named``: none, or more than one. Its reason names the unit,
    or each item it names with its kind (FR-016)."""
    if not named:
        reason = _UNIT_UNKNOWN_REASON.format(unit=_quoted(unit))
        return _Refusal(UNIT_UNKNOWN, _UNIT_UNKNOWN_MESSAGE, reason, "unit", _UNIT_AGAIN)
    items = " and ".join(f"{_KIND_NAMES[item.kind]} {_quoted(item.name)}" for item in named)
    reason = _UNIT_AMBIGUOUS_REASON.format(unit=_quoted(unit), items=items)
    return _Refusal(UNIT_AMBIGUOUS, _UNIT_AMBIGUOUS_MESSAGE, reason, "unit", _UNIT_AGAIN)


def _quoted(value: str) -> str:
    """``value`` as one quoted line, its own quotes and control characters escaped."""
    return json.dumps(value, ensure_ascii=False)


type _Stages = dict[str, dict[str, str]]
"""The guide fragments of each stage of the shipped flow, by stage id and then by role."""
_STAGE_IDS = frozenset(stage.value for stage in Stage)
_FIRST = next(iter(Stage))


def _stages(reader: GuideReader) -> _Stages:
    """The stages of the shipped flow, each with its guide fragments by role: every stage of the record's stage
    enum, once, each with a lead fragment, read through the flow loader (M2.13). Only the contract's shape is
    checked: the guide needs no more of the flow than its fragments."""
    try:
        data = reader.flow()
    except OSError as failure:
        name = errno.errorcode.get(failure.errno or 0, "OSError")
        raise FragmentInvalid(_FLOW_SUBJECT, _FLOW_UNREADABLE.format(errno=name)) from None
    try:
        read = read_stages(SHIPPED_FLOW, data)
    except pydantic.ValidationError:
        read = None
    stages = {stage.id: dict(stage.guides) for stage in read or ()}
    if set(stages) != _STAGE_IDS or any(LEAD not in guides for guides in stages.values()):
        raise FragmentInvalid(_FLOW_SUBJECT, _FLOW_INVALID)
    return stages


def _roles(stages: _Stages) -> set[str]:
    """Every role the flow names: the lead and each role with a fragment at some stage."""
    roles = {LEAD}
    for guides in stages.values():
        roles.update(guides)
    return roles


def _reference(stages: _Stages, stage: Stage | None, role: str) -> str:
    """The fragment ``role`` gets at ``stage``: its own, else the lead's; ``OPEN_PROJECT`` for no stage."""
    if stage is None:
        return OPEN_PROJECT
    guides = stages[stage.value]
    return guides.get(role) or guides[LEAD]


def _render(reader: GuideReader, fragment: str) -> str:
    """The Markdown of ``fragment`` with its made parts filled in (:func:`~benchhand_core.guide.topics.render`)."""
    return render(reader, fragment)


def _goal(lead: str) -> str:
    """The goal of a lead fragment (:func:`~benchhand_core.guide.topics.lead_goal`)."""
    return lead_goal(lead)


def _open_gates(gates: Sequence[GateConcern]) -> list[GateState]:
    """The gates that aren't approved, each once in the order the reader gives them, as the reader gives them."""
    listed: dict[str, GateState] = {}
    for concern in gates:
        if concern.gate.state is not State.approved:
            listed.setdefault(concern.gate.gate, concern.gate)
    return list(listed.values())


def _follow_ups(jobs: Sequence[JobHandle], listed: Sequence[EnvelopeNextAction]) -> list[EnvelopeNextAction]:
    """The ``jobs.status`` call of each running job that ``listed`` doesn't already hold, which never needs the
    user."""
    follow_ups: list[EnvelopeNextAction] = []
    for job in jobs:
        arguments = JobStatusInput(job_id=job.job_id).model_dump(mode="json", exclude_none=True)
        if not any(action.tool == JOB_FOLLOW_UP_TOOL and action.arguments == arguments for action in listed):
            follow_ups.append(
                EnvelopeNextAction(
                    tool=JOB_FOLLOW_UP_TOOL, arguments=arguments, reason=_JOB_FOLLOW_UP, needs_user=False
                )
            )
    return follow_ups
