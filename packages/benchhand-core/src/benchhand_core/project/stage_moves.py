# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow's two moves (design-v8.7 §5 Flow graph; O3; M3.8; bead bhn-ni4ib.38): ``flow.advance`` and
``flow.loop_back``. Both run under the project's store lock, once a one-path write a kill left is settled and a
pending save is settled, as every mutator settles them, and both refuse while ``<W>/intent`` exists. Both refuse a
handle whose folder is another worktree's now (``project.stale_open``), and a ``benchhand.toml`` the move would push
past its cap (``record.too_large``), before anything is written.

- :func:`advance` moves ``[flow] stage`` in ``benchhand.toml`` along a transition out of the current stage,
  whatever its conditions say. It evaluates the transition's conditions before the move and returns each one, with
  a ``flow.condition_unmet`` warning for each that fails or is unknown. The one refusal is ``flow.no_transition``,
  a ``to`` that no transition out of the current stage names. The write is a one-path write of ``benchhand.toml``
  from the bytes this call read, so an editor save in between is ``write.conflict`` and its bytes stay. Its reply,
  the stage-begun warning of a start the stage record couldn't hold included, is in the write's ``plan.json`` and
  stored under its ``op_id`` before the plan goes; a kill between the install and that store leaves the plan, whose
  recovery stores the reply (beads bhn-sfrdp, bhn-8p0z5) once the write's own records prove the install; an editor's
  save of the same bytes proves nothing, and an install a kill hid is ``flow.outcome_unknown`` on a retry. A retry of
  that ``op_id`` returns it before anything else
  is read.
- :func:`loop_back` moves ``[flow] stage`` to any earlier stage and evaluates no condition. A blank reason is
  ``flow.reason_missing`` and a stage that isn't earlier ``flow.not_earlier``. It adds a ``proposed`` decision,
  titled for the move, with ``affects = ["flow"]`` and a body that names both stages and the reason, and it moves
  the stage, in one write plan run as a decision retitle is: draft D, T a draft of D's tree with both files
  changed, the intent ``flow.loop_back``, the paths (the decision first, then ``benchhand.toml``), the result, and
  ``<W>/head`` moved from D to T. ``--resume`` and ``--abort`` finish a killed one. A retry of its ``op_id``
  returns the stored reply, the decision and the stage included, before anything else is read.

