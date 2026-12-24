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
- An open project: its stage, ``[flow] stage`` in ``benchhand.toml`` or the first stage, and the stage guide's
  first step as the next action, ``env.doctor``, which checks that the build tools are ready. While a write plan of
  the project is interrupted (``write.interrupted``), every benchhand write waits for it, so the next action is
  ``write.replay`` in a direction the replay core's read-only check
  (:func:`~benchhand_core.project.plan.replay_directions`) says may run: ``resume``, the default guidance, else
  ``abort``, with the resume's refusal among the findings. An abort that a stored abort reply fixed finishes what
  the user chose, so it needs no user; one taken because resume is refused, as after ``git switch`` or while
  another file holds a retitled decision's id, goes back on the write, so it needs the user. With neither
  direction possible, the guide names no action and gives both refusals. A named save and a one-path decision write
  are settled by the next open, so neither is a replay. A session whose folder now holds another project or
  worktree than it bound gets no replay action and ``project.stale_open``, by the check ``write.replay`` makes
  (:func:`~benchhand_core.tools.write_replay.stale_binding`).

STUB(M3.8): the advisory flow engine evaluates the transitions out of the stage and gives their ``next`` actions,
the open gates and the checks; until it lands the state holds the stage and that one action. A stage name the
shipped flow doesn't hold reads as the first stage.
Not built yet: the fragments' reads aren't reported to the call's provenance, because the guide files sit in
``benchhand_core``, outside the package root the edge names."""

from __future__ import annotations

from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.flow.guide_schema import GuideRequest
from benchhand_contracts.models.record.common_schema import Stage

from benchhand_core.guide.fragments import GuidePackage, GuideReader
from benchhand_core.guide.service import FlowState, NoProject, guide
from benchhand_core.middleware import CallState, Envelope, ProjectSession, ToolBody
from benchhand_core.project.open import Refused, handle_site, inspect_project
from benchhand_core.project.plan import ABORT, RESULT_RECORDED, RESUME, Directions, replay_directions
from benchhand_core.tools.project_open import needs_user
from benchhand_core.tools.write_replay import stale_binding

__all__ = ["FIRST_ACTION", "OPEN", "REPLAY", "OpenProjectSource", "flow_guide_body"]

OPEN = "project.open"
FIRST_ACTION = "env.doctor"
REPLAY = "write.replay"
_FIRST_STAGE = next(iter(Stage))
_UNBOUND_REASON = "no project is open in this session; open the project's folder, or create a project in one"
_OPEN_REASON = "open this session's project folder"
_FIRST_REASON = "check that the environment is ready before any build, the stage guide's first step"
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


def _open(arguments: dict[str, object], reason: str, *, needs_user: bool) -> EnvelopeNextAction:
    return EnvelopeNextAction(tool=OPEN, arguments=arguments, reason=reason, needs_user=needs_user)


def _stage(name: str | None) -> Stage:
    try:
        return Stage(name) if name is not None else _FIRST_STAGE
    except ValueError:
        return _FIRST_STAGE


class OpenProjectSource:
    """The flow's state of the session's project, read once per call and writing nothing. After a read, ``refused``
    is the bound folder when it didn't open, else None."""

    def __init__(self, session: ProjectSession) -> None:
        self._session = session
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
        site = handle_site(opened)
        directions = None if isinstance(site, Finding) else replay_directions(site)
        if directions is None:
            first = EnvelopeNextAction(
                tool=FIRST_ACTION, arguments={}, reason=_FIRST_REASON, needs_user=False
            )
            return FlowState(stage=_stage(opened.stage), next_actions=[first])
        if (stale := stale_binding(opened, binding.project)) is not None:
            # write.replay refuses by the same check before anything moves: the plan isn't this session's to finish.
            return FlowState(stage=_stage(opened.stage), next_actions=[], findings=[stale])
        actions, findings = _replay_guidance(directions)
        return FlowState(stage=_stage(opened.stage), next_actions=actions, findings=findings)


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


def flow_guide_body(session: ProjectSession) -> ToolBody:
    """The body of ``flow.guide`` over the session's project binding ``session``."""

    def body(call: CallState) -> Envelope:
        request = call.input
        if not isinstance(request, GuideRequest):
            raise TypeError("flow.guide runs only on its validated arguments")
        reader = GuideReader(GuidePackage.shipped(), lambda _read: None)
        source = OpenProjectSource(session)
        envelope = guide(request, source, reader)
        if source.refused is not None:
            call.refused_folder = source.refused
        return envelope

    return body
