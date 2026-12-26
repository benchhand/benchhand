# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record transaction (spec 005, FR-006, FR-080, FR-081) and the project's one decision-id allocator."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Iterable
from pathlib import Path
from types import TracebackType

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError, RecordTooLargeError
from benchhand_core.record.finding import Finding
from benchhand_core.record.store.bounds import byte_limit
from benchhand_core.record.store.commit import _apply, _recover
from benchhand_core.record.store.containment import _destination, _is_record_path, _new_destination, _target
from benchhand_core.record.store.effects import _path_refused, _read_failure, record_lock
from benchhand_core.record.store.vocabulary import _DECISION_ONLY, _LAST_DECISION, DECISION_ID, TXN_FOLDER
from benchhand_core.storage.lock import ProjectLock


def recover(root: Path) -> list[Finding]:
    """Open the store for writing and write nothing: settle what an interrupted transaction left, as every write
    does first, and give `record.transaction_recovered` when it restored one. It refuses, as every write then
    does, with `record.transaction_unrecoverable` when the journal can't be restored, and with
    `record.recovery_conflict` when a target changed since the transaction was interrupted."""
    with RecordTransaction(root) as transaction:
        pass
    return transaction.recovered


class RecordTransaction:
    """Several record file writes as one (spec 005, FR-006, FR-081; data-model.md, Record transaction).

    Entering takes the project lock (`record_lock`), waiting up to its bound, or `record.busy`; a caller that holds
    it already passes it as `lock`, and the transaction takes none of its own. It then settles what an earlier
    transaction left, into `recovered`. The body reads what it needs and stages each
    file with `write`, which resolves its name once, by `inside` (`_destination`). A body that raises writes
    nothing. On a clean exit every resolved target is found a regular file or absent (`record.path_refused`
    otherwise), and its earlier bytes and after-state are journalled (`_apply`); each target is replaced whole by
    `write_atomic`, the generation is bumped, and the journal is renamed away and its folder synced, the commit
    point, before the lock is released, when it took it. A failure before that rename restores every earlier
    byte, removes every created file and retires the journal before it is raised; a sync that fails after it
    gives `record.commit_unconfirmed`."""

    def __init__(self, root: Path, *, lock: ProjectLock | None = None) -> None:
        self.root = root
        self.recovered: list[Finding] = []
        self._lock = lock
        self._writes: dict[
            str, str | None
        ] = {}  # each staged text, None for a removal, by its resolved destination
        self._named: dict[str, str] = {}  # each resolved destination, to the record path that staged it
        self._created: set[str] = (
            set()
        )  # each resolved destination `create` staged, installed without a replace
        self._allocated: set[str] = set()
        self._expected: dict[
            str, tuple[str, bytes]
        ] = {}  # each destination `write` checks, to its path and bytes
        self._stack = contextlib.ExitStack()
        self._entered = False

    def __enter__(self) -> RecordTransaction:
        stack = contextlib.ExitStack()
        try:
            if self._lock is None:
                stack.enter_context(record_lock(self.root))
            else:
                self._lock.check(self.root)
            folder = _target(self.root, TXN_FOLDER)  # made only by a write that passed staging (`_apply`)
            self.recovered = _recover(self.root, folder) if os.path.lexists(folder) else []
        except BaseException:
            stack.close()
            raise
        self._entered, self._stack = True, stack
        return self

    def __exit__(
        self, kind: type[BaseException] | None, value: BaseException | None, traceback: TracebackType | None
    ) -> None:
        with self._stack:
            if kind is None and self._writes:
                self._held()
                _apply(self.root, self._writes, self._created, self._expected)

    def _held(self) -> None:
        if not self._entered:
            raise ValueError("a record transaction is used inside its with block")

    def write(self, path: str, text: str, *, expect: bytes | None = None) -> None:
        """Stage `text` as the record file at `path`, written when the transaction exits cleanly. `path` is
        resolved now, once (`_destination`), and that destination is the one backed up, written, journalled and
        rolled back. A second record path that resolves to the same file is refused with `record.path_refused`
        before anything is written, and a `text` past its byte bound (`byte_limit`) with `record.too_large`, since
        the next read of `path` refuses it. With `expect`, the bytes `text` was built from, a target whose bytes
        at the snapshot are other ones refuses the transaction with `record.changed_on_disk` (`RecordChangedError`)
        before anything is written. A recovery reads a target within the fixed text cap to recognise its
        after-state, whatever the bound was when it was staged."""
        destination = self._stage(path, text, _destination)
        if expect is not None:
            self._expected[destination] = (path, expect)

    def _stage(self, path: str, text: str, resolve: Callable[[Path, str], str]) -> str:
        self._held()
        if not _is_record_path(path):
            raise ValueError("a record transaction writes record files only")
        destination = resolve(self.root, path)
        named = self._named.setdefault(destination, path)
        if named != path:
            raise _path_refused(path, f"resolves to the same file as {named}")
        limit = byte_limit(path)
        if len(text.encode("utf-8")) > limit.value:
            raise RecordTooLargeError(path, limit)
        self._writes[destination] = text
        return destination

    def create(self, path: str, text: str) -> None:
        """Stage `text` as the new record file at `path`, staged and refused as `write` does, and installed by a
        link that never replaces a file (`write_new`): a file at its name when the transaction exits, or one
        that lands there before the link, refuses the transaction with `RecordTargetExistsError`, and nothing
        is written. Only its folder is resolved (`_new_destination`), so a link at its name, a dangling one
        included, takes the name."""
        self._created.add(self._stage(path, text, _new_destination))

    def remove(self, path: str) -> None:
        """Stage the removal of the record file at `path`, resolved and refused as `write` does. Its journal entry's
        after-state is absent, so a recovery restores the file or leaves it removed; a file that is already absent
        stays absent."""
        self._held()
        if not _is_record_path(path):
            raise ValueError("a record transaction removes record files only")
        destination = _destination(self.root, path)
        named = self._named.setdefault(destination, path)
        if named != path:
            raise _path_refused(path, f"resolves to the same file as {named}")
        self._writes[destination] = None

    def allocate_decision_id(self) -> str:
        """The next free `DR-###`, chosen under the lock by the project's one allocator (`next_decision_id`),
        also past every id this transaction allocated or claimed."""
        self._held()
        found = next_decision_id(self.root, self._allocated)
        self._allocated.add(found)
        return found

    def claim_decision_id(self, decision_id: str) -> None:
        """Take the new decision id `decision_id` under the lock; a malformed or existing id is refused."""
        self._held()
        taken = _taken_decision_ids(self.root) | self._allocated
        if _DECISION_ONLY.fullmatch(decision_id) is None:
            message = "a decision id is DR- and three digits"
            raise RecordError(documents.DECISIONS_DIR, message, code="decision.file_name")
        if decision_id in taken:
            message = f"{decision_id} is already taken"
            raise RecordError(documents.DECISIONS_DIR, message, code="decision.duplicate")
        self._allocated.add(decision_id)


