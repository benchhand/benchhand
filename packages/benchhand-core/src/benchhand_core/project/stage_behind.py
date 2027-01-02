# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A flow stage that is behind the work a call does (bead bhn-i7kb7).

The owner's rc.11 walkthrough found the stage still at ``concept`` through six stages of work, a ``release.prepare``
and an approval request: each ``flow.advance`` rewrites ``benchhand.toml``, and the agent held back from it, thinking
each one needed a restart. A settings edit that changes no provider launch, ``[flow] stage`` among them, is taken at
the next call with no restart (bead bhn-krsec).

:func:`stage_behind` gives the ``project.stage_behind`` warning of a call whose work is the ``target`` stage's while
the project's stage comes before it in the flow, with the next stage to move to. *Before* follows the flow's
transitions, not the order its stages are declared in: ``target`` is reachable from the stage along them, and the
stage isn't reachable back from ``target``, so a stage in a loop with it is never behind it. The next stage is the
first move of a shortest such path, one ``flow.advance`` accepts. The call runs all the same: every flow condition
only warns, and saves, builds and releases run at any stage. A flow that doesn't load, or that has no stage
``target``, gives no warning, as does a stage the flow doesn't list or one no transition leads from to ``target``."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction

from benchhand_core.flow.advisory import project_flow, stage_ids
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.record.finding import warning

__all__ = ["CRITIQUE", "RECONCILE", "RELEASE", "STAGE_BEHIND", "Behind", "stage_behind"]

STAGE_BEHIND = "project.stage_behind"
CRITIQUE = "critique"
RECONCILE = "reconcile"
RELEASE = "release"


@dataclass(frozen=True)
class Behind:
    """The warning, and the ``flow.advance`` next action to the next stage."""

    finding: Finding
    action: EnvelopeNextAction


def stage_behind(folder: Path, stage: str | None, target: str, work: str) -> Behind | None:
    """The warning of a call doing ``work``, the ``target`` stage's, in the project in ``folder`` at ``stage``
    (``[flow] stage``, None for the first); None when the stage isn't behind ``target``."""
    loaded = project_flow(folder)
    if not isinstance(loaded, LoadedFlow):
        return None
    stages = stage_ids(loaded.flow)
    current = stage if stage is not None else (stages[0] if stages else None)
    if current not in stages or target not in stages:
        return None
    path = _path(loaded, current, target)
    if path is None or _path(loaded, target, current) is not None:
        return None
    following, steps = path[0], len(path)
    message = (
        f"The project's stage is {current}, and {work} is the work of {target}, "
        f"{steps} stage{'' if steps == 1 else 's'} on: the flow record is behind the work. "
        "flow.advance rewrites [flow] stage in benchhand.toml, and the server takes it at the next call, with no "
        "restart"
    )
    action = (
        f"Tell the user the stage is behind. Once the work of {current} is done, move on with flow.advance, "
        f"to {following} first, one stage at a time up to {target}"
    )
    finding = warning(
        STAGE_BEHIND, CONFIG_FILE, message, subject=current, pointer="/flow/stage", action=action
    )
    reason = f"The stage is {current}, behind {target}'s work: move it on, to {following} first"
    return Behind(finding, EnvelopeNextAction(tool="flow.advance", reason=reason, needs_user=False))


def _path(loaded: LoadedFlow, source: str, goal: str) -> list[str] | None:
    """The stages of a shortest path of transitions from ``source`` to ``goal``, ``source`` left out, the flow's
    first transition first on a tie; None when none leads there or the two are one stage."""
    if source == goal:
        return None
    edges = [(edge.from_, edge.to) for edge in loaded.flow.transitions or ()]
    came: dict[str, str] = {source: source}
    queue = deque([source])
    while queue and goal not in came:
        here = queue.popleft()
        for end in (end for start, end in edges if start == here and end not in came):
            came[end] = here
            queue.append(end)
    return _unwound(came, source, goal) if goal in came else None


def _unwound(came: dict[str, str], source: str, goal: str) -> list[str]:
    """The path to ``goal`` that ``came``, each stage's predecessor on a shortest path, records, ``source`` left
    out."""
    path = [goal]
    while came[path[-1]] != source:
        path.append(came[path[-1]])
    return path[::-1]
