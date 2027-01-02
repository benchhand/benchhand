# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``record.write_exploration`` tool body (proposal "Exploration history on the Design page", 2026-12-24, §1;
bead bhn-bn3w.9.28, M6.10b) [C-17].

It creates an exploration (:func:`~benchhand_core.project.exploration_write.create_exploration`), adds a round to it
(:func:`~benchhand_core.project.exploration_write.add_round`) or updates its latest round
(:func:`~benchhand_core.project.exploration_write.update_round`), and returns the file it wrote with every file of
the call. A retry with the same ``op_id`` of a write that completed returns its first reply; a refusal stores none,
so its retry is judged again. A refusal of the arguments or of the files on
disk is ``refused`` with its findings; a held lock, a record benchhand can't read, or a call with no project is an
``error``. Nothing is written by either."""

from __future__ import annotations

import datetime
from collections.abc import Callable

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.record.write_exploration_schema import (
    RecordWriteExplorationAction as Action,
)
from benchhand_contracts.models.record.write_exploration_schema import (
    RecordWriteExplorationArguments as Arguments,
)
from benchhand_contracts.models.record.write_exploration_schema import (
    RecordWriteExplorationRound as Round,
)

from benchhand_core.middleware import CallState, Envelope, ProjectSession, ToolBody
from benchhand_core.project.decision_write import DecisionSite, Written
from benchhand_core.project.exploration_write import (
    NewExploration,
    NewRound,
    RoundChange,
    add_round,
    create_exploration,
    update_round,
)
from benchhand_core.tools.op_ids import op_id_of
from benchhand_core.tools.record_write_decision import answer, decision_site

__all__ = ["TOOL", "record_write_exploration_body"]

TOOL = "record.write_exploration"
_SAVE_REASON = (
    "ask the user whether to save a version now, so the Design page can show this round's concepts and sketches: it "
    "reads saved versions, never the folder, and a saved version is a tag that stays, so save only on their yes; "
    "pass a new op_id"
)
_SERVE_REASON = (
    "start the viewer, or find it running, and give the user the URL it returns: the Design page lists the round's "
    "concepts and sketches side by side once a saved version holds the round"
)
_AGAIN = (
    "Call again once the finding is resolved: change the arguments, or read the exploration's files again"
)


def _round(arguments: Arguments) -> Round:
    if arguments.round is None or arguments.exploration is None:
        raise TypeError("a round write has the exploration and round its contract requires")
    return arguments.round


def _write(site: DecisionSite, arguments: Arguments, today: datetime.date) -> Written:
    if arguments.action is Action.create:
        if arguments.title is None:
            raise TypeError("a new exploration has the title its contract requires")
        new = NewExploration(op_id_of(arguments), arguments.title, arguments.question, arguments.scale)
        return create_exploration(site, new)
    content = _round(arguments)
    exploration = arguments.exploration or ""
    sketches = arguments.sketches or ()
    if arguments.action is Action.add_round:
        fates = arguments.fates or ()
        return add_round(site, NewRound(op_id_of(arguments), exploration, content, today, fates, sketches))
    if arguments.number is None or arguments.sha256 is None:
        raise TypeError("a round update has the number and sha256 its contract requires")
    change = RoundChange(
        op_id_of(arguments), exploration, arguments.number, arguments.sha256, content, sketches
    )
    return update_round(site, change)


def record_write_exploration_body(
    session: ProjectSession | None = None, today: Callable[[], datetime.date] = datetime.date.today
) -> ToolBody:
    """The body of ``record.write_exploration``, dating a new round with the day ``today`` gives; a session's folder
    that holds another project or worktree than ``session`` bound is ``project.stale_open``."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, Arguments):
            raise TypeError("record.write_exploration runs only on its validated arguments")
        site = decision_site(call.context.project_root, session)
        if not isinstance(site, DecisionSite):
            return answer(Written(None, (site,)), TOOL, _AGAIN)
        return answer(_write(site, arguments, today()), TOOL, _AGAIN, _shown(arguments))

    return body


def _shown(arguments: Arguments) -> list[EnvelopeNextAction]:
    """The calls that show a round written to the user as sketches on the Design page: ``version.save``, which needs
    the user's yes because it publishes a tag that stays, then ``serve.start``, whose URL the user gets (bead
    bhn-jas5j). Neither builds geometry, so the round has no 3D view. A new exploration has no concepts to show
    yet."""
    if arguments.action is Action.create:
        return []
    message = f"Concept round of {arguments.exploration}"
    return [
        EnvelopeNextAction(
            tool="version.save", arguments={"message": message}, reason=_SAVE_REASON, needs_user=True
        ),
        EnvelopeNextAction(tool="serve.start", arguments={}, reason=_SERVE_REASON, needs_user=False),
    ]
