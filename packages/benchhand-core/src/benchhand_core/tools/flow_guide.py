# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``flow.guide`` tool body (spec 008, FR-014 to FR-020; design-v8.7 §5 Flow graph; bead bhn-yxm1r.6): the guide
service over the session's project.

The flow's state comes from :class:`OpenProjectSource`, which reads the session's binding and the bound folder,
writing nothing (:func:`~benchhand_core.project.open.inspect_project`):

- No project bound, or a bound folder that doesn't open as it stands: the open-project guide, whose next action is
  ``project.open``: with no arguments when no project is bound, else the call that goes on from the folder's
  refusal, or a plain open of the bound project. Neither names the bound folder: ``project.open`` with no
  ``folder`` opens the bound one, so one tree gives one guide wherever it sits. The refused folder is the call's
  ``refused_folder``, so its audit entry and chain log go to the user state directory, never into that folder, as
  ``project.open``'s do.
- An open project: its stage, ``[flow] stage`` in ``benchhand.toml`` or the first stage, the stage guide's first
  step as the next action, ``env.doctor``, which checks that the build tools are ready, and the advisory flow
  engine's evaluation of the transitions out of the stage (:mod:`~benchhand_core.flow.advisory`; M3.8): each
  condition's result, a ``flow.condition_unmet`` warning for each one that fails or is unknown, the next action of
  each such condition whose ``next`` names a tool the guide can give as an action, and the fidelity the ``fidelity``
  list gives the stage. A flow.toml that doesn't load gives its findings as warnings and no conditions. Nothing
  here refuses anything for a condition. The conditions are those of the stage the project's own flow is at, as
  ``flow.advance`` reads it; only the guide fragment of a stage name the shipped flow doesn't hold is the first
  shipped stage's, and the payload's ``flow_stage`` names the project's stage then, so a request for a shipped
  stage gets reference guidance.
- An open project with an interrupted write plan (``write.interrupted``): every benchhand write waits for it, so this
  advice takes the place of the advisory engine's, and the next action is ``write.replay`` in a direction the replay
  core's read-only check (:func:`~benchhand_core.project.plan.replay_directions`) says may run: ``resume``, the
  default guidance, else ``abort``, with the resume's refusal among the findings. An abort that a stored abort reply
  fixed finishes what the user chose, so it needs no user; one taken because resume is refused, as after ``git
  switch`` or while another file holds a retitled decision's id, goes back on the write, so it needs the user. With
  neither direction possible, the guide names no action and gives both refusals. A named save and a one-path
  decision write are settled by the next open, so neither is a replay.
- A session whose folder now holds another project or worktree than it bound: ``project.stale_open``, with no
  condition and no next action, by the check ``write.replay`` makes
  (:func:`~benchhand_core.tools.write_replay.stale_binding`), checked before any fact is read.