def next_decision_id(root: Path, also_taken: Iterable[str] = ()) -> str:
    """The project's one decision-id allocator (spec 001, FR-061; spec 005, FR-081; spec 012, FR-005), for a
    caller that holds the project lock: spec 001's write boundary and every `RecordTransaction` that allocates. It
    gives one past every id a decision file starts with and every id in `also_taken`, so neither writer reuses an id
    the other published. `root` is the project folder."""
    taken = _taken_decision_ids(root) | set(also_taken)
    number = max((int(taken_id.removeprefix("DR-")) for taken_id in taken), default=0) + 1
    if number > _LAST_DECISION:
        message = "every decision id up to DR-999 is taken"
        raise RecordError(documents.DECISIONS_DIR, message, code="decision.ids_exhausted")
    return f"DR-{number:03d}"


def _taken_decision_ids(root: Path) -> set[str]:
    """Every id a decision file name starts with. Superseded by security cut S26 (bead bhn-5wqf.26): the
    `.benchhand/flow/commits/` listing is no longer read."""
    return {
        found[0] for name in _listing(root, documents.DECISIONS_DIR) if (found := DECISION_ID.match(name))
    }


def _listing(root: Path, path: str) -> list[str]:
    """The names in the folder at `path` under `root`; none when it is absent."""
    try:
        return os.listdir(_target(root, path))
    except FileNotFoundError:
        return []
    except OSError as failure:
        raise RecordError(path, _read_failure(failure)) from None
