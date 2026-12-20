# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow write boundary: a decision and its effects in one record transaction (spec 001, FR-061; security cut
S13).

Every engine write that pairs a decision with its effect goes through `WriteBoundary.write`, which takes the
project lock `.benchhand/lock` (spec 003, FR-069) once and holds it until the session ends:

1. **Recover.** `settle_journal` settles what an interrupted record transaction left (spec 005, FR-081).
   A lock wait that runs out, `storage.busy`, or a refusal of the settle, such as
   `record.transaction_unrecoverable`, is the call's one result: `write` raises it as `JournalRefusedError`
   before it reads any file.
2. **Read.** It reads each file the call names with the plain contained read (`read_confined`) and keeps its
   bytes and their sha256, as a `WriteSession`.
3. **Validate.** The caller judges its step from `session.state.files`.
4. **Allocate.** `WriteSession.commit` takes the decision id from the project's one allocator, under the lock, and
   renders the decision. `WriteSession.commit_ordered` does so for several decisions in their order, each with
   the id its caller judged it under.
5. **Re-check.** It then reads each file again, just before the transaction journals its targets; one whose
   sha256 changed, an editor's save, refuses the call with `flow.write.conflict` and nothing is written. The
   decision files the index was made from are re-checked too, and the folder's listing of them: one saved,
   added or removed meanwhile is a conflict as well.