Not built yet: the fragments' reads aren't reported to the call's provenance, because the guide files sit in
``benchhand_core``, outside the package root the edge names."""

from __future__ import annotations

import dataclasses
import functools
import re
from collections.abc import Collection
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.flow.guide_schema import Fidelity, GuideRequest
from benchhand_contracts.models.record.common_schema import Stage

from benchhand_core.flow.advisory import BuildChecks, Condition, conditions, read_facts
from benchhand_core.guide.fragments import FragmentInvalid, GuidePackage, GuideReader
from benchhand_core.guide.generated import off_action
from benchhand_core.guide.service import FlowState, NoProject, guide
from benchhand_core.middleware import CallState, Envelope, ProjectSession, ToolBody
from benchhand_core.middleware.registry import ServedTools, served_tools
from benchhand_core.project.open import Opened, Refused, handle_site, inspect_project
from benchhand_core.project.plan import ABORT, RESULT_RECORDED, RESUME, Directions, replay_directions
from benchhand_core.project.stage_record import edited_stage
from benchhand_core.tools.project_open import needs_user
from benchhand_core.tools.write_replay import stale_binding

__all__ = ["FIRST_ACTION", "OPEN", "REPLAY", "SERVE", "OpenProjectSource", "flow_guide_body"]

OPEN = "project.open"
FIRST_ACTION = "env.doctor"
REPLAY = "write.replay"
_FIRST_STAGE = next(iter(Stage))
_UNBOUND_REASON = "no project is open in this session; open the project's folder, or create a project in one"
_OPEN_REASON = "open this session's project folder"
_FIRST_REASON = "check that the environment is ready before any build, the stage guide's first step"
SERVE = "serve.start"
_PREVIEW_STAGE = Stage.concept.value
_PREVIEW_REASON = (
    "start the viewer and give the user the URL it returns: its Design page shows each saved round's concepts and "
    "sketches side by side, and its 3D view shows a built version"
)
_REPLAY_REASON = (
    "a write plan of this project was interrupted, and no benchhand write runs until it is finished; resume reaches "
    "its target, and abort, only when the user asked to go back or a resume is refused, goes back"
)
_RESUME_ONLY_REASON = (
    "a write plan of this project was interrupted after it stored its resume, and no benchhand write runs until it "
    "is finished; only resume finishes it"
)
_RECORDED_REASON = (
    "a write plan of this project was interrupted after it stored its abort, and no benchhand write runs until it is "
    "finished; only abort finishes it"
)
_ABORT_REASON = (
    "a write plan of this project was interrupted, and no benchhand write runs until it is finished; resume is "
    "refused, as the findings say, so ask the user whether to clear that and resume, or abort, which goes back"
)
_TOOL = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+(?=\(|$)")
"""A tool's name at the start of a condition's ``next``, such as ``record.edit`` of ``record.edit(requirements.toml)``."""


def _open(arguments: dict[str, object], reason: str, *, needs_user: bool) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=OPEN, arguments=arguments, reason=reason, needs_user=needs_user)


def _stage(name: str | None) -> Stage:
    try:
        return Stage(name) if name is not None else _FIRST_STAGE
    except ValueError:
        return _FIRST_STAGE


def _own(name: str | None) -> str | None:
    """``name``, a stage of the project's flow, when the shipped flow holds no stage of that id; None otherwise."""
    return None if name is None or _stage(name).value == name else name


class OpenProjectSource:
    """The flow's state of the session's project, read once per call and writing nothing. After a read, ``refused``
    is the bound folder when it didn't open, else None. ``builds`` reads the newest version's build; None leaves
    ``build`` unknown. ``served`` is the tools the run serves, the only ones a next action may name, and those a flag
    the run has off leaves out, whose conditions say how to turn them on."""

    def __init__(self, session: ProjectSession, builds: BuildChecks | None, served: ServedTools) -> None:
        self._session = session
        self._builds = builds
        self._served = served
        self.refused: Path | None = None

    def read(self) -> FlowState | NoProject:
        binding = self._session.binding()
        if binding is None:
            return NoProject(next_actions=[_open({}, _UNBOUND_REASON, needs_user=True)])
        opened = inspect_project(binding.root)
        if isinstance(opened, Refused):
            self.refused = binding.root
            # The refusal's folder is the bound one, which project.open opens when it names none.
            arguments = {
                key: value for key, value in (opened.next_arguments or {}).items() if key != "folder"
            }
            reason = opened.finding.message if opened.next_arguments is not None else _OPEN_REASON
            return NoProject(next_actions=[_open(arguments, reason, needs_user=needs_user(arguments))])
        stage = _stage(opened.stage)
        if (stale := stale_binding(opened, binding.project)) is not None:
            # The folder holds another project or worktree than the session bound: none of its facts is this
            # session's to credit, and write.replay refuses by the same check before anything moves.
            return FlowState(stage=stage, flow_stage=_own(opened.stage), next_actions=[], findings=[stale])
        site = handle_site(opened)
        directions = None if isinstance(site, Finding) else replay_directions(site)
        if directions is None:
            return _advised(opened, self._builds, self._served)
        actions, findings = _replay_guidance(directions)
        return FlowState(stage=stage, flow_stage=_own(opened.stage), next_actions=actions, findings=findings)