Each move records the stage it begins to set in ``.benchhand/flow-stage.json`` before it writes ``benchhand.toml``,
and the stage it set once it wrote it (:mod:`~benchhand_core.project.stage_record`), so a stage edited by hand later
is told from it and from a move a crash stopped (bead bhn-b6st8). A move's start keeps the stage the record names
when the current stage is an edit by hand, every refusal of the advance's own records comes before anything is
written, and a refused move puts the record back byte for byte, so a refused move changes no file and never records
a hand edit as a move's (PR #1867 review r1). A replay
of a finished loop back, which wrote nothing, records nothing (PR #1810 review r1).

A move that wrote ``benchhand.toml`` tells ``written`` the folder and the write while it still holds the store lock,
as ``project.open`` tells its own, so a server's provider host that read the file takes the moves' bytes in the
order they were written and its providers' calls in the same session aren't refused as changed settings (bead
bhn-l33a3)."""

from __future__ import annotations

import datetime
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import Any

import pygit2
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_contracts.models.store.result_schema import (
    AdvanceReply,
    Kind,
    PlanReply,
    ResultRecord,
    UndeterminedAdvanceReply,
)

from benchhand_core.flow.advisory import (
    BuildChecks,
    Condition,
    FlowFacts,
    conditions,
    read_facts,
    transition_to,
)
from benchhand_core.flow.findings import NO_TRANSITION, NOT_EARLIER, OUTCOME_UNKNOWN, REASON_MISSING
from benchhand_core.project.decision_links import slug_words
from benchhand_core.project.decision_rename import draft_with_steps
from benchhand_core.project.decision_write import (
    NUMBERS_EXHAUSTED,
    RECORD_INVALID,
    DecisionSite,
    bounded,
    decision_recovery,
    locked,
    reply_too_large,
    result_record,
)
from benchhand_core.project.decisions import (
    MAX_NUMBER,
    PROPOSED,
    decision_file,
    decision_id,
    decision_names,
    named,
    next_number,
    render,
)
from benchhand_core.project.drafts import take_draft_held
from benchhand_core.project.edit import set_key
from benchhand_core.project.load import DECISIONS_DIR, parse_decision
from benchhand_core.project.onepath import (
    OnePathWrite,
    conflict,
    plan_too_large,
    recover_one_path_writes,
    sha256_of,
    write_one_path,
)
from benchhand_core.project.open import SettingsWrite, SettingsWritten, recheck_handle
from benchhand_core.project.pending_save import SYNC_FAILED, settle_pending
from benchhand_core.project.plan import Plan, PlanStep, Replayed, begin_held, interrupted
from benchhand_core.project.plan import stored_reply as finished_reply
from benchhand_core.project.plan_records import read_result, write_result
from benchhand_core.project.read import TOML_CAP_BYTES, read_bytes, too_large_finding
from benchhand_core.project.refs import RefSyncError
from benchhand_core.project.restore import process_umask
from benchhand_core.project.settings import CONFIG_FILE
from benchhand_core.project.slots import PathOutsideError, observe_below, path_outside
from benchhand_core.project.stage_record import (
    Held,
    begin_move,
    held_record,
    most_unrecorded,
    put_back,
    record_stage,
)
from benchhand_core.record.finding import error
from benchhand_core.storage.lock import StorageBusyError

__all__ = ["Moved", "advance", "loop_back"]

_STAGE_KEYS: Sequence[str] = ("flow", "stage")
_ADDED_MODE = 0o644
_NO_TRANSITION = (
    "no transition out of the current stage leads there, so the stage didn't move; the transitions of flow.guide "
    "are the stages flow.advance may move to"
)
_REASON_MISSING = "a loop back records why it goes back: give a reason that isn't blank"
_NOT_EARLIER = (
    "a loop back goes to a stage earlier in the flow than the current one, so the stage didn't move"
)
_NO_NUMBER = "decisions/ holds DR-999, so the loop back has no number left for its decision"
_TITLE_STAGE = 200
"""The most characters of a stage id the loop back's decision title names: two, with the words around them, stay
within the title's 500 (``contracts/project/decision.tsp``)."""
_NOT_A_DECISION = "the loop back's decision isn't one the record loader reads, so nothing was written"
_NOT_A_TABLE = "benchhand.toml's [flow] isn't a table, so its stage can't be read"
_NOT_A_PLAN = "the stored reply of this op_id is no loop back's; name a new op_id"
_NOT_AN_ADVANCE = "the stored reply of this op_id is no advance's; name a new op_id"
_OUTCOME_UNKNOWN = (
    "a kill hid whether this op_id's flow.advance installed its stage in benchhand.toml, which an editor saved over "
    "since, so it isn't run again; the bytes it wrote are kept under .benchhand/recovered/, which recovered.list "
    "names. Check [flow] stage, then move it with a new op_id"
)
_UNSYNCED = (
    "a ref of the loop back couldn't be synced to disk, so it reports no result yet; a retry syncs it again"
)


@dataclass(frozen=True)
class Moved:
    """A move's outcome: the payload, with its warnings, or None with the findings that refused it. ``written`` is
    the move's own write of ``benchhand.toml``, from the bytes it read to the ones it installed, for a move that made
    one in this call; None for a refusal, an abort and a retry that returned the stored reply (bead bhn-l33a3)."""

    payload: dict[str, Any] | None
    findings: tuple[Finding, ...] = ()
    written: SettingsWrite | None = None


def _refused(*findings: Finding) -> Moved:
    return Moved(None, tuple(findings))


def _settled(call: DecisionSite, run: Callable[[], Moved], written: SettingsWritten | None = None) -> Moved:
    """``run`` under the project's store lock, once a one-path write a kill left and a pending save are settled;
    the settlement's warnings come first. A held lock, a folder that is a link and a ref that can't be synced are
    refused with nothing written, and so is a handle whose folder became another worktree's while the call waited
    for the lock (:func:`~benchhand_core.project.open.recheck_handle`, as ``write.replay`` checks it), before any
    recovery reads that worktree. A move that wrote ``benchhand.toml`` tells ``written`` before the lock is let go."""
    try:
        with locked(call):
            if (stale := recheck_handle(call.opened)) is not None:
                return _refused(stale)
            recovered = recover_one_path_writes(call.folder, completion=decision_recovery(call.site))
            if isinstance(recovered, Finding):
                return _refused(recovered)
            settled = settle_pending(call.site)
            if isinstance(settled, Finding):
                return _refused(settled)
            moved = _recorded(call, run())
            if moved.written is not None and written is not None:
                written(call.opened.folder, moved.written)
    except StorageBusyError as busy:
        return _refused(busy.finding())
    except PathOutsideError as outside:
        return _refused(path_outside(outside.path))
    except RefSyncError as failed:
        return _refused(error(SYNC_FAILED, CONFIG_FILE, _UNSYNCED, subject=failed.ref))
    pending = (*recovered, *settled)
    return replace(moved, findings=(*pending, *moved.findings)) if pending else moved


def _recorded(call: DecisionSite, moved: Moved) -> Moved:
    """``moved``, with the stage it set recorded as the last move's, under the store lock still held, so a later
    edit of ``[flow] stage`` by hand is told from it (bead bhn-b6st8). Only a move that wrote ``benchhand.toml`` in
    this call records: a refusal, an abort and a replay of a stored reply set no stage now, and a replay's stage may
    be one a later move has left."""
    stage = None if moved.payload is None else moved.payload.get("stage")
    if moved.written is None or not isinstance(stage, str):
        return moved
    return _noted(moved, record_stage(call.folder, stage))


def _noted(moved: Moved, unrecorded: Finding | None) -> Moved:
    return moved if unrecorded is None else replace(moved, findings=(*moved.findings, unrecorded))


def _undone(call: DecisionSite, held: Held, current: str, moved: Moved) -> Moved:
    """``moved``, a move that set no stage, with the stage record put back as ``held`` found it before the move
    began, so a refused move changes no file and a stage set by hand stays named (PR #1867 review r1)."""
    return _noted(moved, put_back(call.folder, held, current))


@dataclass(frozen=True)
class _Settings:
    """``benchhand.toml`` as this call read it: its bytes, its text and ``[flow] stage``, None for none."""

    data: bytes
    text: str
    stage: str | None


def _settings(call: DecisionSite) -> _Settings | Finding:
    read = read_bytes(call.folder, CONFIG_FILE)
    if not isinstance(read, bytes):
        return read.finding
    try:
        text = read.decode("utf-8")
        document = tomllib.loads(text)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        return conflict(CONFIG_FILE, ())  # it changed since the open judged it: an editor is at work
    flow = document.get("flow", {})
    if not isinstance(flow, dict):
        return error(RECORD_INVALID, CONFIG_FILE, _NOT_A_TABLE, pointer="/flow")
    stage = flow.get("stage")
    if stage is not None and not isinstance(stage, str):
        return conflict(CONFIG_FILE, ())  # the open judged a stage that is a name: an editor changed it since
    return _Settings(read, text, stage)


def _facts(call: DecisionSite, settings: _Settings, builds: BuildChecks | None = None) -> FlowFacts | Finding:
    opened = call.opened
    facts = read_facts(call.folder, opened.project_id, opened.project_path, settings.stage, builds)
    return facts[0] if isinstance(facts, list) else facts


def _goal(settings: _Settings, stage: str) -> bytes | Finding:
    """``benchhand.toml`` with ``[flow] stage`` set to ``stage``; ``record.too_large`` when those bytes are past the
    cap every reader of the file reads, checked before any write starts, so no move leaves a file the project can't
    be opened from."""
    goal = set_key(CONFIG_FILE, settings.text, _STAGE_KEYS, stage)
    if isinstance(goal, Finding):
        return goal
    data = goal.encode()
    return too_large_finding(CONFIG_FILE) if len(data) > TOML_CAP_BYTES else data


def _blocked(call: DecisionSite) -> Finding | None:
    pending = interrupted(call.site)
    return None if pending is None else pending.model_copy(update={"severity": Severity.error})


# --- flow.advance -----------------------------------------------------------------------------------------------


def advance(
    call: DecisionSite,
    op_id: str,
    to: str,
    builds: BuildChecks | None = None,
    written: SettingsWritten | None = None,
) -> Moved:
    """Move the stage of the project ``call`` names to ``to``, along a transition out of the current stage. The
    reply's conditions read the newest version's build with ``builds``; None leaves ``build`` unknown. The write is
    told to ``written``. A retry of an ``op_id`` whose advance finished returns its stored reply before the current
    stage is read, so it is never ``flow.no_transition`` for the move it already made (bead bhn-9rd01)."""
    return _settled(call, lambda: _advanced(call, op_id) or _advance(call, op_id, to, builds), written)


def _advanced(call: DecisionSite, op_id: str) -> Moved | None:
    """The stored reply of ``op_id``'s advance, read before anything else; another operation's result is refused,
    and None means there is none."""
    stored = read_result(call.site, op_id)
    if stored is None:
        return None
    if isinstance(stored, Finding):
        return _refused(stored)
    reply = stored.reply
    if stored.kind is Kind.flow and isinstance(reply, UndeterminedAdvanceReply):
        return _refused(_outcome_unknown(reply))
    if stored.kind is not Kind.flow or not isinstance(reply, AdvanceReply):
        return _refused(error(RECORD_INVALID, CONFIG_FILE, _NOT_AN_ADVANCE))
    payload = reply.model_dump(mode="json", by_alias=True, exclude={"warnings"}, exclude_none=True)
    warnings = (each.model_dump(mode="json", by_alias=True, exclude_none=True) for each in reply.warnings)
    return Moved(payload, tuple(Finding.model_validate(each) for each in warnings))


def _advance(call: DecisionSite, op_id: str, to: str, builds: BuildChecks | None) -> Moved:
    if (blocked := _blocked(call)) is not None:
        return _refused(blocked)
    settings = _settings(call)
    if isinstance(settings, Finding):
        return _refused(settings)
    facts = _facts(call, settings, builds)
    if isinstance(facts, Finding):
        return _refused(facts)
    if transition_to(facts.flow.flow, facts.stage, to) is None:
        return _refused(error(NO_TRANSITION, CONFIG_FILE, _NO_TRANSITION, subject=to, pointer="/flow/stage"))
    evaluated = conditions(facts, to=to)
    goal = _goal(settings, to)
    if isinstance(goal, Finding):
        return _refused(goal)
    move = _Move(facts.stage, to, tuple(evaluated), tuple(f for each in evaluated if (f := each.finding())))
    return _begin(call, op_id, settings, goal, move)


@dataclass(frozen=True)
class _Move:
    """An advance from ``current`` to ``to``: the transition's evaluated conditions and the warnings of those unmet."""

    current: str
    to: str
    evaluated: tuple[Condition, ...]
    unmet: tuple[Finding, ...]

    def reply(self, begun: Sequence[Finding] = ()) -> AdvanceReply:
        return AdvanceReply.model_validate(
            {
                "from": self.current,
                "stage": self.to,
                "conditions": [each.model() for each in self.evaluated],
                "warnings": [*self.unmet, *begun],
            }
        )


def _outcome_unknown(reply: UndeterminedAdvanceReply) -> Finding:
    """``flow.outcome_unknown``: a kill hid whether the advance installed its stage, so its ``op_id`` is never run
    again (PR #1867 review r1)."""
    return error(
        OUTCOME_UNKNOWN, CONFIG_FILE, _OUTCOME_UNKNOWN, subject=reply.stage[:200], pointer="/flow/stage"
    )


def _begin(call: DecisionSite, op_id: str, settings: _Settings, goal: bytes, move: _Move) -> Moved:
    """Every refusal the move's records can give comes before anything is written (PR #1867 review r1): a plan or a
    result past the cap the next open reads, judged with the longest warning a start the stage record couldn't hold
    adds to the reply (:func:`~benchhand_core.project.stage_record.most_unrecorded`). Only then is the start recorded,
    and the reply carries the warning it gave, if any. A write the one-path write refuses puts the record back."""
    bound = _write(call, op_id, settings, goal, move.reply((most_unrecorded(),)))
    if (large := _too_large(op_id, bound)) is not None:
        return _refused(large)
    held = held_record(call.folder)
    unrecorded = begin_move(call.folder, held, move.current, move.to)
    begun = () if unrecorded is None else (unrecorded,)
    reply = move.reply(begun)
    result = write_one_path(call.folder, _write(call, op_id, settings, goal, reply))
    if not result.written:
        refusal = _refused(*(result.findings or (conflict(CONFIG_FILE, ()),)))
        return _undone(call, held, move.current, refusal)
    payload = reply.model_dump(mode="json", by_alias=True, exclude={"warnings"}, exclude_none=True)
    findings = (*move.unmet, *result.findings, *begun)
    return Moved(payload, findings, SettingsWrite(sha256_of(settings.data), sha256_of(goal)))


def _write(
    call: DecisionSite, op_id: str, settings: _Settings, goal: bytes, reply: AdvanceReply
) -> OnePathWrite:
    """The one-path write of ``benchhand.toml`` with ``reply`` in its plan, whose ``finish`` stores the reply as the
    result of ``op_id`` (:func:`~benchhand_core.project.decision_write.result_record`)."""

    def finish(plan_id: str) -> Finding | None:
        stored = write_result(call.site, result_record(op_id, plan_id, reply))
        return stored if isinstance(stored, Finding) else None

    return OnePathWrite(
        CONFIG_FILE,
        sha256_of(settings.data),
        goal,
        op_id=op_id,
        limit=TOML_CAP_BYTES,
        existing=True,
        finish=finish,
        reply=reply,
        landed=False,
    )


def _too_large(op_id: str, write: OnePathWrite) -> Finding | None:
    """``write.plan_too_large`` for a result or a plan that the next read couldn't take back; a result's plan id is a
    ULID as long as the op_id that stands in for it."""
    reply = write.reply
    assert isinstance(reply, AdvanceReply)
    return reply_too_large(op_id, reply) or plan_too_large(write)


# --- flow.loop_back ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LoopBack:
    op_id: str
    stage: str
    reason: str
    today: datetime.date


def loop_back(call: DecisionSite, move: LoopBack, written: SettingsWritten | None = None) -> Moved:
    """Move the stage of the project ``call`` names back to ``move.stage`` and record why as a proposed decision;
    the write of ``benchhand.toml`` is told to ``written``."""
    if not move.reason.strip():
        return _refused(error(REASON_MISSING, CONFIG_FILE, _REASON_MISSING, pointer="/reason"))
    return _settled(call, lambda: _stored(call, move.op_id) or _loop_back(call, move), written)


def _stored(call: DecisionSite, op_id: str) -> Moved | None:
    """The stored reply of ``op_id``: a finished loop back's, read before anything else, so a retry after the
    stage moved returns it rather than refusing the move it already made; None when there is none."""
    stored = read_result(call.site, op_id)
    if stored is None:
        return None
    if isinstance(stored, Finding):
        return _refused(stored)
    return _answer(finished_reply(call.site, stored), stored)


def _answer(replayed: Replayed | Finding, stored: ResultRecord | None = None) -> Moved:
    """The payload of a loop back's plan as it ran or was stored: its direction, the stage, and on resume the
    decision it added; a plan that didn't finish gives its findings, and another operation's result is refused."""
    if isinstance(replayed, Finding):
        return _refused(replayed.model_copy(update={"severity": Severity.error}))
    if stored is not None and (stored.kind.value != "flow" or not isinstance(stored.reply, PlanReply)):
        return _refused(error(RECORD_INVALID, CONFIG_FILE, _NOT_A_PLAN))
    if not replayed.finished:
        return _refused(*replayed.findings)
    payload: dict[str, Any] = {"direction": replayed.direction}
    if replayed.stage is not None:
        payload["stage"] = replayed.stage
    if replayed.decision is not None:
        payload["decision"] = replayed.decision.model_dump(mode="json")
    return Moved(payload, replayed.findings)


def _loop_back(call: DecisionSite, move: LoopBack) -> Moved:
    if (blocked := _blocked(call)) is not None:
        return _refused(blocked)
    settings = _settings(call)
    if isinstance(settings, Finding):
        return _refused(settings)
    facts = _facts(call, settings)
    if isinstance(facts, Finding):
        return _refused(facts)
    stages = facts.stages
    if move.stage not in stages or facts.stage not in stages:
        return _refused(_not_earlier(move.stage))
    if stages.index(move.stage) >= stages.index(facts.stage):
        return _refused(_not_earlier(move.stage))
    return _planned(call, move, settings, facts.stage)


def _not_earlier(stage: str) -> Finding:
    return error(NOT_EARLIER, CONFIG_FILE, _NOT_EARLIER, subject=stage, pointer="/flow/stage")


@dataclass(frozen=True)
class _Decision:
    identifier: str
    path: str
    data: bytes


def _decision(call: DecisionSite, move: LoopBack, current: str) -> _Decision | Finding:
    """The proposed decision the loop back adds: the next number, titled for the move, its body naming both
    stages and the reason."""
    number = next_number(decision_names(call.folder))
    if number > MAX_NUMBER:
        return error(NUMBERS_EXHAUSTED, DECISIONS_DIR, _NO_NUMBER)
    identifier = decision_id(number)
    title = f"Loop back from {_titled(current)} to {_titled(move.stage)}"
    path = decision_file(identifier, slug_words(title))
    document = {
        "id": identifier,
        "title": title,
        "status": PROPOSED,
        "date": move.today.isoformat(),
        "affects": ["flow"],
    }
    body = f"The flow went back from the {current} stage to the {move.stage} stage.\n\nReason: {move.reason.strip()}\n"
    data = render(document, body)
    if (large := bounded(path, data)) is not None:
        return large
    # Judged as every reader of the decision judges it, before the plan starts, so the move never adds a decision
    # that the record loader refuses.
    judged = parse_decision(path, data.decode())
    if judged.model is None:
        return judged.findings[0] if judged.findings else error(RECORD_INVALID, path, _NOT_A_DECISION)
    return _Decision(identifier, path, data)


def _titled(stage: str) -> str:
    """``stage`` as the decision's title names it: cut to :data:`_TITLE_STAGE` characters, so two ids of any length
    keep the title within its contract's 500; the body names both in full."""
    return stage if len(stage) <= _TITLE_STAGE else f"{stage[: _TITLE_STAGE - 1]}…"


def _planned(call: DecisionSite, move: LoopBack, settings: _Settings, current: str) -> Moved:
    """Draft D, check that D holds the ``benchhand.toml`` this call read, make T, and run the plan."""
    goal = _goal(settings, move.stage)
    if isinstance(goal, Finding):
        return _refused(goal)
    decision = _decision(call, move, current)
    if isinstance(decision, Finding):
        return _refused(decision)
    drafted = take_draft_held(call.site.store, call.opened)
    if isinstance(drafted, Finding):
        return _refused(drafted)
    repo = call.site.store.repo
    d = repo[drafted.head].peel(pygit2.Commit)
    held = _held(d, call.site.project_path)
    if held is None or sha256_of(repo[held.id].peel(pygit2.Blob).data) != sha256_of(settings.data):
        return _refused(conflict(CONFIG_FILE, ()))
    captured = None if drafted.captured is None else drafted.captured.files.get(_prefixed(call, CONFIG_FILE))
    mode = captured.permissions if captured is not None and captured.permissions is not None else 0o644
    blobs = [repo.create_blob(decision.data), repo.create_blob(goal)]
    steps = [
        PlanStep(decision.path, None, blobs[0], None, _ADDED_MODE & ~process_umask()),
        PlanStep(CONFIG_FILE, held.id, blobs[1], mode, mode),
    ]
    t, trees = draft_with_steps(repo, d, call.site.project_path, steps)
    plan = Plan(
        PlanKind.flow_loop_back,
        move.op_id,
        d.id,
        t,
        steps,
        written=[t, *trees, *blobs],
        recheck=lambda: _changed(call, decision, settings),
    )
    held = held_record(call.folder)
    begun = begin_move(call.folder, held, current, move.stage)
    moved = _noted(_answer(begin_held(call.site, plan)), begun)
    if moved.payload is None or moved.payload["direction"] != "resume":
        return _undone(call, held, current, moved)
    return replace(moved, written=SettingsWrite(sha256_of(settings.data), sha256_of(goal)))


def _changed(call: DecisionSite, decision: _Decision, settings: _Settings) -> Finding | None:
    """The check right before the plan's intent and its first install: the decision's number and file name are
    still free, and ``benchhand.toml`` still holds the bytes this call read."""
    if named(decision_names(call.folder), decision.identifier):
        return conflict(DECISIONS_DIR, ())
    if observe_below(call.folder, decision.path, TOML_CAP_BYTES).sha256 is not None:
        return conflict(decision.path, ())
    if observe_below(call.folder, CONFIG_FILE, TOML_CAP_BYTES).sha256 != sha256_of(settings.data):
        return conflict(CONFIG_FILE, ())
    return None


def _prefixed(call: DecisionSite, path: str) -> str:
    return (PurePosixPath(call.site.project_path) / path).as_posix()


def _held(d: pygit2.Commit, project_path: str) -> pygit2.Object | None:
    """D's blob of ``benchhand.toml``, or None when D holds none."""
    try:
        entry = d.tree[(PurePosixPath(project_path) / CONFIG_FILE).as_posix()]
    except KeyError:
        return None
    return entry if entry.filemode == pygit2.enums.FileMode.BLOB else None
