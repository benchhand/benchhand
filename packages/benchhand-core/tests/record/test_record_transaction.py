# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record transaction (spec 005, FR-006, FR-080, FR-081, SC-017; data-model.md, Record transaction; beads
bhn-t442 and bhn-6rao): one writer at a time under the project lock, a journal of earlier bytes that the next
store open restores, and reads that see one committed state.

Every test runs on a copy of the migrated lamp-arm record in tmp_path. A second writer is a real child process
that stops at a named write and waits for its input to close, or a thread of this one; each step waits on a line,
an event or a flock probe, never on a timer, and every wait is bounded by WAIT so a hang fails the test."""

from __future__ import annotations

import base64
import contextlib
import dataclasses
import errno
import fcntl
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.flow import boundary as boundary_module
from benchhand_core.flow.boundary import WriteBoundary, WriteOutcome
from benchhand_core.flow.decision_writer import FlowDecisionWriter
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordError, RecordTransactionError
from benchhand_core.record.model import as_json
from benchhand_core.record.validate import validate
from benchhand_core.storage import lock as lock_module
from benchhand_core.storage.lock import LOCK_PATH

WAIT = 60  # seconds: the most any step waits for another process or thread
PRODUCT = documents.PRODUCT.path
REQUIREMENTS = documents.REQUIREMENTS.path
INTERFACES = documents.INTERFACES.path
ASSEMBLY = documents.ASSEMBLY.path
SOURCE_DECISION = "DR-004-bushings-lampholder-insert-and-retaining-rings-for-production.md"
NEXT_FREE = "DR-011"  # the lamp-arm record holds DR-001 to DR-005 and DR-010
OLD_TOLERANCE, NEW_TOLERANCE = 'general_tolerance: "ISO 2768-m"', 'general_tolerance: "ISO 2768-f"'
OUTSIDE_TEXT = b"a file outside the project\n"

_CHILD = r"""
import dataclasses, json, sys
from pathlib import Path

from benchhand_core.record import store

root, plan = Path(sys.argv[1]), json.loads(sys.argv[2])
real = store._write_target
stopped = []

def replaced_then_wait(root, path, text):
    real(root, path, text)
    if not stopped and path.startswith(plan["stop_after"]):
        stopped.append(path)
        print("stopped", flush=True)
        sys.stdin.read()

store._write_target = replaced_then_wait

def decision(decision_id):
    source = store.read_decision(root, plan["source"])
    front = source.front.model_copy(update={"id": decision_id})
    return dataclasses.replace(source, slug=plan["slug"], front=front)

found = None
if plan["kind"] == "save_decision":
    found = plan["id"]
    store.save_decision(root, decision(found))
else:
    with store.RecordTransaction(root) as transaction:
        if plan["kind"] == "allocate":
            found = transaction.allocate_decision_id()
            transaction.write(*store.render_new_decision(decision(found)))
        for path, text in plan["writes"].items():
            transaction.write(path, text)
print("committed " + json.dumps(found), flush=True)
"""
"""A writer process: it runs the transaction `plan` names, says `stopped` after its first replace of a path
that starts with `plan["stop_after"]`, waits there for its input to close, and says `committed` at the end."""

_BOUNDARY = """
import json, sys
from pathlib import Path

from benchhand_core.storage.lock import ProjectLock

root, plan = Path(sys.argv[1]), json.loads(sys.argv[2])
with ProjectLock.hold(root):
    print("held", flush=True)
    sys.stdin.readline()
    (root / plan["path"]).write_text(plan["text"], encoding="utf-8")
print("written", flush=True)
"""
"""A flow write boundary stand-in that publishes a decision (spec 001, FR-061): under the project lock, it writes
the decision file `plan` names once it reads a line."""


# --- helpers ------------------------------------------------------------------------------------------------


def tree(root: Path, below: str = "") -> dict[str, bytes]:
    """Every file under `root`/`below` with its bytes, by its path from `root`."""
    top = root / below
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in top.rglob("*") if path.is_file()}


def record_files(root: Path) -> dict[str, bytes]:
    return tree(root, documents.DESIGN)


def changed_pair(root: Path, tag: str = "changed") -> dict[str, str]:
    """New texts of product.yaml and requirements.yaml: a finer general tolerance, and a first rationale `tag`."""
    product = (root / PRODUCT).read_text(encoding="utf-8")
    assert OLD_TOLERANCE in product
    requirements = (root / REQUIREMENTS).read_text(encoding="utf-8")
    rationale = store.read_document(root, documents.REQUIREMENTS).requirements[0].rationale
    assert rationale and f'"{rationale}"' in requirements
    return {
        PRODUCT: product.replace(OLD_TOLERANCE, NEW_TOLERANCE),
        REQUIREMENTS: requirements.replace(f'"{rationale}"', f'"{tag}"', 1),
    }


def pair_of(read: store.RecordRead) -> tuple[str, str]:
    """The state a read saw of the pair `changed_pair` writes: the tolerance and the first rationale."""
    assert read.product is not None and read.requirements is not None
    return as_json(read.product)["general_tolerance"], as_json(read.requirements)["requirements"][0][
        "rationale"
    ]


def commit(root: Path, writes: dict[str, str]) -> None:
    with store.RecordTransaction(root) as transaction:
        for path, text in writes.items():
            transaction.write(path, text)


def codes(caught: pytest.ExceptionInfo[RecordError] | RecordError) -> list[str]:
    error = caught.value if isinstance(caught, pytest.ExceptionInfo) else caught
    return [finding.code for finding in error.findings()]


def transaction_codes(read: store.RecordRead) -> list[str]:
    return [error.code for error in read.errors if isinstance(error, RecordTransactionError)]


def _line(process: subprocess.Popen[str]) -> str:
    """The next line the child writes, waiting at most WAIT seconds."""
    assert process.stdout is not None
    ready, _, _ = select.select([process.stdout], [], [], WAIT)
    assert ready, "the child wrote nothing in time"
    return process.stdout.readline()


@contextlib.contextmanager
def writer(root: Path, plan: dict[str, Any], script: str = _CHILD) -> Iterator[subprocess.Popen[str]]:
    """A child writer, killed on the way out if it is still running."""
    command = [sys.executable, "-c", script, str(root), json.dumps(plan)]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(WAIT)


def finish(process: subprocess.Popen[str]) -> str:
    """Let a stopped child go on, and give the rest of its output once it exits cleanly."""
    out, _ = process.communicate(timeout=WAIT)
    assert process.returncode == 0, out
    return out


def kill(process: subprocess.Popen[str]) -> None:
    process.send_signal(signal.SIGKILL)
    assert process.wait(WAIT) == -signal.SIGKILL


def interrupted(root: Path, writes: dict[str, str], stop_after: str) -> None:
    """A transaction of `writes` in a child process, killed once it has replaced `stop_after`."""
    plan = {"kind": "writes", "writes": writes, "stop_after": stop_after}
    with writer(root, plan) as process:
        assert _line(process) == "stopped\n"
        kill(process)


def wait_flagged(monkeypatch: pytest.MonkeyPatch, thread_name: str) -> threading.Event:
    """An event set when the thread `thread_name` finds the project lock held by another open and waits."""
    waiting = threading.Event()
    real_flock = lock_module.fcntl.flock

    def flock(fd: int, operation: int) -> None:
        try:
            return real_flock(fd, operation)
        except BlockingIOError:
            if threading.current_thread().name == thread_name:
                waiting.set()
            raise

    monkeypatch.setattr(lock_module.fcntl, "flock", flock)
    return waiting


def short_lock_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shorten the project lock's bound in this process, so a wait that runs out does so at once."""
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)