6. **Write.** It writes the decision, every effect and the regenerated decision index
   (`design/decisions/index.md`, `flow.decision_index`) in one `RecordTransaction`, so after a crash its recovery
   leaves all of them or none, and never overwrites a file edited since (the journal's after-state check). The
   decision file is created by a link that never replaces a file, so one at its new name gives
   `flow.write.conflict` too.

An update of an existing decision, `WriteSession.commit_update`, runs the same steps: it keeps the decision's id,
renames its file when the slug changes, rewrites the links to the old name in the record documents the call read,
and regenerates the index, all in that one transaction.

What step 1 did is reported apart from the call's own outcome, as `records`: an info for each journal restored.
"""

from __future__ import annotations

import contextlib
import dataclasses
import stat
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from benchhand_contracts import Finding
from benchhand_contracts.models.record.decision_schema import DesignDecision

from benchhand_core.flow.decision_index import INDEX_PATH, DecisionIndex, decision_index
from benchhand_core.flow.decision_writer import check_update
from benchhand_core.flow.files import (
    FlowFileError,
    ProjectAnchor,
    Root,
    current_digest,
    project_anchor,
    read_confined,
    root_path,
    sha256_hex,
)
from benchhand_core.flow.findings import CONFLICT, MIGRATED_GATE, NOT_REGULAR
from benchhand_core.flow.records import safe_path
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordTooLargeError
from benchhand_core.record.finding import error
from benchhand_core.record.model import Decision
from benchhand_core.record.store import (
    COMMIT_UNCONFIRMED,
    DECISION_FILE,
    FLOW_EFFECT_DOCUMENTS,
    RecordTargetExistsError,
    RecordTransaction,
    decision_from_text,
    decoded_text,
    record_lock,
    settle_journal,
    unreadable,
)
from benchhand_core.storage.lock import BUSY, ProjectLock

if TYPE_CHECKING:  # flow.decisions imports this module for its update operation
    from benchhand_core.flow.decisions import DecisionWriter

_CHANGED = "this file changed after the call read it"
_LINKED = "this decision file is a link, and an update neither renames nor replaces what a link points to"
_INDEX_LINKED = "the decision index is a link, and a write there would reach the file it points to"
_ID_MOVED = "the decision id the transaction allocated is not the one the effects were made for"
_TAKEN = "a file appeared at the decision's new name while the call wrote it"
_MIGRATED_GATE = "only record migrate writes a migrated_gate trace, so the flow writes no decision with one"
_MIGRATED_GATE_UPDATE = (
    "only record migrate writes a migrated_gate trace, so an update keeps it as the file has it"
)


def _trace(decision: Decision | None) -> object:
    """The migrated_gate trace a decision carries; only a design decision has the field."""
    return getattr(decision.front, "migrated_gate", None) if decision is not None else None


# a file the boundary may not read: one outside the project, one that isn't regular, or one past its work bound
_REFUSED = (FlowFileError, RecordTooLargeError)


def _refused(failure: FlowFileError | RecordTooLargeError) -> tuple[Finding, ...]:
    return (failure.finding(),) if isinstance(failure, FlowFileError) else tuple(failure.findings())


class _ConflictError(Exception):
    """The re-check found `paths`, files the call read, changed since: the transaction's body stops."""

    def __init__(self, paths: list[str], *, id_moved: bool = False) -> None:
        super().__init__("a file the flow write read changed since")
        self.paths = paths
        self.id_moved = id_moved


class _LinkedError(Exception):
    """A link stands where the call read the decision file `path`: the transaction's body stops."""

    def __init__(self, path: str) -> None:
        super().__init__("a decision file the flow write read is a link")
        self.path = path


class _IndexLinkedError(Exception):
    """A link stands at the decision index: the write stops before it stages anything."""

    def __init__(self) -> None:
        super().__init__("the decision index is a link")


@dataclass(frozen=True)
class ReadState:
    """What a call read: the bytes of each file (None when absent) and their sha256, which the commit checks
    again. `records` is what the session's first step did, apart from the call's outcome: an info for each
    record journal restored."""

    files: Mapping[str, bytes | None]
    digests: Mapping[str, str | None]
    records: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class WriteOutcome:
    """The decision id the call wrote, or None with the findings that refused it. `committed` is True for a
    write whose files are all in place but whose commit sync failed (`record.commit_unconfirmed`): its findings
    say so, and `decision_id` is None, since the call can't say the commit is on disk."""

    decision_id: str | None
    findings: tuple[Finding, ...] = ()
    committed: bool = False

    @property
    def written(self) -> bool:
        return self.decision_id is not None


FileReader = Callable[[ProjectAnchor, str], "bytes | None"]
"""How a write session reads one project file of its call: the anchor and the project path, giving its bytes or
None when it is absent."""


class SnapshotReadError(Exception):
    """The read of a write session's files, by its caller's `FileReader`, raised `failure`; `records` is what the
    session's first step did, for the caller to report apart from its refusal. Nothing is written."""

    def __init__(self, failure: Exception, records: tuple[Finding, ...] = ()) -> None:
        super().__init__("the write session's read of its files failed")
        self.failure = failure
        self.records = records


class JournalRefusedError(RecordError):
    """The project lock or the record journal's settle, a write session's first steps, refused the session:
    `storage.busy` for a lock wait that ran out (spec 003, FR-069), or the journal recovery's own refusal, such as
    `record.transaction_unrecoverable`. `WriteBoundary.write` raises it before it reads a file, so the refusal is
    the call's one result. Its findings are the refusal's own."""

    def __init__(self, refusal: RecordError) -> None:
        super().__init__(refusal.path, refusal.message, code=refusal.code)
        self.refusal = refusal

    def findings(self) -> list[Finding]:
        return self.refusal.findings()


def _settle_held(root: Path, lock: ProjectLock) -> tuple[Finding, ...]:
    """The record journal's settle under the held lock, and what it found; a refusal raises
    `JournalRefusedError`."""
    try:
        return tuple(settle_journal(root, lock))
    except RecordError as refusal:
        raise JournalRefusedError(refusal) from None


def _hold_lock(stack: contextlib.ExitStack, at: ProjectAnchor) -> ProjectLock:
    try:
        return stack.enter_context(record_lock(at.path, code=BUSY))
    except RecordError as refusal:
        raise JournalRefusedError(refusal) from None


def _digests(files: Mapping[str, bytes | None]) -> dict[str, str | None]:
    return {path: None if data is None else sha256_hex(data) for path, data in files.items()}


def _check_effects(state: ReadState, effects: Mapping[str, str]) -> None:
    for path in effects:
        if path not in FLOW_EFFECT_DOCUMENTS:
            raise ValueError(
                "a flow effect targets a flow effect document: product, policy, trials or selection"
            )
        if path not in state.files:
            raise ValueError("every effect target is a file the call read")


def _check_decision_path(path: str, key: str) -> None:
    folder, _, name = path.rpartition("/")
    match = DECISION_FILE.fullmatch(name)
    if folder != documents.DECISIONS_DIR or match is None or match["id"] != key:
        raise ValueError("the decision writer's path doesn't name the decision id the boundary allocated")


def _with_id(decision: Decision, key: str) -> Decision:
    return dataclasses.replace(decision, front=decision.front.model_copy(update={"id": key}))


def _migrated(decisions: Sequence[Decision]) -> WriteOutcome | None:
    """The refusal of a write that holds a design decision with a migrated_gate trace, which only record migrate
    writes (`flow.write.migrated_gate`); None when no decision has one."""
    if any(isinstance(d.front, DesignDecision) and d.front.migrated_gate is not None for d in decisions):
        return WriteOutcome(None, (error(MIGRATED_GATE, documents.DECISIONS_DIR, _MIGRATED_GATE),))
    return None


class WriteSession:
    """One flow write, inside `WriteBoundary.write`, which holds the project lock: what the call read, and its one
    commit. `lock` is that held lock, which a record transaction nested in the session is passed."""

    def __init__(self, boundary: WriteBoundary, state: ReadState, lock: ProjectLock) -> None:
        self._boundary = boundary
        self.state = state
        self.lock = lock
        self._open = True
        self._index: DecisionIndex | None = None
        self._relist: Callable[[ProjectAnchor], Iterable[str]] | None = None

    def commit(
        self,
        decision: Decision,
        effects: Mapping[str, str],
        *,
        expect_id: str | None = None,
        relist: Callable[[ProjectAnchor], Iterable[str]] | None = None,
    ) -> WriteOutcome:
        """Write `decision`, with the next decision id, and each effect's new text, by `effects`' project path, in
        one record transaction, with the decision index regenerated in it. Each effect is a flow effect document
        the call read. A caller whose effects cite the decision's id passes it as `expect_id`: when the id
        the transaction allocates is another, the commit gives `flow.write.conflict` and writes nothing. A caller
        whose paths came from a listing passes it again as `relist`: at the re-check the listing is made once
        more, and a path added to it or gone from it since the call read is a `flow.write.conflict` too. A file the call read that
        changed by the time the decision is rendered, or a file at the decision's new name, gives
        `flow.write.conflict`, and a design decision with a migrated_gate trace, which only
        record migrate writes, `flow.write.migrated_gate`; then nothing is written."""
        if not self._open:
            raise RuntimeError("a write session commits once, while its lock is held")
        self._open = False
        self._relist = relist
        _check_effects(self.state, effects)
        return _migrated((decision,)) or self._guarded(
            lambda: self._write((decision,), effects, (expect_id,))
        )

    def commit_ordered(
        self, decisions: Sequence[Decision], effects: Mapping[str, str], expect_ids: Sequence[str | None]
    ) -> WriteOutcome:
        """Write `decisions` in their order, each with the next decision id, which must be its id of
        `expect_ids` unless that is None, and each effect's new text, in one record transaction with the decision
        index regenerated in it: a call whose later decision was judged on the record its earlier ones leave publishes them all or none
        (spec 001, FR-017). An id the transaction allocates that differs from the expected one gives
        `flow.write.conflict`, anything `commit` refuses is refused the same way, a design decision with a
        migrated_gate trace with `flow.write.migrated_gate`, and then nothing is written. The outcome's
        `decision_id` is the last decision's id."""
        if not self._open:
            raise RuntimeError("a write session commits once, while its lock is held")
        if not decisions or len(decisions) != len(expect_ids):
            raise ValueError("an ordered commit writes at least one decision, each with its expected id")
        self._open = False
        _check_effects(self.state, effects)
        return _migrated(decisions) or self._guarded(
            lambda: self._write(tuple(decisions), effects, tuple(expect_ids))
        )

    def commit_effects(self, effects: Mapping[str, str]) -> WriteOutcome:
        """Write each effect's new text, by its project path, in one record transaction and no decision: a plain
        edge moves the stage and records nothing (spec 001, FR-009). The re-check and the effect documents are
        `commit`'s. The outcome has no `decision_id`, as it wrote no decision, so its findings are empty exactly
        when the effects are written."""
        if not self._open:
            raise RuntimeError("a write session commits once, while its lock is held")
        self._open = False
        _check_effects(self.state, effects)
        return dataclasses.replace(self._guarded(lambda: self._write_effects(effects)), decision_id=None)

    def commit_update(self, old_path: str, decision: Decision, rewrites: Mapping[str, str]) -> WriteOutcome:
        """Replace the decision file the call read at `old_path` with `decision` under its own id, and write
        each text of `rewrites`, by project path, in one record transaction, with the decision index regenerated
        in it, after the rewrites, so that it overrides one. `decision` renders at its own
        name: a new slug creates that file and removes the old one, in the same transaction, and never
        replaces a file at the new name. Every path of `rewrites` is another file the call read. A file the
        call read that changed by the time the decision is rendered gives `flow.write.conflict`, as `commit`
        does; a `decision` whose migrated_gate trace differs from the one in the file read at `old_path`, added,
        changed or removed, gives `flow.write.migrated_gate`; and so does a link at `old_path`, before the writes are staged and again before the commit, since a
        removal there would remove the file it points to; a `decision` of another kind than the file's gives
        `flow.write.kind_changed`, and a gate decision that drops, or newly lacks, its `evidence_sha256` or its
        `transition` gives `decision.evidence_digest_missing` or `decision.transition_missing` (`check_update`);
        then nothing is written. A commit whose sync failed
        after every file was written is `WriteOutcome.committed`."""
        if not self._open:
            raise RuntimeError("a write session commits once, while its lock is held")
        self._open = False
        if self.state.files.get(old_path) is None or old_path in rewrites:
            raise ValueError("an update replaces a decision file the call read, and rewrites other files")
        if any(self.state.files.get(path) is None for path in rewrites):
            raise ValueError("every rewrite target is a file the call read")
        on_disk = self._decision_on_disk(old_path)
        if _trace(decision) != _trace(on_disk):
            return WriteOutcome(
                None, (error(MIGRATED_GATE, old_path, _MIGRATED_GATE_UPDATE, pointer="/migrated_gate"),)
            )
        return self._guarded(lambda: self._write_update(old_path, on_disk, decision, rewrites))

    def _decision_on_disk(self, old_path: str) -> Decision | None:
        """The decision file the call read at `old_path`; None for a file that doesn't read as a decision."""
        data = self.state.files[old_path]
        try:
            return decision_from_text(PurePosixPath(old_path).name, decoded_text(old_path, data or b""))
        except RecordError:
            return None

    def _guarded(self, write: Callable[[], str]) -> WriteOutcome:
        try:
            return WriteOutcome(write())
        except _ConflictError as conflict:  # raised in the transaction's body: nothing is written
            return WriteOutcome(
                None,
                tuple(
                    error(CONFLICT, safe_path(path), _ID_MOVED if conflict.id_moved else _CHANGED)
                    for path in conflict.paths
                ),
            )
        except _LinkedError as linked:  # raised before the transaction's writes: nothing is written
            return WriteOutcome(None, (error(CONFLICT, safe_path(linked.path), _LINKED),))
        except _IndexLinkedError:  # likewise
            return WriteOutcome(None, (error(CONFLICT, INDEX_PATH, _INDEX_LINKED),))
        except RecordTargetExistsError as taken:  # the decision's name was taken: nothing is written
            return WriteOutcome(None, (error(CONFLICT, safe_path(taken.path), _TAKEN),))
        except _REFUSED as failure:  # before the transaction's writes: nothing is written
            return WriteOutcome(None, _refused(failure))
        except RecordError as failure:  # the transaction's own refusal, such as record.transaction_too_large
            return WriteOutcome(None, tuple(failure.findings()), committed=failure.code == COMMIT_UNCONFIRMED)

    def _changed(self) -> list[str]:
        """The files the call read, and the decision files the index was made from, that changed since: by digest,
        and, for the decision files, by being added or removed."""
        root = self._boundary.root
        changed = [
            path for path, digest in self.state.digests.items() if current_digest(root, path) != digest
        ]
        if self._index is not None:
            changed.extend(self._index.changed(root))
        if self._relist is not None and isinstance(root, ProjectAnchor):
            changed.extend(set(self._relist(root)).symmetric_difference(self.state.files))
        return list(dict.fromkeys(changed))

    def _index_text(
        self, decision: Decision | Sequence[Decision], own_paths: tuple[str, ...], staged: Mapping[str, str]
    ) -> str:
        self._index = decision_index(self._boundary.root, decision, own_paths, staged)
        return self._index.text

    def _refuse_changed(self) -> None:
        changed = self._changed()
        if changed:
            raise _ConflictError(changed)

    def _refuse_link(self, path: str) -> None:
        """A link at the decision file `path`: a removal or a write there would reach the file it points to."""
        if (root_path(self._boundary.root) / path).is_symlink():
            raise _LinkedError(path)

    def _refuse_unplain_index(self) -> None:
        """A link or anything but a regular file at the decision index: the write of the index would reach what
        the link points to, or fail half way."""
        try:
            mode = (root_path(self._boundary.root) / INDEX_PATH).lstat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            return
        except OSError as failure:
            raise unreadable(INDEX_PATH, failure) from None
        if stat.S_ISLNK(mode):
            raise _IndexLinkedError
        if not stat.S_ISREG(mode):
            raise FlowFileError(NOT_REGULAR, INDEX_PATH)

    def _write_update(
        self, old_path: str, on_disk: Decision | None, decision: Decision, rewrites: Mapping[str, str]
    ) -> str:
        root = self._boundary.root
        at = root.path if isinstance(root, ProjectAnchor) else root
        if on_disk is not None:
            check_update(on_disk, decision, old_path)
        self._refuse_link(old_path)
        self._refuse_unplain_index()
        with RecordTransaction(at, lock=self.lock) as transaction:
            path, text = self._boundary.writer.render_update(decision)
            _check_decision_path(path, decision.id)
            if path == old_path:
                transaction.write(path, text)
            else:
                transaction.create(path, text)
                transaction.remove(old_path)
            for target, new_text in rewrites.items():
                transaction.write(target, new_text)
            # last: it is made from the rewrites, and overrides one
            transaction.write(INDEX_PATH, self._index_text(decision, (old_path, path), rewrites))
            self._refuse_link(old_path)  # last, as `_write` does, for the same reason
            self._refuse_unplain_index()
            self._refuse_changed()
        return decision.id

    def _write_effects(self, effects: Mapping[str, str]) -> str:
        root = self._boundary.root
        at = root.path if isinstance(root, ProjectAnchor) else root
        with RecordTransaction(at, lock=self.lock) as transaction:
            for target, new_text in effects.items():
                transaction.write(target, new_text)
            self._refuse_changed()  # last, just before the transaction takes its snapshot, as `_write` does
        return ""

    def _write(
        self,
        decisions: tuple[Decision, ...],
        effects: Mapping[str, str],
        expect_ids: tuple[str | None, ...],
    ) -> str:
        root = self._boundary.root
        at = root.path if isinstance(root, ProjectAnchor) else root
        self._refuse_unplain_index()
        with RecordTransaction(at, lock=self.lock) as transaction:
            written: list[Decision] = []
            paths: list[str] = []
            for decision, expect_id in zip(decisions, expect_ids, strict=True):
                key = transaction.allocate_decision_id()
                if expect_id is not None and key != expect_id:
                    raise _ConflictError([documents.DECISIONS_DIR], id_moved=True)
                path, text = self._boundary.writer.render(_with_id(decision, key))
                _check_decision_path(path, key)
                transaction.create(path, text)
                written.append(_with_id(decision, key))
                paths.append(path)
            for target, new_text in effects.items():
                transaction.write(target, new_text)
            transaction.write(INDEX_PATH, self._index_text(written, tuple(paths), {}))
            self._refuse_unplain_index()
            # The re-check runs last, after the allocation and the rendering, just before the transaction's exit
            # takes its snapshot of each target's bytes into the journal: a save before this read is refused, and
            # one after it is in that snapshot. The short window between the two is an accepted gap (security
            # cut S11: order over more re-checks).
            self._refuse_changed()
        return written[-1].id

    def close(self) -> None:
        self._open = False


@dataclass(frozen=True)
class WriteBoundary:
    """The one write boundary of the project at `root`, rendering decisions through `writer`."""

    root: Root
    writer: DecisionWriter

    @contextlib.contextmanager
    def write(
        self,
        paths: Iterable[str] | Callable[[ProjectAnchor], Iterable[str]],
        *,
        read: FileReader | None = None,
    ) -> Iterator[WriteSession]:
        """Take the project lock, settle a record journal, and read the bytes of each project file
        of `paths`; hold the lock until the block ends. A caller whose paths come from a listing of the project
        passes the listing instead, called with the session's anchor once the settles ran. A path outside the
        project, a file that isn't regular or one past its work bound gives `FlowFileError` or
        `RecordTooLargeError`.

        A caller that passes `read` reads each file with it instead of `read_confined`, and gets any exception of
        that read as `SnapshotReadError`. A lock wait that runs out, or a settle that refuses, raises
        `JournalRefusedError` first, before any file is read."""
        with project_anchor(self.root) as at, contextlib.ExitStack() as stack:
            lock = _hold_lock(stack, at)
            records = _settle_held(at.path, lock)
            listed = tuple(paths(at) if callable(paths) else paths)
            if read is None:
                files = {path: read_confined(at, path) for path in listed}
            else:
                try:
                    files = {path: read(at, path) for path in listed}
                except Exception as failure:
                    raise SnapshotReadError(failure, records) from failure
            session = WriteSession(
                dataclasses.replace(self, root=at), ReadState(files, _digests(files), records), lock
            )
            try:
                yield session
            finally:
                session.close()


__all__ = [
    "CONFLICT",
    "JournalRefusedError",
    "ReadState",
    "SnapshotReadError",
    "WriteBoundary",
    "WriteOutcome",
    "WriteSession",
]