def _advised(opened: Opened, builds: BuildChecks | None, served: ServedTools) -> FlowState:
    """The state of the open project, with the advisory engine's conditions out of its stage. The conditions are
    those of the stage the project's own flow is at, ``[flow] stage`` or that flow's first stage, as
    ``flow.advance`` reads it; only the guide fragment falls back to the first shipped stage, for a stage the
    shipped flow doesn't hold. A condition whose next action is a tool a flag the run has off leaves out says so, and
    how to turn it on, in its ``next`` and its warning's action (bead bhn-nipd6)."""
    first = EnvelopeNextAction(tool=FIRST_ACTION, arguments={}, reason=_FIRST_REASON, needs_user=False)
    facts = read_facts(opened.folder, opened.project_id, opened.project_path, opened.stage, builds)
    if isinstance(facts, list):
        warnings = [finding.model_copy(update={"severity": Severity.warning}) for finding in facts]
        return FlowState(
            stage=_stage(opened.stage), flow_stage=_own(opened.stage), next_actions=[first], findings=warnings
        )
    evaluated = [
        dataclasses.replace(each, next=off_action(served.off, each.next)) for each in conditions(facts)
    ]
    unmet = [finding for each in evaluated if (finding := each.finding()) is not None]
    edited = edited_stage(opened.folder, facts.stage)
    # At the concept stage the user compares the variants as sketches on the Design page, so the viewer starts with the
    # stage (bhn-jas5j).
    preview = [_preview()] if facts.stage == _PREVIEW_STAGE else []
    return FlowState(
        stage=_stage(facts.stage),
        flow_stage=_own(facts.stage),
        next_actions=[first, *preview, *_condition_actions(evaluated, served.served)],
        findings=[*([] if edited is None else [edited]), *unmet, *facts.limitations],
        conditions=[each.model() for each in evaluated],
        fidelity=None if facts.fidelity is None else Fidelity(facts.fidelity),
        phase=facts.phase,
        transitions=facts.targets,
    )


def _preview() -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=SERVE, arguments={}, reason=_PREVIEW_REASON, needs_user=False)


def _condition_actions(evaluated: list[Condition], served: Collection[str]) -> list[EnvelopeNextAction]:
    """A next action for each condition that fails or is unknown and whose ``next`` starts with the name of a tool
    the guide can give as an action, such as ``record.edit(requirements.toml)``, each tool once, in flow order.
    Any other ``next``, such as a name a project's own flow.toml made up, stays the warning's action text only."""
    actions: dict[str, EnvelopeNextAction] = {}
    for each in evaluated:
        tool = _TOOL.match(each.next)
        if each.finding() is None or tool is None or tool[0] in actions or not _renderable(tool[0], served):
            continue
        actions[tool[0]] = EnvelopeNextAction(
            tool=tool[0], arguments={}, reason=each.message, needs_user=False
        )
    return list(actions.values())


def _renderable(tool: str, served: Collection[str]) -> bool:
    """Whether the guide can give ``tool`` as a next action: the run serves it (``served``, as
    :func:`~benchhand_core.middleware.registry.served_tool_names` gives them), and the tool notes hold its note,
    which the guide lists with every next action's tool."""
    return tool in served and _has_note(tool)


@functools.lru_cache(maxsize=256)
def _has_note(tool: str) -> bool:
    try:
        GuideReader(GuidePackage.shipped(), lambda _read: None, ()).tool_note(tool)
    except FragmentInvalid:
        return False
    return True


def _replay_guidance(directions: Directions) -> tuple[list[EnvelopeNextAction], list[Finding]]:
    """The ``write.replay`` call of an interrupted plan, in the first direction that may run, and the resume's
    refusal, with the abort's too when neither may run. A reason names a direction only when it may run, and the
    core's refusals name abort only when no stored resume rules it out."""
    possible = directions.possible
    refused = directions.refused
    findings = list(refused.values()) if RESUME in refused else []
    if RESUME in possible:
        reason = _REPLAY_REASON if ABORT in possible else _RESUME_ONLY_REASON
        return [_replay(RESUME, reason, needs_user=False)], findings
    if ABORT in possible:
        recorded = refused[RESUME].code == RESULT_RECORDED
        reason = _RECORDED_REASON if recorded else _ABORT_REASON
        return [_replay(ABORT, reason, needs_user=not recorded)], findings
    return [], findings


def _replay(direction: str, reason: str, *, needs_user: bool) -> EnvelopeNextAction:
    return EnvelopeNextAction(
        tool=REPLAY, arguments={"direction": direction}, reason=reason, needs_user=needs_user
    )


def flow_guide_body(session: ProjectSession, builds: BuildChecks | None = None) -> ToolBody:
    """The body of ``flow.guide`` over the session's project binding ``session``, reading the newest version's
    build with ``builds``."""

    def body(call: CallState) -> Envelope:
        request = call.input
        if not isinstance(request, GuideRequest):
            raise TypeError("flow.guide runs only on its validated arguments")
        served = served_tools(call.facts.enabled_flags)
        reader = GuideReader(GuidePackage.shipped(), lambda _read: None, served.served, served.off)
        source = OpenProjectSource(session, builds, served)
        envelope = guide(request, source, reader)
        if source.refused is not None:
            call.refused_folder = source.refused
        return envelope

    return body