def run_in_thread(name: str, work: Callable[[], Any], results: list[Any]) -> threading.Thread:
    def run() -> None:
        try:
            results.append(work())
        except BaseException as failure:  # handed to the test, which asserts on it
            results.append(failure)

    thread = threading.Thread(target=run, name=name)
    thread.start()
    return thread


# --- write and fail -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failing", "landed"),
    [(2, False), (4, True)],
    ids=["refused-after-the-first-write", "failing-once-the-last-write-landed"],
)
def test_a_failed_write_leaves_every_file_as_it_was_and_no_created_file(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch, failing: int, landed: bool
) -> None:
    """FR-006 and the bead's first criterion, through save_record (lead ruling 2): a save that changes two files,
    creates a part file and changes a decision fails on its second write, or once its fourth and last write has
    landed. Every file is byte-identical to before, the created part file is gone, and no journal is left."""
    record = store.load_record(lamp_arm)
    texts = changed_pair(lamp_arm)
    record.product = store.document_from_text(documents.PRODUCT, texts[PRODUCT])
    record.requirements = store.document_from_text(documents.REQUIREMENTS, texts[REQUIREMENTS])
    record.parts["LMP-0099"] = record.parts["LMP-0001"].model_copy(update={"pn": "LMP-0099"})
    decision = record.decisions["DR-004"]
    record.decisions["DR-004"] = dataclasses.replace(decision, body=f"{decision.body}\nA later note.\n")
    before = record_files(lamp_arm)
    real = store.write_atomic
    written: list[str] = []

    def replace(target: Path, data: bytes) -> None:
        path = target.relative_to(lamp_arm.resolve()).as_posix()
        if path.startswith(f"{documents.DESIGN}/"):
            written.append(path)
            if len(written) == failing:
                if landed:
                    real(target, data)
                raise OSError(errno.ENOSPC, f"the disk at {lamp_arm} is full")
        real(target, data)

    monkeypatch.setattr(store, "write_atomic", replace)

    with pytest.raises(RecordError) as caught:
        store.save_record(lamp_arm, record)

    assert caught.value.message == "cannot be written: the system refused it (ENOSPC)"
    assert str(lamp_arm) not in str(caught.value)
    order = [PRODUCT, REQUIREMENTS, documents.part("LMP-0099").path, documents.decision_path(SOURCE_DECISION)]
    assert written[:failing] == order[:failing]  # then the roll-back's own writes
    assert record_files(lamp_arm) == before
    assert not (lamp_arm / store.TXN_JOURNAL).exists()
    assert store.read_record(lamp_arm).errors == []


# --- one writer at a time -----------------------------------------------------------------------------------


