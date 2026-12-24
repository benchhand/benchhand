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
  ``write.replay`` with direction ``resume`` instead, the default guidance; abort is the user's choice.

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
from benchhand_core.project.open import Opened, Refused, handle_site, inspect_project
from benchhand_core.project.plan import INTERRUPTED, interrupted
from benchhand_core.tools.project_open import needs_user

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
        return FlowState(stage=_stage(opened.stage), next_actions=[_next_action(opened)])


def _next_action(opened: Opened) -> EnvelopeNextAction:
    """``write.replay`` with ``resume`` while a write plan of the project is interrupted, else the first step."""
    site = handle_site(opened)
    pending = None if isinstance(site, Finding) else interrupted(site)
    if pending is not None and pending.code == INTERRUPTED:
        return EnvelopeNextAction(
            tool=REPLAY, arguments={"direction": "resume"}, reason=_REPLAY_REASON, needs_user=False
        )
    return EnvelopeNextAction(tool=FIRST_ACTION, arguments={}, reason=_FIRST_REASON, needs_user=False)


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