def test_a_save_where_the_state_folder_resolves_outside_the_project_gives_storage_path_refused(
    lamp_arm: Path, tmp_path: Path
) -> None:
    """PR #226 review r2, P1 (spec 003 FR-063): `.benchhand` is a link to a folder outside the project. A record
    transaction's lock path resolves outside, so it is refused with one storage.path_refused, changes no record
    file and creates nothing outside."""
    shutil.rmtree(lamp_arm / ".benchhand", ignore_errors=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (lamp_arm / ".benchhand").symlink_to(outside)
    before = tree(lamp_arm, documents.DESIGN)

    with pytest.raises(RecordError) as caught:
        store.save_document_text(lamp_arm, documents.ASSEMBLY, (lamp_arm / ASSEMBLY).read_text() + "\n")

    assert [(finding.code, finding.path) for finding in caught.value.findings()] == [
        ("storage.path_refused", LOCK_PATH)
    ]
    assert list(outside.iterdir()) == []
    assert tree(lamp_arm, documents.DESIGN) == before


def test_a_second_writer_is_refused_with_one_record_busy_and_writes_nothing(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-017: a child holds a transaction of two files mid-way, after its first write. A second transaction
    from this process waits out the project lock's bound, here shortened, and is refused with one record.busy
    naming the lock; it changes no record file and no transaction state, and the child then commits."""
    short_lock_wait(monkeypatch)
    writes = {
        REQUIREMENTS: changed_pair(lamp_arm)[REQUIREMENTS],
        INTERFACES: (lamp_arm / INTERFACES).read_text(),
    }
    with writer(lamp_arm, {"kind": "writes", "writes": writes, "stop_after": REQUIREMENTS}) as process:
        assert _line(process) == "stopped\n"
        before = tree(lamp_arm, documents.DESIGN) | tree(lamp_arm, store.TXN_FOLDER)

        with pytest.raises(RecordError) as caught:
            store.save_document_text(lamp_arm, documents.ASSEMBLY, (lamp_arm / ASSEMBLY).read_text() + "\n")

        after = tree(lamp_arm, documents.DESIGN) | tree(lamp_arm, store.TXN_FOLDER)
        assert finish(process).startswith("committed")

    assert [(finding.code, finding.path) for finding in caught.value.findings()] == [
        ("record.busy", LOCK_PATH)
    ]
    assert after == before
    assert (lamp_arm / REQUIREMENTS).read_text(encoding="utf-8") == writes[REQUIREMENTS]


@pytest.mark.parametrize("holder", ["allocate", "save_decision"])
def test_a_decision_id_is_allocated_under_the_project_lock_so_two_writers_never_share_one(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch, holder: str
) -> None:
    """FR-081's allocation, and the contention test of lead ruling 1 (bhn-6rao, spec 012 FR-005): a child writes a
    new decision, by a transaction that allocates its id or by save_decision, and stops before it commits. A
    transaction here that allocates an id waits for the project lock, so it allocates only once the child's
    decision is in place: the two ids differ, and each is held by one file."""
    plan = {
        "kind": holder,
        "writes": {},
        "stop_after": f"{documents.DECISIONS_DIR}/",
        "source": SOURCE_DECISION,
    }
    plan |= {"slug": "child-decision", "id": NEXT_FREE}
    waiting = wait_flagged(monkeypatch, "allocator")
    results: list[Any] = []

    def allocate() -> str:
        source = store.read_decision(lamp_arm, SOURCE_DECISION)
        with store.RecordTransaction(lamp_arm) as transaction:
            found = transaction.allocate_decision_id()
            front = source.front.model_copy(update={"id": found})
            transaction.write(
                *store.render_new_decision(dataclasses.replace(source, slug="this-one", front=front))
            )
        return found

    with writer(lamp_arm, plan) as process:
        assert _line(process) == "stopped\n"
        thread = run_in_thread("allocator", allocate, results)
        assert waiting.wait(WAIT)
        child = json.loads(finish(process).removeprefix("committed "))
        thread.join(WAIT)

    assert not thread.is_alive()
    [mine] = results
    assert child == NEXT_FREE and mine == "DR-012"
    names = sorted(path.name for path in (lamp_arm / documents.DECISIONS_DIR).glob("DR-01[12]-*.md"))
    assert names == ["DR-011-child-decision.md", "DR-012-this-one.md"]


def test_an_allocation_waits_for_a_boundary_writer_that_holds_the_project_lock(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Lead ruling 1 (bhn-6rao, spec 012 FR-005): spec 001's write boundary publishes a decision under the project
    lock. A transaction that allocates an id takes that lock first, so it waits while the boundary holds it and
    then allocates past the boundary's decision; it never takes the same id."""
    source = store.read_decision(lamp_arm, SOURCE_DECISION)
    front = source.front.model_copy(update={"id": NEXT_FREE})
    path, text = store.render_new_decision(dataclasses.replace(source, slug="boundary-decision", front=front))
    waiting_or_done = wait_flagged(monkeypatch, "allocator")
    results: list[Any] = []

    def allocate() -> str:
        try:
            with store.RecordTransaction(lamp_arm) as transaction:
                found = transaction.allocate_decision_id()
                mine = dataclasses.replace(
                    source, slug="this-one", front=source.front.model_copy(update={"id": found})
                )
                transaction.write(*store.render_new_decision(mine))
            return found
        finally:
            waiting_or_done.set()

    with writer(lamp_arm, {"path": path, "text": text}, _BOUNDARY) as process:
        assert _line(process) == "held\n"
        thread = run_in_thread("allocator", allocate, results)
        assert waiting_or_done.wait(WAIT)
        assert process.stdin is not None
        process.stdin.write("publish\n")
        process.stdin.flush()
        assert finish(process) == "written\n"
        thread.join(WAIT)

    assert not thread.is_alive() and results == ["DR-012"]
    names = sorted(path.name for path in (lamp_arm / documents.DECISIONS_DIR).glob("DR-01[12]-*.md"))
    assert names == ["DR-011-boundary-decision.md", "DR-012-this-one.md"]


def test_a_new_decision_id_that_is_taken_or_malformed_is_refused(lamp_arm: Path) -> None:
    """FR-005 and FR-081: under the lock, an existing id is refused, a malformed one too, and nothing is written."""
    before = record_files(lamp_arm)
    with store.RecordTransaction(lamp_arm) as transaction:
        with pytest.raises(RecordError) as taken:
            transaction.claim_decision_id("DR-004")
        with pytest.raises(RecordError) as malformed:
            transaction.claim_decision_id("DR-4")
        transaction.claim_decision_id(NEXT_FREE)
        assert transaction.allocate_decision_id() == "DR-012"  # past the claimed one

    assert codes(taken) == ["decision.duplicate"] and codes(malformed) == ["decision.file_name"]
    assert record_files(lamp_arm) == before


# --- recovery -----------------------------------------------------------------------------------------------


def test_a_writer_killed_after_its_first_write_is_rolled_back_by_the_next_store_open(lamp_arm: Path) -> None:
    """SC-017 and the bead's fourth criterion: a child killed after its first of two writes leaves the journal.
    A reader reports the transaction open and restores nothing; the next store open restores every file
    byte-identical and reports one record.transaction_recovered; then the record reads."""
    before = record_files(lamp_arm)
    interrupted(lamp_arm, changed_pair(lamp_arm), PRODUCT)
    assert record_files(lamp_arm) != before  # the first write landed

    assert transaction_codes(store.read_record(lamp_arm)) == ["record.transaction_open"]
    assert record_files(lamp_arm) != before  # a reader never restores
    recovered = store.recover(lamp_arm)

    assert [(finding.code, finding.severity.value, finding.path) for finding in recovered] == [
        ("record.transaction_recovered", "info", store.TXN_JOURNAL)
    ]
    assert record_files(lamp_arm) == before
    assert not (lamp_arm / store.TXN_JOURNAL).exists()
    assert store.read_record(lamp_arm).errors == []
    assert store.recover(lamp_arm) == []


def _unreadable_journal(journal: Path) -> None:
    journal.chmod(0o000)


def _stopped_removal(monkeypatch: pytest.MonkeyPatch, root: Path, step: str) -> None:
    """A transaction that removes the product, stopped as a kill would stop it at `step`: the transaction's own
    rollback never runs, so the journal is left for the next store open."""
    monkeypatch.setattr(store, "_roll_back", lambda *_: None)
    monkeypatch.setattr(store, step, _stop)
    with pytest.raises(OSError), store.RecordTransaction(root) as transaction:
        transaction.remove(PRODUCT)
    monkeypatch.undo()


def _stop(*_: Any) -> None:
    raise OSError(errno.EIO, "stopped")


@pytest.mark.parametrize("step", ["_write_target", "_bump_generation"], ids=["before-unlink", "after-unlink"])
def test_a_removal_stopped_before_its_commit_point_is_restored_by_the_next_store_open(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """S12: a removal's journal entry has an absent after-state; a stop before the journal is renamed away leaves
    the file restored by the next store open."""
    before = record_files(lamp_arm)
    _stopped_removal(monkeypatch, lamp_arm, step)
    assert (lamp_arm / store.TXN_JOURNAL).exists()

    assert [finding.code for finding in store.recover(lamp_arm)] == ["record.transaction_recovered"]
    assert record_files(lamp_arm) == before


def test_a_removal_stopped_after_its_commit_point_stays_removed(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stopped_removal(monkeypatch, lamp_arm, "_commit")

    assert store.recover(lamp_arm) == []
    assert not (lamp_arm / PRODUCT).exists()
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


def test_removing_an_absent_record_file_is_a_no_op(lamp_arm: Path) -> None:
    before = record_files(lamp_arm)
    with store.RecordTransaction(lamp_arm) as transaction:
        transaction.remove(documents.decision_path("DR-099-absent.md"))

    assert record_files(lamp_arm) == before
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


def _garbled_journal(journal: Path) -> None:
    journal.write_bytes(b"{not json")


def _journal_of_another_format(journal: Path) -> None:
    document = json.loads(journal.read_bytes())
    journal.write_text(json.dumps(document | {"format": "benchhand.record-txn.journal/3"}))


def _earlier_copy_of_another_length(journal: Path) -> None:
    document = json.loads(journal.read_bytes())
    document["entries"][0]["earlier"] = base64.b64encode(b"other bytes\n").decode("ascii")
    journal.write_text(json.dumps(document))


def _folder_without_a_manifest(journal: Path) -> None:
    journal.unlink()
    journal.mkdir()


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
@pytest.mark.parametrize(
    "spoil",
    [
        _unreadable_journal,
        _garbled_journal,
        _journal_of_another_format,
        _earlier_copy_of_another_length,
        _folder_without_a_manifest,
    ],
)
def test_a_journal_that_cant_be_restored_refuses_every_write(
    lamp_arm: Path, spoil: Callable[[Path], None]
) -> None:
    """The bead's fourth criterion, failing closed: a journal that can't be read or parsed, or holds an earlier
    copy of another length than it records, is never taken as absent. The next store open and every later write are refused with
    record.transaction_unrecoverable naming the journal, and no file changes."""
    interrupted(lamp_arm, changed_pair(lamp_arm), PRODUCT)
    journal = lamp_arm / store.TXN_JOURNAL
    spoil(journal)
    left = record_files(lamp_arm)
    try:
        with pytest.raises(RecordTransactionError) as on_open:
            store.recover(lamp_arm)
        with pytest.raises(RecordTransactionError) as on_write:
            store.save_document_text(lamp_arm, documents.ASSEMBLY, (lamp_arm / ASSEMBLY).read_text() + "\n")
    finally:
        if journal.is_file():
            journal.chmod(0o600)

    for caught in (on_open, on_write):
        assert caught.value.code == "record.transaction_unrecoverable"
        assert caught.value.path == store.TXN_JOURNAL
        assert str(lamp_arm) not in str(caught.value.findings())
    assert record_files(lamp_arm) == left
    assert os.path.lexists(journal)


def test_a_restore_target_replaced_by_a_link_outside_the_root_is_refused(
    lamp_arm: Path, tmp_path: Path
) -> None:
    """FR-080 and the bead's last criterion: after an interrupted transaction, its first target is replaced by a
    link to a file outside the root. The restore is refused with record.path_refused at that target, so the journal
    stays and writes are refused; the outside file is unchanged."""
    interrupted(lamp_arm, changed_pair(lamp_arm), PRODUCT)
    outside = tmp_path / "outside.yaml"
    outside.write_bytes(OUTSIDE_TEXT)
    (lamp_arm / PRODUCT).unlink()
    (lamp_arm / PRODUCT).symlink_to(outside)

    with pytest.raises(RecordTransactionError) as caught:
        store.recover(lamp_arm)

    assert [(finding.code, finding.path) for finding in caught.value.findings()] == [
        ("record.transaction_unrecoverable", store.TXN_JOURNAL),
        ("record.path_refused", PRODUCT),
    ]
    assert outside.read_bytes() == OUTSIDE_TEXT
    assert (lamp_arm / PRODUCT).is_symlink()
    assert (lamp_arm / store.TXN_JOURNAL).is_file()


# --- readers ------------------------------------------------------------------------------------------------


def test_a_read_while_another_process_holds_a_transaction_reports_it_open_and_no_validity(
    lamp_arm: Path,
) -> None:
    """The bead's fifth criterion: a child holds the lock mid-transaction, after its first write. A read reports
    record.transaction_open alone and no document; validate reports that one error; load_record raises it."""
    with writer(
        lamp_arm, {"kind": "writes", "writes": changed_pair(lamp_arm), "stop_after": PRODUCT}
    ) as process:
        assert _line(process) == "stopped\n"
        read = store.read_record(lamp_arm)
        findings = validate(lamp_arm)
        with pytest.raises(RecordTransactionError) as loaded:
            store.load_record(lamp_arm)
        finish(process)

    assert transaction_codes(read) == ["record.transaction_open"] and len(read.errors) == 1
    assert read.product is None and read.requirements is None
    assert [(finding.code, finding.severity.value) for finding in findings] == [
        ("record.transaction_open", "error")
    ]
    assert loaded.value.code == "record.transaction_open"


def after_first_file(monkeypatch: pytest.MonkeyPatch, hook: Callable[[int], None]) -> None:
    """Run `hook(n)` right after the n-th read pass reads its first file, product.yaml."""
    read_document = store.read_document
    passes: list[int] = []

    def read_then_hook(root: Path, spec: documents.DocumentSpec) -> Any:
        document = read_document(root, spec)
        if spec == documents.PRODUCT:
            passes.append(len(passes) + 1)
            hook(passes[-1])
        return document

    monkeypatch.setattr(store, "read_document", read_then_hook)


def test_a_transaction_that_commits_after_the_first_file_gives_one_state_of_the_pair(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bead's sixth criterion: after the reader's first file, a transaction changes product.yaml and
    requirements.yaml and commits. The read gives the old pair or the new pair, never one of each."""
    old = pair_of(store.read_record(lamp_arm))
    texts = changed_pair(lamp_arm)
    after_first_file(monkeypatch, lambda n: commit(lamp_arm, texts) if n == 1 else None)

    read = store.read_record(lamp_arm)

    assert read.errors == []
    assert pair_of(read) in (old, ("ISO 2768-f", "changed"))
    assert pair_of(read) == ("ISO 2768-f", "changed")  # the second pass read the committed state


def test_a_transaction_that_only_starts_after_the_first_file_gives_it_open_or_the_old_pair(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bead's seventh criterion: after the reader's first file, a writer thread writes its journal, bumps the
    generation and stops, holding the lock. The read gives record.transaction_open or the old pair, never a mix."""
    old = pair_of(store.read_record(lamp_arm))
    texts = changed_pair(lamp_arm)
    started, release = threading.Event(), threading.Event()
    real = store._bump_generation

    def bump(folder: Path) -> None:
        real(folder)
        if threading.current_thread().name == "writer" and not started.is_set():
            started.set()  # its journal is written and the generation bumped; no target is written yet
            assert release.wait(WAIT)

    monkeypatch.setattr(store, "_bump_generation", bump)
    results: list[Any] = []

    def start(n: int) -> None:
        if n == 1:
            run_in_thread("writer", lambda: commit(lamp_arm, texts), results)
            assert started.wait(WAIT)

    after_first_file(monkeypatch, start)
    try:
        read = store.read_record(lamp_arm)
    finally:
        release.set()
    for thread in threading.enumerate():
        if thread.name == "writer":
            thread.join(WAIT)

    assert results == [None]
    if transaction_codes(read):
        assert transaction_codes(read) == ["record.transaction_open"] and len(read.errors) == 1
    else:
        assert pair_of(read) == old
    assert transaction_codes(read) == ["record.transaction_open"]  # the second pass found the journal


def test_a_transaction_that_commits_on_every_pass_gives_one_read_inconsistent_and_no_validity(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bead's eighth criterion: a transaction commits after the first file of every read pass. The read gives
    exactly one record.read_inconsistent and no document, and validate that one error."""
    texts = [changed_pair(lamp_arm, "first"), changed_pair(lamp_arm, "second")]
    commits: list[int] = []

    def commit_each_pass(n: int) -> None:
        commits.append(n)
        commit(lamp_arm, texts[len(commits) % 2])

    after_first_file(monkeypatch, commit_each_pass)

    read = store.read_record(lamp_arm)
    findings = validate(lamp_arm)

    assert transaction_codes(read) == ["record.read_inconsistent"] and len(read.errors) == 1
    assert read.product is None
    assert [(finding.code, finding.severity.value) for finding in findings] == [
        ("record.read_inconsistent", "error")
    ]
    assert commits == [1, 2, 3, 4]  # two passes for the read, two for validate's


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes into a read-only folder")
def test_a_read_of_a_copy_whose_machine_folder_is_read_only_succeeds_and_creates_nothing(
    lamp_arm: Path,
) -> None:
    """The bead's ninth criterion: a reader takes no lock and needs no write access. With .benchhand/ and all in it
    read-only, the record reads and validates as before, and no file or folder is made."""
    expected = validate(lamp_arm)
    store.recover(lamp_arm)  # .benchhand/ holds the lock files a writer leaves
    machine = lamp_arm / ".benchhand"
    folders = [machine, *(path for path in machine.rglob("*") if path.is_dir())]
    before = sorted(lamp_arm.rglob("*"))
    for folder in folders:
        folder.chmod(0o555)
    try:
        read = store.read_record(lamp_arm)
        findings = validate(lamp_arm)
    finally:
        for folder in reversed(folders):
            folder.chmod(0o755)

    assert transaction_codes(read) == []
    assert findings == expected
    assert sorted(lamp_arm.rglob("*")) == before


def test_a_read_of_a_project_with_no_machine_folder_creates_none(lamp_arm: Path) -> None:
    store.read_record(lamp_arm)
    validate(lamp_arm)
    assert not (lamp_arm / ".benchhand").exists()


# --- round 1: durability of new folders ---------------------------------------------------------------------


def test_a_new_folder_is_flushed_into_its_parent_before_the_first_replace_and_the_journal_delete(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-081's durability (PR #184 review r1, P1): on a project with no .benchhand/, a transaction writes a file
    into a part folder it creates. Every flush and rename is noted. The project, .benchhand/'s parent, and
    .benchhand/, record-txn/'s parent, are flushed before the first target is replaced; design/parts/, the new part
    folder's parent, before the journal is deleted."""
    part = documents.part("LMP-0099").path
    text = (lamp_arm / documents.part("LMP-0001").path).read_text(encoding="utf-8")
    events = flush_and_rename_events(monkeypatch)
    assert not (lamp_arm / ".benchhand").exists() and not (lamp_arm / part).parent.exists()

    commit(lamp_arm, {part: text})

    def flushed(path: Path) -> int:
        status = path.stat()
        return events.index(("fsync", (status.st_dev, status.st_ino)))

    first_replace = events.index(("rename", Path(part).name))
    [deleted] = [
        index
        for index, (kind, name) in enumerate(events)
        if kind == "rename" and str(name).startswith(store._DISCARD_PREFIX)
    ]
    assert flushed(lamp_arm) < first_replace
    assert flushed(lamp_arm / ".benchhand") < first_replace
    assert first_replace < deleted
    assert flushed(lamp_arm / documents.PARTS_DIR) < deleted
    assert (lamp_arm / part).read_text(encoding="utf-8") == text


# --- round 1: live contention waits out the lock's bound, then is record.busy ----------------------------------


def test_a_save_that_meets_a_live_flow_transaction_is_refused_with_one_record_busy(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SC-017 (PR #184 review r1, medium): a child holds a transaction of product.yaml, a flow effect target,
    mid-way, with the project lock and its journal. A save of another file in a thread here waits out the lock's
    bound, here shortened, and is refused with exactly one record.busy; it changes no record file and no
    transaction state, and the child then commits."""
    short_lock_wait(monkeypatch)
    writes = {PRODUCT: changed_pair(lamp_arm)[PRODUCT]}
    results: list[Any] = []

    def save() -> list[Any]:
        return store.save_document_text(
            lamp_arm, documents.ASSEMBLY, (lamp_arm / ASSEMBLY).read_text() + "\n"
        )

    with writer(lamp_arm, {"kind": "writes", "writes": writes, "stop_after": PRODUCT}) as process:
        assert _line(process) == "stopped\n"
        before = tree(lamp_arm, documents.DESIGN) | tree(lamp_arm, store.TXN_FOLDER)
        thread = run_in_thread("saver", save, results)
        thread.join(WAIT)
        after = tree(lamp_arm, documents.DESIGN) | tree(lamp_arm, store.TXN_FOLDER)
        assert finish(process).startswith("committed")

    assert not thread.is_alive()
    assert len(results) == 1 and isinstance(results[0], RecordError)
    assert codes(results[0]) == ["record.busy"]
    assert after == before
    assert (lamp_arm / PRODUCT).read_text(encoding="utf-8") == writes[PRODUCT]


# --- round 1: the seam with spec 001's write boundary --------------------------------------------------------


def boundary_write(root: Path, text: str) -> tuple[WriteOutcome, dict[str, bytes | None], list[str]]:
    """One publication through the real write boundary: a decision and product.yaml's new `text`. It gives the
    outcome, the files the session read and the codes of its record journal settle. A session whose start
    refuses, such as a settle that meets a live record writer, read nothing: its refusal is the outcome."""
    with contextlib.ExitStack() as stack:
        try:
            session = stack.enter_context(WriteBoundary(root, FlowDecisionWriter()).write([PRODUCT]))
        except RecordError as refused:
            findings = tuple(refused.findings())
            return WriteOutcome(None, findings), {}, [finding.code for finding in findings]
        read = dict(session.state.files)
        settled = [finding.code for finding in session.state.records]
        outcome = session.commit(store.read_decision(root, SOURCE_DECISION), {PRODUCT: text})
    return outcome, read, settled


def test_the_boundary_settles_a_killed_record_writers_journal_before_it_reads_and_its_write_survives(
    lamp_arm: Path,
) -> None:
    """PR #184 review r1, P1 (spec 001 FR-061 with 005 FR-081): a record writer is killed after its first write,
    product.yaml. A boundary publication then reads product.yaml as it was before that writer, publishes its own
    text, and leaves no journal, so no later store open puts older bytes over the publication."""
    before = record_files(lamp_arm)
    interrupted(lamp_arm, changed_pair(lamp_arm), PRODUCT)
    assert record_files(lamp_arm) != before
    flow_text = before[PRODUCT].decode() + "# moved by the flow\n"

    outcome, read, settled = boundary_write(lamp_arm, flow_text)

    assert read[PRODUCT] == before[PRODUCT]
    assert settled == ["record.transaction_recovered"]
    assert outcome.written and outcome.findings == ()
    assert not (lamp_arm / store.TXN_JOURNAL).exists()
    assert store.recover(lamp_arm) == []
    assert (lamp_arm / PRODUCT).read_text(encoding="utf-8") == flow_text
    assert (lamp_arm / REQUIREMENTS).read_bytes() == before[REQUIREMENTS]


def test_the_boundary_refuses_to_publish_over_a_record_journal_it_cant_restore(lamp_arm: Path) -> None:
    """PR #184 review r1, P1, failing closed: after a killed record writer, its journal is garbled. A
    boundary publication is refused with record.transaction_unrecoverable naming the journal; no commit is
    published, no file changes and the journal stays."""
    interrupted(lamp_arm, changed_pair(lamp_arm), PRODUCT)
    _garbled_journal(lamp_arm / store.TXN_JOURNAL)
    left = record_files(lamp_arm)

    outcome, _, settled = boundary_write(lamp_arm, left[PRODUCT].decode() + "# moved by the flow\n")

    assert not outcome.written
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("record.transaction_unrecoverable", store.TXN_JOURNAL)
    ]
    assert settled == ["record.transaction_unrecoverable"]
    assert record_files(lamp_arm) == left
    assert (lamp_arm / store.TXN_JOURNAL).is_file()


def record_allocation(root: Path, slug: str) -> str:
    """A new decision through a record transaction that allocates its id; it gives the id."""
    source = store.read_decision(root, SOURCE_DECISION)
    with store.RecordTransaction(root) as transaction:
        found = transaction.allocate_decision_id()
        mine = dataclasses.replace(source, slug=slug, front=source.front.model_copy(update={"id": found}))
        transaction.write(*store.render_new_decision(mine))
    return found


def boundary_allocation(root: Path, slug: str) -> str | None:
    outcome, _, _ = boundary_write(root, (root / PRODUCT).read_text(encoding="utf-8") + f"# {slug}\n")
    assert outcome.findings == (), slug
    return outcome.decision_id


@pytest.mark.parametrize("first", ["record", "boundary"])
def test_the_boundary_and_a_record_transaction_share_one_decision_id_allocator(
    lamp_arm: Path, first: str
) -> None:
    """PR #184 review r1, P1 (spec 001 FR-061, spec 012 FR-005): the real write boundary and a record transaction
    that allocates take turns, each writer order, four decisions in all. Every decision gets the next id, each
    held by one file, and none is reused."""
    writers = {"record": record_allocation, "boundary": boundary_allocation}
    second = "boundary" if first == "record" else "record"
    order = [first, second, first, second]

    ids = [writers[name](lamp_arm, f"{name}-{turn}") for turn, name in enumerate(order)]

    assert ids == ["DR-011", "DR-012", "DR-013", "DR-014"]
    held = sorted(path.name[:6] for path in (lamp_arm / documents.DECISIONS_DIR).glob("DR-01[1-4]-*.md"))
    assert held == ids


# --- round 2: flushes and renames, noted ---------------------------------------------------------------------


def flush_and_rename_events(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    """Every `os.fsync`, by the device and inode of the folder or file flushed, and every `os.rename` or
    `os.replace`, by its new name, in order. On macOS the storage primitives flush by `os.fsync` here too."""
    events: list[tuple[str, Any]] = []
    real_fsync = os.fsync

    def fsync(fd: int) -> None:
        status = os.fstat(fd)
        events.append(("fsync", (status.st_dev, status.st_ino)))
        real_fsync(fd)

    def renaming(real: Callable[..., None]) -> Callable[..., None]:
        def renamed(source: Any, target: Any, **folders: Any) -> None:
            events.append(("rename", os.path.basename(str(target))))
            real(source, target, **folders)

        return renamed

    monkeypatch.delattr(fcntl, "F_FULLFSYNC", raising=False)
    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "rename", renaming(os.rename))
    monkeypatch.setattr(os, "replace", renaming(os.replace))
    return events


# --- round 2: the boundary meets a live record writer -----------------------------------------------------------


def test_a_boundary_publication_that_meets_a_live_record_writer_is_refused_with_one_storage_busy(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #184 review r2, medium (bhn-6rao): a child holds a record transaction of assembly.yaml mid-way, with the
    project lock and its journal. A publication through the real write boundary in a thread here waits out the
    lock's bound, here shortened, and is refused with exactly one storage.busy naming the lock; it publishes
    nothing and changes no file. The child then commits."""
    short_lock_wait(monkeypatch)
    writes = {ASSEMBLY: (lamp_arm / ASSEMBLY).read_text(encoding="utf-8") + "\n"}
    results: list[Any] = []

    def publish() -> tuple[WriteOutcome, dict[str, bytes | None], list[str]]:
        return boundary_write(lamp_arm, (lamp_arm / PRODUCT).read_text(encoding="utf-8") + "# flow\n")

    with writer(lamp_arm, {"kind": "writes", "writes": writes, "stop_after": ASSEMBLY}) as process:
        assert _line(process) == "stopped\n"
        before = tree(lamp_arm, documents.DESIGN) | tree(lamp_arm, store.TXN_FOLDER)
        thread = run_in_thread("boundary", publish, results)
        thread.join(WAIT)
        after = tree(lamp_arm, documents.DESIGN) | tree(lamp_arm, store.TXN_FOLDER)
        assert finish(process).startswith("committed")

    assert not thread.is_alive()
    assert len(results) == 1 and isinstance(results[0], tuple), results
    outcome, _, settled = results[0]
    assert not outcome.written
    assert [(finding.code, finding.path) for finding in outcome.findings] == [("storage.busy", LOCK_PATH)]
    assert settled == ["storage.busy"]
    assert after == before
    assert (lamp_arm / ASSEMBLY).read_text(encoding="utf-8") == writes[ASSEMBLY]


# --- rounds 2 and 3: the shared allocator under real contention, each lock order forced ----------------------

_CONTENDER = r"""
import dataclasses, fcntl, json, sys
from pathlib import Path

from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decision_writer import FlowDecisionWriter
from benchhand_core.record import documents, store

root, plan = Path(sys.argv[1]), json.loads(sys.argv[2])
source = store.read_decision(root, plan["source"])
product = documents.PRODUCT.path
real_flock = fcntl.flock
said = []

def flock(fd, operation):
    # a lock another writer holds: say `blocked` once a turn as this writer waits, so the parent knows it contends
    try:
        return real_flock(fd, operation)
    except BlockingIOError:
        if not said:
            said.append(True)
            print("blocked", flush=True)
        raise

fcntl.flock = flock
turn = 0
while sys.stdin.readline() == "go\n":  # one turn per line; the parent closes the input at the end
    said.clear()
    slug = f"{plan['kind']}-{turn}"
    turn += 1
    if plan["kind"] == "record":
        with store.RecordTransaction(root) as transaction:
            print("held", flush=True)
            assert sys.stdin.readline() == "proceed\n"
            key = transaction.allocate_decision_id()
            mine = dataclasses.replace(source, slug=slug, front=source.front.model_copy(update={"id": key}))
            transaction.write(*store.render_new_decision(mine))
    else:
        with WriteBoundary(root, FlowDecisionWriter()).write([product]) as session:
            print("held", flush=True)
            assert sys.stdin.readline() == "proceed\n"
            text = session.state.files[product].decode() + f"# {slug}\n"
            outcome = session.commit(source, {product: text})
        if outcome.findings:
            print("refused " + " ".join(finding.code for finding in outcome.findings), flush=True)
            sys.exit(1)
        key = outcome.decision_id
    print("done " + json.dumps(key), flush=True)
"""
"""A contender: for each `go` line it reads, it makes one new decision, through a record transaction that
allocates or through the real write boundary. It says `blocked` when the project lock is held by another writer and
it waits for it, `held` once it holds the lock, then waits for `proceed` before it allocates, and says `done` with
the id once the lock is released."""


def _send(process: subprocess.Popen[str], line: str) -> None:
    assert process.stdin is not None
    process.stdin.write(line)
    process.stdin.flush()


def _release_turn(process: subprocess.Popen[str]) -> None:
    """Release `process` for one turn: it then takes the project lock, or says `blocked` and waits for it."""
    _send(process, "go\n")


@pytest.mark.parametrize("first", ["record", "boundary"])
def test_a_record_writer_and_the_boundary_in_either_forced_lock_order_never_share_a_decision_id(
    lamp_arm: Path, first: str
) -> None:
    """PR #184 review r2, P2, r3 and r4 (spec 001 FR-061, spec 012 FR-005): a record writer and the real write
    boundary, each in its own process, take the project lock in turns, `first` first, four decisions in all. Each
    order and each overlap is forced, not left to start-up or timing: a writer that holds the lock allocates only
    once the next one says it is `blocked` on that lock, so the two always contend and the next takes the lock
    only after the holder released it. Every decision gets the next id, held by one file, and none is reused."""
    second = "boundary" if first == "record" else "record"
    order = [first, second, first, second]
    with contextlib.ExitStack() as stack:
        processes = {}
        for kind in (first, second):
            plan = {"kind": kind, "source": SOURCE_DECISION}
            command = [sys.executable, "-c", _CONTENDER, str(lamp_arm), json.dumps(plan)]
            process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
            stack.callback(process.wait, WAIT)
            stack.callback(lambda process=process: process.poll() is None and process.kill())
            processes[kind] = process
        _release_turn(processes[order[0]])
        assert _line(processes[order[0]]) == "held\n"
        ids = []
        for turn, kind in enumerate(order):
            following = order[turn + 1] if turn + 1 < len(order) else None
            if following is not None:
                _release_turn(processes[following])
                assert _line(processes[following]) == "blocked\n", (turn + 1, following)  # on `kind`'s lock
            _send(processes[kind], "proceed\n")
            line = _line(processes[kind])
            assert line.startswith("done "), (turn, kind, line)
            ids.append(json.loads(line.removeprefix("done ")))
            if following is not None:
                assert _line(processes[following]) == "held\n", (turn + 1, following)
        for process in processes.values():
            assert process.stdin is not None
            process.stdin.close()
            assert process.wait(WAIT) == 0

    assert ids == ["DR-011", "DR-012", "DR-013", "DR-014"]
    held = sorted(path.name[:6] for path in (lamp_arm / documents.DECISIONS_DIR).glob("DR-01[1-9]-*.md"))
    assert held == ids
    assert store.read_record(lamp_arm).errors == []


# --- round 3: a restore found already done is flushed before the journal is deleted -------------------------


def fsync_fails_after(monkeypatch: pytest.MonkeyPatch, change: str, name: str) -> list[str]:
    """The first `os.fsync` after the `os.replace` onto, or the `os.unlink` of, the file `name` raises EIO, as a
    recovery killed between its namespace change and that change's flush stops there. It gives what failed."""
    armed: list[str] = []
    failed: list[str] = []
    real_fsync, real_change = os.fsync, getattr(os, change)

    def changed(*args: Any, **kwargs: Any) -> None:
        real_change(*args, **kwargs)
        if os.path.basename(str(args[1] if change == "replace" else args[0])) == name:
            armed.append(name)

    def fsync(fd: int) -> None:
        if armed:
            failed.append(armed.pop())
            raise OSError(errno.EIO, "the flush failed")
        real_fsync(fd)

    monkeypatch.delattr(
        fcntl, "F_FULLFSYNC", raising=False
    )  # macOS: the storage primitives flush by os.fsync
    monkeypatch.setattr(os, change, changed)
    monkeypatch.setattr(os, "fsync", fsync)
    return failed


def _part_target(root: Path) -> tuple[dict[str, str], str, str]:
    """A new part file, absent before its transaction, which a roll-back removes by `os.unlink`."""
    part = documents.part("LMP-0099").path
    text = (root / documents.part("LMP-0001").path).read_text(encoding="utf-8")
    return {part: text}, part, "unlink"


def _product_target(root: Path) -> tuple[dict[str, str], str, str]:
    """product.yaml, whose earlier bytes a roll-back puts back by `os.replace`."""
    return changed_pair(root), PRODUCT, "replace"


_LINKED = f"{documents.DESIGN}/linked.yaml"
_LINKED_FILE = "notes/linked.yaml"


def _linked_target(root: Path) -> tuple[dict[str, str], str, str]:
    """PR #242 review r1, P1: a record path that is a link to a file in another folder of the project,
    notes/linked.yaml, whose earlier bytes a roll-back puts back there by `os.replace`. Its record path's folder
    chain, design/, isn't the folder that holds it."""
    (root / "notes").mkdir()
    (root / _LINKED_FILE).write_text("earlier\n", encoding="utf-8")
    (root / _LINKED).symlink_to(Path("..") / _LINKED_FILE)
    return {_LINKED: "changed\n"}, _LINKED_FILE, "replace"


def project_files(root: Path) -> dict[str, bytes]:
    """Every file of the project outside `.benchhand/`, with its bytes."""
    return {path: data for path, data in tree(root).items() if not path.startswith(".benchhand/")}


@pytest.mark.parametrize(
    "target",
    [_product_target, _part_target, _linked_target],
    ids=["earlier-bytes", "absent-before", "linked-elsewhere"],
)
def test_a_restore_a_killed_recovery_left_unflushed_has_its_folder_flushed_before_the_journal_is_retired(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch, target: Callable[[Path], tuple[dict[str, str], str, str]]
) -> None:
    """FR-081's durability (PR #184 review r3, P1): a writer is killed after its first write, and the recovery
    that follows puts the target back, by a rename of its earlier bytes or an unlink of a file it created, then
    fails before it flushes that change. The target is as it was in memory only, and the journal stays. The next
    recovery finds it so and changes nothing, yet flushes the target's folder before it retires the journal, so
    no power loss brings the uncommitted target back with no journal left to undo it. The folder is that of the
    file the record path resolves to (PR #242 review r1, P1)."""
    writes, path, change = target(lamp_arm)
    before = project_files(lamp_arm)
    interrupted(lamp_arm, writes, path)
    assert project_files(lamp_arm) != before

    with monkeypatch.context() as patched:
        failed = fsync_fails_after(patched, change, Path(path).name)
        with pytest.raises(RecordTransactionError) as caught:
            store.recover(lamp_arm)
    assert failed == [Path(path).name]
    assert caught.value.code == "record.transaction_unrecoverable"
    assert project_files(lamp_arm) == before  # put back, but not yet flushed
    assert (lamp_arm / store.TXN_JOURNAL).is_file()

    events = flush_and_rename_events(monkeypatch)
    recovered = store.recover(lamp_arm)

    assert [finding.code for finding in recovered] == ["record.transaction_recovered"]
    assert not [event for event in events if event == ("rename", Path(path).name)]  # nothing left to change
    [deleted] = [
        index
        for index, (kind, name) in enumerate(events)
        if kind == "rename" and str(name).startswith(store._DISCARD_PREFIX)
    ]
    flushed = {event[1] for event in events[:deleted] if event[0] == "fsync"}
    status = (lamp_arm / path).parent.stat()
    assert (status.st_dev, status.st_ino) in flushed
    assert project_files(lamp_arm) == before
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


# --- PR #242 review r1: one resolved destination for each staged record path --------------------------------


def test_two_record_paths_that_resolve_to_one_file_are_refused_before_anything_is_written(
    lamp_arm: Path,
) -> None:
    """P1 (FR-080): design/alias.yaml is a link to product.yaml. A transaction that stages both is refused with
    `record.path_refused` at the second, and no file changes, rather than two writes collapsing into one."""
    alias = f"{documents.DESIGN}/alias.yaml"
    (lamp_arm / alias).symlink_to(Path(PRODUCT).name)
    texts = changed_pair(lamp_arm)
    before = project_files(lamp_arm)

    with pytest.raises(RecordError) as caught, store.RecordTransaction(lamp_arm) as transaction:
        transaction.write(PRODUCT, texts[PRODUCT])
        transaction.write(alias, "# another text\n")

    [finding] = caught.value.findings()
    assert (finding.code, finding.path) == ("record.path_refused", alias)
    assert project_files(lamp_arm) == before
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


def test_a_write_built_from_bytes_an_editor_has_since_saved_over_is_refused_and_nothing_is_written(
    lamp_arm: Path,
) -> None:
    """ADR-0026's editor save: the caller read product.yaml, an editor saved it, then the transaction exits. The
    bytes at the snapshot aren't the ones the new text was built from, so it refuses with `record.changed_on_disk`
    and the editor's save stays; with the bytes unchanged, the same write lands."""
    source = (lamp_arm / PRODUCT).read_bytes()
    texts = changed_pair(lamp_arm)
    saved = source + b"# saved by an editor\n"
    before: dict[str, bytes] = {}

    with pytest.raises(RecordError) as caught, store.RecordTransaction(lamp_arm) as transaction:
        transaction.write(PRODUCT, texts[PRODUCT], expect=source)
        transaction.write(REQUIREMENTS, texts[REQUIREMENTS])
        (lamp_arm / PRODUCT).write_bytes(saved)
        before = project_files(lamp_arm)

    assert [(finding.code, finding.path) for finding in caught.value.findings()] == [
        ("record.changed_on_disk", PRODUCT)
    ]
    assert project_files(lamp_arm) == before
    assert not (lamp_arm / store.TXN_JOURNAL).exists()

    with store.RecordTransaction(lamp_arm) as transaction:
        transaction.write(PRODUCT, texts[PRODUCT], expect=saved)
    assert (lamp_arm / PRODUCT).read_text(encoding="utf-8") == texts[PRODUCT]


def test_a_record_path_linked_to_the_project_lock_is_refused_and_the_lock_is_left_alone(
    lamp_arm: Path,
) -> None:
    """P1 (FR-080): design/x is a link to .benchhand/lock. A write to it is refused with `record.path_refused`
    before anything is journalled, so a record write never replaces the lock another writer holds."""
    store.recover(lamp_arm)  # makes the lock file
    lock = lamp_arm / LOCK_PATH
    held = (lock.stat().st_ino, lock.read_bytes())
    (lamp_arm / documents.DESIGN / "x").symlink_to(Path("..") / LOCK_PATH)

    with pytest.raises(RecordError) as caught, store.RecordTransaction(lamp_arm) as transaction:
        transaction.write(f"{documents.DESIGN}/x", "replaced\n")

    [finding] = caught.value.findings()
    assert (finding.code, finding.path) == ("record.path_refused", f"{documents.DESIGN}/x")
    assert (lock.stat().st_ino, lock.read_bytes()) == held
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


@pytest.mark.parametrize("path", [LOCK_PATH, ".benchhand/flow/settled/x"])
def test_a_state_folder_path_is_refused(lamp_arm: Path, path: str) -> None:
    """A transaction writes record files only: a path under `.benchhand/` is refused before anything is written."""
    before = project_files(lamp_arm)

    with pytest.raises(ValueError), store.RecordTransaction(lamp_arm) as transaction:
        transaction.write(path, "replaced\n")

    assert project_files(lamp_arm) == before
    assert path == LOCK_PATH or not (lamp_arm / path).exists()


@pytest.mark.parametrize("sealed", ["versions", "checks"])
def test_a_record_path_linked_into_a_sealed_folder_is_refused_and_the_sealed_file_is_unchanged(
    lamp_arm: Path, sealed: str
) -> None:
    """PR #243 review r3: design/x links to a file under hw/versions/ or hw/checks/. Saving through it is
    refused with `record.path_refused` before anything is journalled, so a sealed file is never rewritten."""
    target = lamp_arm / documents.LEGACY / sealed / "v9" / "product.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("sealed: true\n", encoding="utf-8")
    (lamp_arm / documents.DESIGN / "x").symlink_to(Path("..") / target.relative_to(lamp_arm))

    with pytest.raises(RecordError) as caught, store.RecordTransaction(lamp_arm) as transaction:
        transaction.write(f"{documents.DESIGN}/x", "replaced\n")

    [finding] = caught.value.findings()
    assert (finding.code, finding.path) == ("record.path_refused", f"{documents.DESIGN}/x")
    assert target.read_text(encoding="utf-8") == "sealed: true\n"
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


# --- PR #242 review r2 ----------------------------------------------------------------------------------------


def test_a_record_path_into_the_folder_benchhand_links_to_is_refused_and_the_lock_is_left_alone(
    lamp_arm: Path,
) -> None:
    """P1 (FR-080): .benchhand is a link to state/, a folder of the project, so the lock is opened at state/lock.
    design/x is a link to state/lock; a write to it is refused with `record.path_refused` before anything is
    journalled, though its path doesn't name .benchhand/."""
    (lamp_arm / "state").mkdir()
    (lamp_arm / ".benchhand").symlink_to("state")
    store.recover(lamp_arm)  # makes the lock file
    lock = lamp_arm / "state" / Path(LOCK_PATH).name
    held = (lock.stat().st_ino, lock.read_bytes())
    (lamp_arm / documents.DESIGN / "x").symlink_to(Path("..") / "state" / lock.name)

    with pytest.raises(RecordError) as caught, store.RecordTransaction(lamp_arm) as transaction:
        transaction.write(f"{documents.DESIGN}/x", "replaced\n")

    [finding] = caught.value.findings()
    assert (finding.code, finding.path) == ("record.path_refused", f"{documents.DESIGN}/x")
    assert (lock.stat().st_ino, lock.read_bytes()) == held
    assert not (lamp_arm / store.TXN_JOURNAL).exists()


def test_a_recovery_whose_journalled_file_now_resolves_to_another_file_is_refused_and_touches_neither(
    lamp_arm: Path,
) -> None:
    """P1 (FR-081): a writer is killed after it replaced product.yaml, and product.yaml is then replaced by a link
    to notes/other.yaml, which holds the bytes the writer left in product.yaml, so the byte-conflict check would
    allow a rollback onto it. The recovery resolves the journalled destination once more, finds another file, and
    refuses with `record.transaction_unrecoverable`: the other file and the link are untouched, and the journal
    stays."""
    writes = changed_pair(lamp_arm)
    interrupted(lamp_arm, writes, PRODUCT)
    (lamp_arm / "notes").mkdir()
    other = lamp_arm / "notes" / "other.yaml"
    other.write_text(writes[PRODUCT], encoding="utf-8")
    (lamp_arm / PRODUCT).unlink()
    (lamp_arm / PRODUCT).symlink_to(Path("..") / "notes" / other.name)
    before = project_files(lamp_arm)

    with pytest.raises(RecordTransactionError) as caught:
        store.recover(lamp_arm)

    assert caught.value.code == "record.transaction_unrecoverable"
    assert project_files(lamp_arm) == before
    assert other.read_text(encoding="utf-8") == writes[PRODUCT]
    assert (lamp_arm / PRODUCT).is_symlink()
    assert (lamp_arm / store.TXN_JOURNAL).is_file()


# --- round 3: a journal refusal is the boundary's one result ------------------------------------------------


def exhaust_decision_ids(root: Path) -> None:
    """Give the project a decision DR-999, so the next allocation would refuse with decision.ids_exhausted."""
    source = store.read_decision(root, SOURCE_DECISION)
    last = dataclasses.replace(source, slug="last", front=source.front.model_copy(update={"id": "DR-999"}))
    path, text = store.render_new_decision(last)
    (root / path).write_text(text, encoding="utf-8")
    with pytest.raises(RecordError) as exhausted:
        store.next_decision_id(root)
    assert codes(exhausted) == ["decision.ids_exhausted"]


def test_leftover_legacy_flow_commits_do_not_affect_decision_id_allocation(lamp_arm: Path) -> None:
    """Superseded by security cut S26 (bead bhn-5wqf.26): the allocator reads decision files only, so a
    `.benchhand/flow/commits/DR-999` entry left by an old build neither moves nor exhausts the ids."""
    commits = lamp_arm / ".benchhand" / "flow" / "commits"
    commits.mkdir(parents=True)
    (commits / "DR-999").mkdir()

    assert store.next_decision_id(lamp_arm) == NEXT_FREE

    (commits / "DR-999").rmdir()
    commits.rmdir()
    commits.write_text("not a folder\n", encoding="utf-8")

    assert store.next_decision_id(lamp_arm) == NEXT_FREE


def session_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each record journal settle, snapshot read and decision-id allocation a write session runs, by its name."""
    ran: list[str] = []
    for name in ("settle_journal", "read_confined"):
        real = getattr(boundary_module, name)

        def spy(*args: Any, _real: Callable[..., Any] = real, _name: str = name, **kwargs: Any) -> Any:
            ran.append(_name)
            return _real(*args, **kwargs)

        monkeypatch.setattr(boundary_module, name, spy)
    real_allocate = store.RecordTransaction.allocate_decision_id

    def allocate(self: store.RecordTransaction) -> str:
        ran.append("allocate_decision_id")
        return real_allocate(self)

    monkeypatch.setattr(store.RecordTransaction, "allocate_decision_id", allocate)
    return ran


def test_a_publication_that_meets_a_live_record_writer_gives_storage_busy_before_it_reads_or_allocates(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #184 review r3, medium (spec 001 FR-061): the project's decision ids are exhausted, and a child holds a
    record transaction of assembly.yaml mid-way, with the project lock. A publication through the real write
    boundary waits out the lock's bound, here shortened, and gives exactly one storage.busy, not
    decision.ids_exhausted: the lock refuses first, and the session settles no journal, reads no file and
    allocates no decision id. Every file is byte-identical."""
    short_lock_wait(monkeypatch)
    exhaust_decision_ids(lamp_arm)
    writes = {ASSEMBLY: (lamp_arm / ASSEMBLY).read_text(encoding="utf-8") + "\n"}
    flow_text = (lamp_arm / PRODUCT).read_text(encoding="utf-8") + "# flow\n"
    ran = session_reads(monkeypatch)

    with writer(lamp_arm, {"kind": "writes", "writes": writes, "stop_after": ASSEMBLY}) as process:
        assert _line(process) == "stopped\n"
        before = tree(lamp_arm)
        outcome, read, settled = boundary_write(lamp_arm, flow_text)
        after = tree(lamp_arm)
        assert finish(process).startswith("committed")

    assert [(finding.code, finding.path) for finding in outcome.findings] == [("storage.busy", LOCK_PATH)]
    assert not outcome.written and read == {} and settled == ["storage.busy"]
    assert ran == []
    assert after == before
