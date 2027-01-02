# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one-path write and its recovery on open (design-v8.7 §5, One-path writes; §14 M2.2b, WB7 to WB9 and WB8a;
bead bhn-gp6tx.3) [V7-1, FI-1, C-14, C-40].

Each write runs as production runs it: :func:`write_one_path` under the project's store lock, on a project that
``project.open`` made. A kill is a real child process, forked, that stops itself with ``SIGKILL`` at a named fault
point; a pause makes the child wait at its fault point until the test has acted as the editor, so no case has timing
in it. The reopen is ``open_project``, with nothing cleaned up in between. An editor's rename-save replaces the path
with a new file; an in-place write goes through a descriptor the editor opened before."""

from __future__ import annotations

import ctypes
import errno
import json
import os
import shutil
import signal
import threading
import tomllib
from collections.abc import Callable, Collection
from pathlib import Path

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.store.result_schema import AdvanceReply, Kind, ResultRecord
from benchhand_core.project import onepath
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.onepath import OnePathResult, OnePathWrite, conflict, sha256_of, write_one_path
from benchhand_core.project.open import Opened, Refused, open_project
from benchhand_core.project.plan_records import result_too_large
from benchhand_core.project.slots import RECORD_CAP
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid
from benchhand_core.storage import atomic
from benchhand_core.storage.lock import hold_store_lock
from git_support import snapshot
from pause_support import wait_until_ready
from wait_support import poll

SPEC = "spec.md"
START = b"# Lamp\n\nA desk lamp.\n"
GOAL = b"# Lamp\n\nA desk lamp with a dimmer.\n"
EDITOR = b"# Lamp\n\nThe editor's save.\n"
SECOND = b"# Lamp\n\nThe second editor's save.\n"
IN_PLACE = b"written through the open file\n"
# The child of a fork runs only code the test process has already imported, and xdist's threads hold no lock it
# takes, so the fork warning of a multi-threaded process doesn't apply.
pytestmark = pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")
_WAIT_SECONDS = 30.0  # the bound on a wait for the child; a hung child fails the test, never a timing claim


# --- helpers ----------------------------------------------------------------------------------------------------


def _opened(result: Opened | Refused) -> Opened:
    assert isinstance(result, Opened), result
    return result


def _project(tmp_path: Path) -> Path:
    """A project with ``spec.md`` holding START, opened with init in the repository the open creates."""
    folder = tmp_path / "lamp"
    folder.mkdir()
    (folder / SPEC).write_bytes(START)
    _opened(open_project(folder, init=True))
    return folder


def _write(
    folder: Path,
    goal: bytes = GOAL,
    *,
    start: bytes | None = START,
    path: str = SPEC,
    limit: int | None = None,
) -> OnePathResult:
    """A one-path write under the project's store lock, as a write tool runs it, each read bounded by ``limit``."""
    store = find_store(folder)
    assert isinstance(store, Store)
    project_id = tomllib.loads((folder / "benchhand.toml").read_text())["project"]["id"]
    started = None if start is None else sha256_of(start)
    with hold_store_lock(store.common_dir, project_id):
        return write_one_path(folder, OnePathWrite(path, started, goal, limit=limit))


def _rename_save(path: Path, data: bytes) -> None:
    """An editor's save: a new file renamed over the path."""
    saved = path.with_name(f".{path.name}.editor")
    saved.write_bytes(data)
    os.rename(saved, path)


def _held(path: Path) -> int:
    """A descriptor an editor keeps on the file at ``path``, for an in-place write later."""
    return os.open(path, os.O_WRONLY | os.O_APPEND)


def _append(fd: int, data: bytes = IN_PLACE) -> None:
    os.write(fd, data)
    os.close(fd)


def _slots(folder: Path) -> list[Path]:
    """Every displaced file under ``.benchhand/recovered/``, in plan and attempt order."""
    found = (folder / ".benchhand" / "recovered").glob("*/*/*")
    return sorted(path for path in found if not path.parent.name.startswith("kept-"))


def _records(slot: Path) -> tuple[dict[str, object], dict[str, object] | None]:
    """A slot's record and its check record, None when it has none."""
    record = json.loads(slot.parent.with_suffix(".json").read_text())
    checked = slot.parent.with_suffix(".check.json")
    return record, json.loads(checked.read_text()) if checked.exists() else None


def _tmp_writes(folder: Path) -> list[Path]:
    return sorted((folder / ".benchhand" / "tmp").glob("write-*"))


def _codes(findings: Collection[object]) -> list[tuple[str, str]]:
    return [(finding.code, finding.severity.value) for finding in findings]  # type: ignore[attr-defined]


def _child(
    work: Callable[[], object], signals: Path, *, pause: Collection[str] = (), kill: str | None = None
) -> int:
    """Run ``work`` in a forked child under a fault hook. At each point of ``pause`` it writes ``<point>.ready`` in
    ``signals`` and waits for ``<point>.go``; at ``kill`` it stops itself with SIGKILL. Returns its pid."""
    signals.mkdir(exist_ok=True)
    pid = os.fork()
    if pid:
        return pid
    code = 0

    def hook(name: str) -> None:
        if name in pause:
            (signals / f"{name}.ready").touch()
            if not poll((signals / f"{name}.go").exists, _WAIT_SECONDS):
                os._exit(3)
        if name == kill:
            os.kill(os.getpid(), signal.SIGKILL)

    try:
        with fault_hook(hook):
            work()
    except BaseException:  # noqa: BLE001 - the child reports any failure by its exit code
        code = 1
    os._exit(code)


def _ready(signals: Path, point: str, pid: int) -> None:
    """Return once the child ``pid`` has written ``<point>.ready``; a child that left first fails the test."""
    wait_until_ready(
        signals / f"{point}.ready",
        lambda: bool(os.waitpid(pid, os.WNOHANG)[0]),
        lambda: f"the child left before {point}",
    )


def _release(signals: Path, point: str) -> None:
    (signals / f"{point}.go").touch()


def _killed(pid: int) -> None:
    _, status = os.waitpid(pid, 0)
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status


def _killed_write(folder: Path, point: str, signals: Path) -> None:
    """A write of GOAL over START killed at ``point``."""
    _killed(_child(lambda: _write(folder), signals, kill=point))


def _exited(pid: int) -> int:
    _, status = os.waitpid(pid, 0)
    assert os.WIFEXITED(status), status
    return os.WEXITSTATUS(status)


def _kept_goals(folder: Path) -> list[Path]:
    """Every installed goal a write kept beside its slots, ``recovered/<plan>/kept-<ulid>/<path>``."""
    return sorted((folder / ".benchhand" / "recovered").glob("*/kept-*/*"))


def _plan(folder: Path) -> Path:
    [tmp] = _tmp_writes(folder)
    return tmp / "plan.json"


def _make_folder(path: Path) -> None:
    """A checkout that replaces the file at ``path`` with a folder of one file."""
    path.unlink()
    path.mkdir()
    (path / "notes.txt").write_bytes(EDITOR)


def _open_waiting(
    folder: Path, signals: Path, writer: int, paused_at: str
) -> tuple[threading.Thread, list[Opened | Refused]]:
    """``open_project`` in a thread, which writes ``open.locking.ready`` in ``signals`` when it is about to wait for a
    store lock that the child ``writer``, paused at ``paused_at``, holds. Returns once the open waits for it: an open
    that never gets there fails the test, as it proves nothing about an open under contention. The writer is
    released and reaped then, so no child is left paused. A fork of the test process comes before the thread
    starts."""
    result: list[Opened | Refused] = []

    def run() -> None:
        def hook(point: str) -> None:
            if point == "open.locking":
                (signals / "open.locking.ready").touch()

        with fault_hook(hook):
            result.append(open_project(folder))

    thread = threading.Thread(target=run)
    thread.start()
    ready = signals / "open.locking.ready"
    poll(
        lambda: ready.exists() or not thread.is_alive(), _WAIT_SECONDS
    )  # an open that left waits for no lock
    if not ready.exists():
        _release(signals, paused_at)
        thread.join()
        _exited(writer)
        pytest.fail("the open never came to wait for the store lock the paused write holds")
    return thread, result


def _without_id(folder: Path) -> None:
    """An editor's save of ``benchhand.toml`` with its ``[project] id`` removed."""
    text = (folder / "benchhand.toml").read_text()
    _rename_save(
        folder / "benchhand.toml",
        "".join(line for line in text.splitlines(keepends=True) if not line.startswith("id = ")).encode(),
    )


def _install_exdev(monkeypatch: pytest.MonkeyPatch) -> None:
    """``.benchhand/tmp/`` on another file system than the path, ``.benchhand/recovered/`` on the same one: the
    goal's no-replace rename fails with ``EXDEV``."""
    real = atomic._load_rename_new()
    assert real is not None

    def rename(src_fd: int, src: bytes, dst_fd: int, dst: bytes) -> int:
        if src == b"goal":
            ctypes.set_errno(errno.EXDEV)
            return -1
        return real(src_fd, src, dst_fd, dst)

    monkeypatch.setattr(atomic, "_load_rename_new", lambda: rename)


def _no_rename(monkeypatch: pytest.MonkeyPatch) -> None:
    """A file system that refuses the no-replace rename's flag, as renameat2 without RENAME_NOREPLACE does."""

    def rename(src_fd: int, src: bytes, dst_fd: int, dst: bytes) -> int:
        ctypes.set_errno(errno.EINVAL)
        return -1

    monkeypatch.setattr(atomic, "_load_rename_new", lambda: rename)


def _links(path: Path) -> int:
    return os.stat(path).st_nlink


def _rename_exdev(monkeypatch: pytest.MonkeyPatch) -> None:
    """``.benchhand/recovered/`` on another file system than the path: the rename into a slot fails with
    ``EXDEV``."""
    real = os.rename

    def rename(src: object, dst: object, **kwargs: object) -> None:
        if kwargs.get("dst_dir_fd") is not None:  # only the rename into a slot goes by folder descriptors
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        real(src, dst, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "rename", rename)


# --- live writes ------------------------------------------------------------------------------------------------


def test_a_write_installs_the_goal_and_keeps_the_replaced_file_in_a_slot_with_its_records(
    tmp_path: Path,
) -> None:
    folder = _project(tmp_path)
    os.chmod(folder / SPEC, 0o640)

    result = _write(folder)

    assert (result.written, result.findings) == (True, ())
    assert (folder / SPEC).read_bytes() == GOAL
    assert (folder / SPEC).stat().st_mode & 0o777 == 0o640
    [slot] = _slots(folder)
    assert slot.read_bytes() == START
    record, checked = _records(slot)
    assert {
        key: record[key] for key in ("format", "path", "plan_kind", "direction", "start", "start_mode")
    } == {
        "format": "benchhand.slot/1",
        "path": SPEC,
        "plan_kind": "single",
        "direction": "resume",
        "start": sha256_of(START),
        "start_mode": 0o640,
    }
    assert record["start_held_by"] == "none"
    assert checked == {
        "format": "benchhand.slot-check/1",
        "sha256": sha256_of(START),
        "equals_start": True,
        "put_back": "none",
    }
    assert _tmp_writes(folder) == []


def test_an_editor_save_after_the_callers_read_is_a_conflict_and_keeps_the_editors_bytes(
    tmp_path: Path,
) -> None:
    folder = _project(tmp_path)
    _rename_save(folder / SPEC, EDITOR)

    result = _write(folder)

    assert result.written is False
    assert _codes(result.findings) == [("write.conflict", "error")]
    assert result.findings[0].path == SPEC
    assert (folder / SPEC).read_bytes() == EDITOR
    assert _slots(folder) == []
    assert _tmp_writes(folder) == []


def test_a_retry_whose_goal_is_already_there_succeeds_and_moves_nothing(tmp_path: Path) -> None:
    folder = _project(tmp_path)
    _write(folder)
    slots = _slots(folder)

    result = _write(folder)

    assert (result.written, result.findings) == (True, ())
    assert (folder / SPEC).read_bytes() == GOAL
    assert _slots(folder) == slots


def test_a_retry_that_finds_the_goal_an_earlier_write_installed_syncs_its_folder_before_the_plan_goes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that creates ``decisions/DR-001-dimmer.md`` moves the goal into place, then the sync of
    ``decisions/`` fails. The retry finds the goal there and installs nothing, yet syncs ``decisions/`` before it
    removes its own plan and replies that the edit landed, so no power loss takes back the file it reports."""
    folder = _project(tmp_path)
    path = "decisions/DR-001-dimmer.md"
    real_sync = atomic._sync

    def target_fails(fd: int) -> None:
        decisions = folder / "decisions"
        if (folder / path).is_file() and os.path.samestat(os.fstat(fd), os.stat(decisions)):
            raise OSError(errno.EIO, "injected")
        real_sync(fd)

    with monkeypatch.context() as patched:
        patched.setattr(atomic, "_sync", target_fails)
        with pytest.raises(OSError) as caught:
            _write(folder, start=None, path=path)
    assert caught.value.errno == errno.EIO
    assert (folder / path).read_bytes() == GOAL
    left = _tmp_writes(folder)

    events: list[object] = []
    decisions = os.stat(folder / "decisions")

    def recording(fd: int) -> None:
        real_sync(fd)
        events.append("decisions synced" if os.path.samestat(os.fstat(fd), decisions) else "other")

    real_finish = onepath._finish

    def finishing(tmp: Path, *, installed: bool) -> None:
        events.append("plan removed")
        real_finish(tmp, installed=installed)

    monkeypatch.setattr(atomic, "_sync", recording)
    monkeypatch.setattr(onepath, "_finish", finishing)
    result = _write(folder, start=None, path=path)

    assert (result.written, result.findings) == (True, ())
    assert (folder / path).read_bytes() == GOAL
    assert _tmp_writes(folder) == left  # the retry's own plan went; the failed write's waits for the open
    assert "decisions synced" in events[: events.index("plan removed")]


def test_a_one_path_retry_syncs_the_parent_of_a_folder_left_by_a_failed_mkdir_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that creates ``extra/deep/new.md`` makes ``extra/deep/``, and the sync of ``extra/`` that follows
    fails, so the write fails with ``deep/`` visible and no goal. The retry finds both folders there and makes
    neither, yet syncs ``extra/``, which names ``deep/``, before it installs the goal and removes its plan, so no
    power loss takes the folder the file it reports is in."""
    folder = _project(tmp_path)
    path = "extra/deep/new.md"
    real_sync = atomic._sync

    def extra_fails(fd: int) -> None:
        made = (folder / "extra" / "deep").is_dir() and not os.path.lexists(folder / path)
        if made and os.path.samestat(os.fstat(fd), os.stat(folder / "extra")):
            raise OSError(errno.EIO, "injected")
        real_sync(fd)

    with monkeypatch.context() as patched:
        patched.setattr(atomic, "_sync", extra_fails)
        with pytest.raises(OSError) as caught:
            _write(folder, start=None, path=path)
    assert caught.value.errno == errno.EIO
    assert (folder / "extra" / "deep").is_dir() and not os.path.lexists(folder / path)

    events: list[object] = []
    extra = os.stat(folder / "extra")

    def recording(fd: int) -> None:
        real_sync(fd)
        events.append("extra synced" if os.path.samestat(os.fstat(fd), extra) else "other")

    real_finish = onepath._finish

    def finishing(tmp: Path, *, installed: bool) -> None:
        events.append("plan removed")
        real_finish(tmp, installed=installed)

    monkeypatch.setattr(atomic, "_sync", recording)
    monkeypatch.setattr(onepath, "_finish", finishing)
    result = _write(folder, start=None, path=path)

    assert (result.written, result.findings) == (True, ())
    assert (folder / path).read_bytes() == GOAL
    assert "extra synced" in events[: events.index("plan removed")]


def test_a_write_that_creates_a_file_installs_it_and_one_an_editor_created_first_is_a_conflict(
    tmp_path: Path,
) -> None:
    folder = _project(tmp_path)

    created = _write(folder, start=None, path="decisions/DR-001-dimmer.md")
    (folder / "decisions" / "DR-002-base.md").write_bytes(EDITOR)
    taken = _write(folder, start=None, path="decisions/DR-002-base.md")

    assert (created.written, created.findings) == (True, ())
    assert (folder / "decisions" / "DR-001-dimmer.md").read_bytes() == GOAL
    assert _codes(taken.findings) == [("write.conflict", "error")]
    assert (folder / "decisions" / "DR-002-base.md").read_bytes() == EDITOR
    assert _slots(folder) == []


def test_an_editor_save_between_classification_and_the_rename_is_put_back_and_its_slot_keeps_its_name(
    tmp_path: Path,
) -> None:
    """Step 3: the displaced file differs from start, so it is linked back, and the path and the slot name one
    file [FI-1]."""
    folder = _project(tmp_path)

    def editor(point: str) -> None:
        if point == "classified":
            _rename_save(folder / SPEC, EDITOR)

    with fault_hook(editor):
        result = _write(folder)

    assert _codes(result.findings) == [("write.conflict", "error")]
    [slot] = _slots(folder)
    assert result.findings[0].message.endswith(
        f"kept in {slot.relative_to(folder)}; read it again and retry the edit"
    )
    assert (folder / SPEC).read_bytes() == EDITOR
    assert os.path.samefile(folder / SPEC, slot)
    assert _records(slot)[1] == {
        "format": "benchhand.slot-check/1",
        "sha256": sha256_of(EDITOR),
        "equals_start": False,
        "put_back": "linked",
    }


def test_an_editor_writing_through_a_descriptor_opened_before_the_write_is_named_write_recovered(
    tmp_path: Path,
) -> None:
    """Completion: the editor's in-place write after the install lands in the slot, and the reply names it."""
    folder = _project(tmp_path)
    fd = _held(folder / SPEC)

    def editor(point: str) -> None:
        if point == "installed":
            _append(fd)

    with fault_hook(editor):
        result = _write(folder)

    [slot] = _slots(folder)
    assert result.written is True
    assert _codes(result.findings) == [("write.recovered", "warning")]
    assert result.findings[0].path == slot.relative_to(folder).as_posix()
    assert (folder / SPEC).read_bytes() == GOAL
    assert slot.read_bytes() == START + IN_PLACE


@pytest.mark.parametrize("killed", [False, True], ids=["live", "killed"])
@pytest.mark.parametrize("point", ["installed", "goal.removed"], ids=["after-install", "in-cleanup"])
def test_a_renamed_goal_leaves_the_path_its_only_name_so_no_cleanup_removes_an_editors_save(
    tmp_path: Path, point: str, killed: bool
) -> None:
    """The install renames the goal to the path, so ``tmp/`` holds no second name of the file an editor writes into:
    at the install and where the cleanup used to check the goal's links, editor 1 writes into the path in place and
    editor 2 rename-saves over it, and they end as they would with no benchhand, live or on the reopen after a kill
    between the goal's removal and the plan's [FI-1]."""
    folder = _project(tmp_path)
    seen: list[tuple[int, bool]] = []

    def editors() -> None:
        [tmp] = _tmp_writes(folder)
        seen.append((_links(folder / SPEC), (tmp / "goal").exists()))
        _append(_held(folder / SPEC))
        _rename_save(folder / SPEC, SECOND)

    if killed:
        _killed_write(folder, point, tmp_path / "signals")
        editors()
        findings = _opened(open_project(folder)).findings
    else:
        with fault_hook(lambda name: editors() if name == point else None):
            findings = _write(folder).findings

    [slot] = _slots(folder)
    assert seen == [(1, False)]
    assert (folder / SPEC).read_bytes() == SECOND
    assert slot.read_bytes() == START
    assert _kept_goals(folder) == []
    assert _codes(findings) == ([("write.conflict", "warning")] if killed else [])
    assert _tmp_writes(folder) == []


@pytest.mark.parametrize("killed", [False, True], ids=["live", "killed"])
@pytest.mark.parametrize("point", ["installed", "goal.removed"], ids=["after-install", "in-cleanup"])
def test_a_linked_goal_keeps_its_other_name_so_an_edit_written_into_it_survives_a_later_save(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, point: str, killed: bool
) -> None:
    """With no no-replace rename, the goal is linked to the path from a name in ``recovered/`` that nothing removes:
    editor 1's in-place write into the path survives editor 2's rename-save, live or after a kill, and
    write.goal_kept names it [FI-1]."""
    folder = _project(tmp_path)
    _no_rename(monkeypatch)

    def editors() -> None:
        _append(_held(folder / SPEC))
        _rename_save(folder / SPEC, SECOND)

    if killed:
        _killed_write(folder, point, tmp_path / "signals")
        editors()
        findings = _opened(open_project(folder)).findings
    else:
        with fault_hook(lambda name: editors() if name == point else None):
            findings = _write(folder).findings

    [kept] = _kept_goals(folder)
    [slot] = _slots(folder)
    assert kept.read_bytes() == GOAL + IN_PLACE
    assert (folder / SPEC).read_bytes() == SECOND
    assert slot.read_bytes() == START
    kept_finding = [finding for finding in findings if finding.code == "write.goal_kept"]
    assert [(finding.severity.value, finding.path) for finding in kept_finding] == [
        ("info", kept.relative_to(folder).as_posix())
    ]
    assert _codes(findings) == [
        *([("write.conflict", "warning")] if killed else []),
        ("write.goal_kept", "info"),
    ]
    assert _tmp_writes(folder) == []


def test_a_linked_goal_is_installed_and_its_other_name_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _project(tmp_path)
    _no_rename(monkeypatch)

    result = _write(folder)

    [kept] = _kept_goals(folder)
    [slot] = _slots(folder)
    assert (result.written, _codes(result.findings)) == (True, [("write.goal_kept", "info")])
    assert (folder / SPEC).read_bytes() == GOAL
    assert os.path.samefile(folder / SPEC, kept)
    assert slot.read_bytes() == START
    assert _tmp_writes(folder) == []


def test_a_linked_goal_whose_name_an_editor_created_meanwhile_is_a_conflict_and_keeps_nothing_of_benchhands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The link fails, so the kept name was never installed: it holds only benchhand's goal, and it goes."""
    folder = _project(tmp_path)
    _no_rename(monkeypatch)
    created = folder / "decisions" / "DR-001-dimmer.md"

    def editor(point: str) -> None:
        if point == "goal.retired":
            created.parent.mkdir(exist_ok=True)
            created.write_bytes(EDITOR)

    with fault_hook(editor):
        result = _write(folder, start=None, path="decisions/DR-001-dimmer.md")

    assert (result.written, _codes(result.findings)) == (False, [("write.conflict", "error")])
    assert created.read_bytes() == EDITOR
    assert _kept_goals(folder) == []
    assert _tmp_writes(folder) == []


def test_killed_between_keeping_a_linked_goal_and_linking_it_open_leaves_the_path_empty_and_names_both_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The open can't tell whether the link happened and the user deleted the file since, so it puts nothing at the
    path: write.not_restored names the slot that keeps start, and write.goal_kept the kept name."""
    folder = _project(tmp_path)
    _no_rename(monkeypatch)
    _killed_write(folder, "goal.retired", tmp_path / "signals")

    opened = _opened(open_project(folder))

    [kept] = _kept_goals(folder)
    [slot] = _slots(folder)
    assert _codes(opened.findings) == [("write.not_restored", "warning"), ("write.goal_kept", "info")]
    assert slot.relative_to(folder).as_posix() in opened.findings[0].message
    assert opened.findings[1].path == kept.relative_to(folder).as_posix()
    assert kept.read_bytes() == GOAL
    assert not (folder / SPEC).exists()
    assert slot.read_bytes() == START
    assert _tmp_writes(folder) == []


@pytest.mark.parametrize(
    ("install", "point"), [("rename", "goal.renamed"), ("link", "goal.linked")], ids=["rename", "link"]
)
def test_killed_right_after_the_goal_is_published_a_deletion_of_the_path_stands_on_the_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, install: str, point: str
) -> None:
    """A kill after the rename or the link that installs the goal, before the ``installed`` marker, then the user
    deletes the file: the open links start back to nothing. The rename leaves no staged and no kept goal, so the
    install is known; a link leaves a kept name either way, so the open says it left the path empty."""
    folder = _project(tmp_path)
    if install == "link":
        _no_rename(monkeypatch)
    _killed_write(folder, point, tmp_path / "signals")
    assert (folder / SPEC).read_bytes() == GOAL
    (folder / SPEC).unlink()

    opened = _opened(open_project(folder))

    [slot] = _slots(folder)
    assert not (folder / SPEC).exists()
    assert slot.read_bytes() == START
    assert _codes(opened.findings) == (
        [] if install == "rename" else [("write.not_restored", "warning"), ("write.goal_kept", "info")]
    )
    assert _tmp_writes(folder) == []


def test_a_link_install_that_fails_gives_the_goal_its_staged_name_back_so_the_open_restores_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A link to the path that fails other than for a name an editor took leaves the plan; the goal is staged again,
    so the open knows that nothing was installed and links start back."""
    folder = _project(tmp_path)
    _no_rename(monkeypatch)
    real = os.link
    retired: list[str] = []

    def link(src: object, dst: object, **kwargs: object) -> None:
        if retired:  # the first link after the goal's staged name went: the one to the path
            retired.clear()
            raise OSError(errno.EIO, "Input/output error")
        real(src, dst, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "link", link)
    with fault_hook(lambda point: retired.append(point) if point == "goal.retired" else None):
        with pytest.raises(OSError, match="Input/output"):
            _write(folder)
    monkeypatch.setattr(os, "link", real)

    opened = _opened(open_project(folder))

    [slot] = _slots(folder)
    assert (opened.findings, _kept_goals(folder)) == ((), [])
    assert os.path.samefile(folder / SPEC, slot)
    assert _tmp_writes(folder) == []


def test_a_goal_that_cant_be_moved_to_the_path_links_the_displaced_file_back_and_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Install-side EXDEV: the rename into the slot worked, so the displaced file goes back to its path before the
    write refuses, and the slot keeps its name."""
    folder = _project(tmp_path)
    _install_exdev(monkeypatch)

    result = _write(folder)

    [slot] = _slots(folder)
    assert (result.written, _codes(result.findings)) == (False, [("write.cross_device", "error")])
    assert (folder / SPEC).read_bytes() == START
    assert os.path.samefile(folder / SPEC, slot)
    assert _tmp_writes(folder) == []


def test_a_linked_recovered_folder_is_path_outside_and_nothing_moves_through_it(tmp_path: Path) -> None:
    """``.benchhand/recovered/`` a link to a folder outside the project, before the write: its slot would land
    there, so the write refuses and moves nothing (bead bhn-gp6tx.2)."""
    folder = _project(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    recovered = folder / ".benchhand" / "recovered"
    if recovered.is_dir():
        shutil.rmtree(recovered)
    os.symlink(outside, recovered)

    result = _write(folder)

    assert (result.written, _codes(result.findings)) == (False, [("write.path_outside", "error")])
    assert (folder / SPEC).read_bytes() == START
    assert list(outside.iterdir()) == []
    assert _tmp_writes(folder) == []


def test_a_path_that_cant_be_renamed_into_a_slot_is_left_where_it_is_and_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = _project(tmp_path)
    _rename_exdev(monkeypatch)

    result = _write(folder)

    assert (result.written, _codes(result.findings)) == (False, [("write.cross_device", "error")])
    assert (folder / SPEC).read_bytes() == START
    assert list((folder / ".benchhand" / "recovered").glob("*/*")) == []
    assert _tmp_writes(folder) == []


def test_a_folder_a_checkout_put_at_the_path_before_the_rename_is_put_back_and_never_replaced(
    tmp_path: Path,
) -> None:
    folder = _project(tmp_path)

    with fault_hook(lambda point: _make_folder(folder / SPEC) if point == "classified" else None):
        result = _write(folder)

    assert (result.written, _codes(result.findings)) == (False, [("write.conflict", "error")])
    assert (folder / SPEC / "notes.txt").read_bytes() == EDITOR
    assert list((folder / ".benchhand" / "recovered").glob("*/*")) == []
    assert _tmp_writes(folder) == []


def test_a_displaced_folder_whose_path_was_taken_stays_in_its_named_slot_and_the_plan_waits_for_the_open(
    tmp_path: Path,
) -> None:
    folder = _project(tmp_path)

    def checkout(point: str) -> None:
        if point == "classified":
            _make_folder(folder / SPEC)
        if point == "displaced":
            (folder / SPEC).write_bytes(SECOND)

    with fault_hook(checkout):
        result = _write(folder)

    [held] = _slots(folder)
    assert (result.written, _codes(result.findings)) == (False, [("write.conflict", "error")])
    assert result.findings[0].message.endswith(
        f"kept in {held.relative_to(folder)}; read it again and retry the edit"
    )
    assert (held / "notes.txt").read_bytes() == EDITOR
    assert len(_tmp_writes(folder)) == 1
    opened = _opened(open_project(folder))
    assert _codes(opened.findings) == [("write.conflict", "warning")]
    assert (folder / SPEC).read_bytes() == SECOND
    assert (held / "notes.txt").read_bytes() == EDITOR
    assert _tmp_writes(folder) == []


def test_a_folder_put_back_never_replaces_an_empty_folder_made_at_the_path_right_before_it(
    tmp_path: Path,
) -> None:
    """The put-back is one no-replace rename, so an empty folder a checkout makes at the path just before it stays,
    and the displaced folder keeps its named slot."""
    folder = _project(tmp_path)

    def checkout(point: str) -> None:
        if point == "classified":
            _make_folder(folder / SPEC)
        if point == "putback.renaming" and not (folder / SPEC).exists():
            (folder / SPEC).mkdir()

    with fault_hook(checkout):
        result = _write(folder)

    [held] = _slots(folder)
    assert (result.written, _codes(result.findings)) == (False, [("write.conflict", "error")])
    assert list((folder / SPEC).iterdir()) == []
    assert (held / "notes.txt").read_bytes() == EDITOR
    assert len(_tmp_writes(folder)) == 1


def test_a_displaced_folder_with_no_no_replace_rename_stays_in_its_named_slot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No rename that can't replace a folder made meanwhile: the folder isn't moved back, and the refusal and the
    open name its slot."""
    folder = _project(tmp_path)
    _no_rename(monkeypatch)

    with fault_hook(lambda point: _make_folder(folder / SPEC) if point == "classified" else None):
        result = _write(folder)

    [held] = _slots(folder)
    assert (result.written, _codes(result.findings)) == (False, [("write.conflict", "error")])
    assert result.findings[0].message.endswith(
        f"kept in {held.relative_to(folder)}; read it again and retry the edit"
    )
    assert not (folder / SPEC).exists()
    opened = _opened(open_project(folder))
    assert _codes(opened.findings) == [("write.conflict", "warning")]
    assert (held / "notes.txt").read_bytes() == EDITOR
    assert _tmp_writes(folder) == []


def test_a_fifo_at_the_path_is_a_conflict_and_never_waited_on(tmp_path: Path) -> None:
    folder = _project(tmp_path)
    (folder / SPEC).unlink()
    os.mkfifo(folder / SPEC)

    result = _write(folder)

    assert (result.written, _codes(result.findings)) == (False, [("write.conflict", "error")])
    assert _slots(folder) == []


def _locked_write(folder: Path, write: OnePathWrite) -> OnePathResult:
    """``write`` under the project's store lock."""
    store = find_store(folder)
    assert isinstance(store, Store)
    project_id = tomllib.loads((folder / "benchhand.toml").read_text())["project"]["id"]
    with hold_store_lock(store.common_dir, project_id):
        return write_one_path(folder, write)


@pytest.mark.parametrize("held", [True, False], ids=["start", "absent"])
def test_a_recheck_that_finds_a_change_refuses_the_write_with_nothing_moved(
    tmp_path: Path, held: bool
) -> None:
    """The caller's recheck runs once the path is classified as start or absent, before anything moves: its
    finding is the write's, and the path, the slots and ``tmp/`` are as they were."""
    folder = _project(tmp_path)
    if not held:
        (folder / SPEC).unlink()
    changed = conflict("other.md", ())
    order: list[str] = []

    def recheck() -> Finding:
        order.append("recheck")
        return changed

    with fault_hook(order.append):
        start = sha256_of(START) if held else None
        result = _locked_write(folder, OnePathWrite(SPEC, start, GOAL, recheck=recheck))

    assert (result.written, result.findings) == (False, (changed,))
    assert order[:3] == ["plan.synced", "classified", "recheck"]
    assert ((folder / SPEC).read_bytes() if held else (folder / SPEC).exists()) == (START if held else False)
    assert (_slots(folder), _tmp_writes(folder)) == ([], [])


def test_a_path_past_the_writes_limit_is_a_conflict_and_kept(tmp_path: Path) -> None:
    folder = _project(tmp_path)
    grown = START + b"x" * 64
    (folder / SPEC).write_bytes(grown)

    result = _locked_write(folder, OnePathWrite(SPEC, sha256_of(START), GOAL, limit=len(START)))

    assert (result.written, _codes(result.findings)) == (False, [("write.conflict", "error")])
    assert (folder / SPEC).read_bytes() == grown
    assert _slots(folder) == []


LIMIT = len(START) + 8
GROWN = b"grown past the write's limit\n" * 4


@pytest.mark.parametrize(
    ("point", "killed"),
    [("classified", False), ("displaced", False), ("displaced", True)],
    ids=["classified", "displaced", "killed-displaced"],
)
def test_a_file_grown_past_the_writes_limit_is_linked_back_unhashed_and_kept(
    tmp_path: Path, point: str, killed: bool
) -> None:
    """An editor writes past the write's limit through a file it held open, after the classification or the
    rename: the check reads no further than the limit, records the slot ``oversize``, and links it back, live or
    on the reopen after a kill, whose recovery takes the limit from the plan."""
    folder = _project(tmp_path)
    fd = _held(folder / SPEC)
    write = OnePathWrite(SPEC, sha256_of(START), GOAL, limit=LIMIT)

    if killed:
        _killed(_child(lambda: _locked_write(folder, write), tmp_path / "signals", kill=point))
        _append(fd, GROWN)
        assert _opened(open_project(folder)).findings == ()
    else:
        with fault_hook(lambda name: _append(fd, GROWN) if name == point else None):
            result = _locked_write(folder, write)
        assert (result.written, _codes(result.findings)) == (False, [("write.conflict", "error")])

    [slot] = _slots(folder)
    assert (folder / SPEC).read_bytes() == START + GROWN
    assert os.path.samefile(folder / SPEC, slot)
    assert _records(slot)[1] == {
        "format": "benchhand.slot-check/1",
        "sha256": "oversize",
        "equals_start": False,
        "put_back": "linked",
    }
    assert _tmp_writes(folder) == []


def test_a_mode_set_after_the_plan_was_written_is_the_mode_of_the_installed_file(tmp_path: Path) -> None:
    """The goal takes its mode from the file it displaces, not from the path as it was when the plan was
    written."""
    folder = _project(tmp_path)
    os.chmod(folder / SPEC, 0o644)

    with fault_hook(lambda name: os.chmod(folder / SPEC, 0o600) if name == "plan.synced" else None):
        result = _write(folder)

    assert (result.written, result.findings) == (True, ())
    assert (folder / SPEC).read_bytes() == GOAL
    assert (folder / SPEC).stat().st_mode & 0o777 == 0o600


def test_a_write_of_an_existing_file_that_is_gone_creates_nothing(tmp_path: Path) -> None:
    """``existing``: a path empty at the classification, or emptied before the rename into its slot, refuses the
    write as ``missing``, and no file is created."""
    folder = _project(tmp_path)
    write = OnePathWrite(SPEC, sha256_of(START), GOAL, existing=True)

    with fault_hook(lambda name: (folder / SPEC).unlink() if name == "slot.made" else None):
        raced = _locked_write(folder, write)
    gone = _locked_write(folder, write)

    assert (raced.written, raced.missing, raced.findings) == (False, True, ())
    assert (gone.written, gone.missing, gone.findings) == (False, True, ())
    assert not (folder / SPEC).exists()
    assert (_slots(folder), _tmp_writes(folder)) == ([], [])


# --- the one-path recovery table, by kill ------------------------------------------------------------------------


@pytest.mark.parametrize("edited", [False, True], ids=["start", "editor-save"])
def test_wb7_killed_after_the_plan_is_synced_open_removes_it_and_a_retry_applies_the_edit_or_conflicts(
    tmp_path: Path, edited: bool
) -> None:
    """Row "step 1": the path holds start, or the editor's bytes."""
    folder = _project(tmp_path)
    _killed_write(folder, "plan.synced", tmp_path / "signals")
    assert len(_tmp_writes(folder)) == 1
    if edited:
        _rename_save(folder / SPEC, EDITOR)

    opened = _opened(open_project(folder))
    retry = _write(folder)

    assert _tmp_writes(folder) == []
    assert _codes(opened.findings) == ([("write.conflict", "warning")] if edited else [])
    assert retry.written is not edited
    assert (folder / SPEC).read_bytes() == (EDITOR if edited else GOAL)


@pytest.mark.parametrize("point", ["displaced", "checked"], ids=["no-check-record", "check-record"])
@pytest.mark.parametrize("in_place", [False, True], ids=["start", "in-place"])
def test_wb8_killed_after_the_rename_open_links_the_slot_back_and_the_slot_keeps_its_name(
    tmp_path: Path, point: str, in_place: bool
) -> None:
    """Row "the rename, with or without the check record": a retry with the caller's start succeeds on start, and
    on in-place bytes gives write.conflict and keeps them."""
    folder = _project(tmp_path)
    fd = _held(folder / SPEC)
    _killed_write(folder, point, tmp_path / "signals")
    assert not (folder / SPEC).exists()
    if in_place:
        _append(fd)
    else:
        os.close(fd)

    opened = _opened(open_project(folder))

    [slot] = _slots(folder)
    held = START + IN_PLACE if in_place else START
    assert opened.findings == ()
    assert os.path.samefile(folder / SPEC, slot)
    assert (folder / SPEC).read_bytes() == held
    assert _records(slot)[1] is not None
    assert _tmp_writes(folder) == []
    retry = _write(folder)
    assert retry.written is not in_place
    assert (folder / SPEC).read_bytes() == (held if in_place else GOAL)
    assert slot.read_bytes() == held


@pytest.mark.parametrize("point", ["installed", "goal.removed"], ids=["install", "between-goal-and-plan"])
@pytest.mark.parametrize("in_place", [False, True], ids=["start", "in-place"])
def test_wb9_killed_after_the_install_open_names_a_changed_slot_and_a_retry_finds_the_goal(
    tmp_path: Path, in_place: bool, point: str
) -> None:
    """Row "the install": the path holds goal; an editor that wrote through a descriptor it opened before the write,
    after the install and after the kill, has its bytes in a named slot, and the open names it write.recovered. A
    kill in the cleanup, after the goal file went and before ``plan.json``, leaves the plan, so the open does the
    same."""
    folder = _project(tmp_path)
    fd = _held(folder / SPEC)
    _killed_write(folder, point, tmp_path / "signals")
    if in_place:
        _append(fd)
    else:
        os.close(fd)

    opened = _opened(open_project(folder))
    retry = _write(folder)

    [slot] = _slots(folder)
    assert _codes(opened.findings) == ([("write.recovered", "warning")] if in_place else [])
    assert slot.read_bytes() == (START + IN_PLACE if in_place else START)
    assert (retry.written, retry.findings) == (True, ())
    assert (folder / SPEC).read_bytes() == GOAL
    assert _tmp_writes(folder) == []


def test_killed_after_the_rename_with_an_editor_save_at_the_path_open_keeps_both_and_reports_a_conflict(
    tmp_path: Path,
) -> None:
    """Row "any step, after an editor save": the path is taken, so the rollback's link fails and both files stay."""
    folder = _project(tmp_path)
    _killed_write(folder, "displaced", tmp_path / "signals")
    _rename_save(folder / SPEC, EDITOR)

    opened = _opened(open_project(folder))

    [slot] = _slots(folder)
    assert _codes(opened.findings) == [("write.conflict", "warning")]
    assert (folder / SPEC).read_bytes() == EDITOR
    assert slot.read_bytes() == START
    assert _tmp_writes(folder) == []


def test_killed_after_a_checkout_put_a_folder_at_the_path_open_puts_the_folder_back(tmp_path: Path) -> None:
    folder = _project(tmp_path)
    signals = tmp_path / "signals"
    pid = _child(lambda: _write(folder), signals, pause=("classified",), kill="displaced")
    _ready(signals, "classified", pid)
    _make_folder(folder / SPEC)
    _release(signals, "classified")
    _killed(pid)
    assert not (folder / SPEC).exists()

    opened = _opened(open_project(folder))

    assert _codes(opened.findings) == [("write.conflict", "warning")]
    assert (folder / SPEC / "notes.txt").read_bytes() == EDITOR
    assert list((folder / ".benchhand" / "recovered").glob("*/*")) == []
    assert _tmp_writes(folder) == []


def test_killed_between_the_slot_folder_and_the_rename_open_removes_the_empty_slot_and_reports_nothing(
    tmp_path: Path,
) -> None:
    folder = _project(tmp_path)
    _killed_write(folder, "slot.made", tmp_path / "signals")

    opened = _opened(open_project(folder))

    assert opened.findings == ()
    assert (folder / SPEC).read_bytes() == START
    assert list((folder / ".benchhand" / "recovered").glob("*/*")) == []
    assert _tmp_writes(folder) == []


# --- WB8a [FI-1] -------------------------------------------------------------------------------------------------


def test_wb8a_live_a_second_editor_save_after_the_put_back_leaves_the_first_edit_in_its_named_slot(
    tmp_path: Path,
) -> None:
    """(i) live: editor 1 rename-saves E1 at ``classified`` and keeps fd1; benchhand puts E1 back; editor 2
    rename-saves E2 at ``putback.linked``, where the write is killed; then reopen."""
    folder = _project(tmp_path)
    signals = tmp_path / "signals"
    pid = _child(lambda: _write(folder), signals, pause=("classified",), kill="putback.linked")
    _ready(signals, "classified", pid)
    _rename_save(folder / SPEC, EDITOR)
    fd1 = _held(folder / SPEC)
    _release(signals, "classified")
    _killed(pid)
    _rename_save(folder / SPEC, SECOND)

    opened = _opened(open_project(folder))

    [slot] = _slots(folder)
    record, checked = _records(slot)
    assert _codes(opened.findings) == [("write.conflict", "warning")]
    assert (folder / SPEC).read_bytes() == SECOND
    assert slot.read_bytes() == EDITOR
    assert (record["start"], checked) == (
        sha256_of(START),
        {
            "format": "benchhand.slot-check/1",
            "sha256": sha256_of(EDITOR),
            "equals_start": False,
            "put_back": "path_taken",
        },
    )
    _append(fd1)
    assert slot.read_bytes() == EDITOR + IN_PLACE
    retry = _write(folder)
    assert _codes(retry.findings) == [("write.conflict", "error")]
    assert (folder / SPEC).read_bytes() == SECOND


def test_wb8a_rollback_a_second_editor_save_after_the_rollback_link_leaves_start_in_its_named_slot(
    tmp_path: Path,
) -> None:
    """(ii) rollback: an editor holds fd1 on start before the write; the write is killed at ``displaced``; the
    reopening process links start back and, at ``rollback.linked``, editor 2 rename-saves E2 and that process is
    killed; then reopen again."""
    folder = _project(tmp_path)
    signals = tmp_path / "signals"
    fd1 = _held(folder / SPEC)
    _killed_write(folder, "displaced", signals)
    pid = _child(lambda: open_project(folder), signals, pause=("rollback.linked",), kill="rollback.linked")
    _ready(signals, "rollback.linked", pid)
    _rename_save(folder / SPEC, SECOND)
    _release(signals, "rollback.linked")
    _killed(pid)

    opened = _opened(open_project(folder))

    [slot] = _slots(folder)
    record, checked = _records(slot)
    assert _codes(opened.findings) == [("write.conflict", "warning")]
    assert (folder / SPEC).read_bytes() == SECOND
    assert slot.read_bytes() == START
    assert (record["start"], checked) == (
        sha256_of(START),
        {
            "format": "benchhand.slot-check/1",
            "sha256": sha256_of(START),
            "equals_start": True,
            "put_back": "none",
        },
    )
    _append(fd1)
    assert slot.read_bytes() == START + IN_PLACE
    retry = _write(folder)
    assert _codes(retry.findings) == [("write.conflict", "error")]
    assert (folder / SPEC).read_bytes() == SECOND


# --- benchhand.toml [C-14] and the format [C-40] ------------------------------------------------------------------


def test_a_reopen_after_a_killed_write_displaced_benchhand_toml_finds_the_project_and_rolls_it_back(
    tmp_path: Path,
) -> None:
    """C-14: the location ref gives the project, its lock is taken, and the rollback puts the original file back."""
    folder = _project(tmp_path)
    original = (folder / "benchhand.toml").read_bytes()
    project_id = tomllib.loads(original.decode())["project"]["id"]
    edited = original + b'\n[flow]\nstage = "concept"\n'
    write = lambda: _write(folder, edited, start=original, path="benchhand.toml")  # noqa: E731
    _killed(_child(write, tmp_path / "signals", kill="displaced"))
    assert not (folder / "benchhand.toml").exists()

    opened = _opened(open_project(folder))

    assert opened.project_id == project_id
    assert (folder / "benchhand.toml").read_bytes() == original
    assert tomllib.loads((folder / "benchhand.toml").read_text())["project"]["id"] == project_id
    assert _tmp_writes(folder) == []


def test_an_open_while_a_write_of_the_project_is_paused_waits_for_its_lock_and_leaves_its_plan(
    tmp_path: Path,
) -> None:
    """A write of spec.md holds the store lock, paused at ``plan.synced``, while an editor's save removes the
    ``[project] id``: the open recovers only under the lock the location ref names, so the write finishes."""
    folder = _project(tmp_path)
    signals = tmp_path / "signals"
    pid = _child(lambda: _write(folder), signals, pause=("plan.synced",))
    _ready(signals, "plan.synced", pid)
    _without_id(folder)

    thread, result = _open_waiting(folder, signals, pid, "plan.synced")
    _release(signals, "plan.synced")
    thread.join()

    assert _exited(pid) == 0
    assert (folder / SPEC).read_bytes() == GOAL
    assert _tmp_writes(folder) == []
    [refused] = result
    assert isinstance(refused, Refused)
    assert refused.finding.code == "project.not_found"


@pytest.mark.parametrize("change", ["stage", "id"])
def test_an_open_reads_benchhand_toml_again_under_the_store_lock(tmp_path: Path, change: str) -> None:
    """A write of benchhand.toml that finishes while the open waits for the lock: the open gives the stage it
    wrote, and a project id it changed is project.changed."""
    folder = _project(tmp_path)
    original = (folder / "benchhand.toml").read_bytes()
    project_id = tomllib.loads(original.decode())["project"]["id"]
    if change == "stage":
        edited = original + b'\n[flow]\nstage = "concept"\n'
    else:
        edited = original.replace(project_id.encode(), b"01JGZ4Y5X8Q2N3M4K5J6H7G8F9")
    signals = tmp_path / "signals"
    write = lambda: _write(folder, edited, start=original, path="benchhand.toml")  # noqa: E731
    pid = _child(write, signals, pause=("plan.synced",))
    _ready(signals, "plan.synced", pid)

    thread, result = _open_waiting(folder, signals, pid, "plan.synced")
    _release(signals, "plan.synced")
    thread.join()

    assert _exited(pid) == 0
    [opened] = result
    if change == "stage":
        assert isinstance(opened, Opened) and opened.stage == "concept"
    else:
        assert isinstance(opened, Refused) and opened.finding.code == "project.changed"
        assert opened.next_arguments == {"folder": str(folder.resolve())}
    assert (folder / "benchhand.toml").read_bytes() == edited


def test_an_init_reports_the_warnings_of_its_benchhand_toml_write(tmp_path: Path) -> None:
    """An editor writes into benchhand.toml through a descriptor it opened before the init replaced it. The init's
    second write, flow.toml's, installs a new file, which no editor holds."""
    folder = tmp_path / "lamp"
    folder.mkdir()
    (folder / "benchhand.toml").write_bytes(b"# the lamp\n")
    fd = _held(folder / "benchhand.toml")
    installed: list[str] = []

    def editor(point: str) -> None:
        if point == "installed" and not installed:
            installed.append(point)
            _append(fd, b"# a note\n")

    with fault_hook(editor):
        opened = _opened(open_project(folder, init=True))

    [slot] = _slots(folder)
    assert _codes(opened.findings) == [("write.recovered", "warning")]
    assert opened.findings[0].path == slot.relative_to(folder).as_posix()
    assert slot.read_bytes() == b"# the lamp\n# a note\n"


@pytest.mark.parametrize("field", ["path", "start"])
def test_a_plan_whose_slot_names_another_path_or_start_is_write_record_invalid_and_nothing_moves(
    tmp_path: Path, field: str
) -> None:
    """Each record passes its contract, but the slot isn't this plan's: the rollback would link it elsewhere."""
    folder = _project(tmp_path)
    _killed_write(folder, "displaced", tmp_path / "signals")
    plan = _plan(folder)
    document = json.loads(plan.read_text())
    plan.write_text(json.dumps({**document, field: "notes.md" if field == "path" else sha256_of(EDITOR)}))
    [slot] = _slots(folder)
    before = snapshot(tmp_path)

    refused = open_project(folder)

    assert isinstance(refused, Refused)
    assert refused.finding.code == "write.record_invalid"
    assert refused.finding.path == slot.parent.with_suffix(".json").relative_to(folder).as_posix()
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("record", ["plan", "slot"])
def test_a_record_nested_too_deeply_is_write_record_invalid(tmp_path: Path, record: str) -> None:
    folder = _project(tmp_path)
    _killed_write(folder, "displaced", tmp_path / "signals")
    [slot] = _slots(folder)
    damaged = _plan(folder) if record == "plan" else slot.parent.with_suffix(".json")
    damaged.write_text('{"format": ' + "[" * 20000 + "]" * 20000 + "}")

    refused = open_project(folder)

    assert isinstance(refused, Refused)
    assert refused.finding.code == "write.record_invalid"
    assert not (folder / SPEC).exists()


def test_a_plan_json_with_a_newer_format_version_is_store_format_unknown_and_nothing_moves(
    tmp_path: Path,
) -> None:
    folder = _project(tmp_path)
    _killed_write(folder, "displaced", tmp_path / "signals")
    [plan] = (path / "plan.json" for path in _tmp_writes(folder))
    document = json.loads(plan.read_text())
    plan.write_text(json.dumps({**document, "format": "benchhand.plan/2"}))
    before = snapshot(tmp_path)

    refused = open_project(folder)

    assert isinstance(refused, Refused)
    assert refused.finding.code == "store.format_unknown"
    assert "'benchhand.plan/2'" in refused.finding.message
    assert snapshot(tmp_path) == before
    assert not (folder / SPEC).exists()


def test_the_recovery_of_a_bounded_write_reads_a_displaced_file_no_further_than_the_writes_limit(
    tmp_path: Path,
) -> None:
    """The plan records the write's ``limit``: a displaced file an editor grew past it through a descriptor it held
    is read no further by the next open's check, which names it ``oversize`` and links it back as any mismatch."""
    folder = _project(tmp_path)
    fd = _held(folder / SPEC)
    limit = len(GOAL) + 1
    _killed(_child(lambda: _write(folder, limit=limit), tmp_path / "signals", kill="displaced"))
    assert json.loads(_plan(folder).read_text())["limit"] == limit
    _append(fd, b"x" * limit)

    opened = _opened(open_project(folder))

    [slot] = _slots(folder)
    assert _records(slot)[1] == {
        "format": "benchhand.slot-check/1",
        "sha256": "oversize",
        "equals_start": False,
        "put_back": "linked",
    }
    assert os.path.samefile(folder / SPEC, slot)
    assert _codes(opened.findings) == []
    assert _tmp_writes(folder) == []


def _advance_reply(padding: int) -> AdvanceReply:
    """A ``flow.advance`` reply whose warnings' messages hold ``padding`` characters in all, each at most 2000."""
    sizes = [2000] * (padding // 2000) + ([padding % 2000] if padding % 2000 else [])
    warnings = [
        Finding(code="flow.condition_unmet", severity=Severity.warning, subject="c", message="x" * size)
        for size in sizes
    ]
    return AdvanceReply.model_validate(
        {"from": "ground", "stage": "intent", "conditions": [], "warnings": warnings}
    )


def _largest_stored(op_id: str) -> AdvanceReply:
    """The largest padded reply whose stored result benchhand still reads back."""
    low, high = 0, 2 * RECORD_CAP
    while low < high:
        middle = (low + high + 1) // 2
        record = ResultRecord(
            format="benchhand.result/1",
            op_id=op_id,
            kind=Kind.flow,
            plan_id=new_ulid(),
            at="2027-01-02T00:00:00Z",
            reply=_advance_reply(middle),
        )
        low, high = (middle, high) if result_too_large(record) is None else (low, middle - 1)
    return _advance_reply(low)


def test_a_write_whose_plan_the_next_open_couldnt_read_back_is_refused_before_anything_is_written(
    tmp_path: Path,
) -> None:
    """A reply whose result fits its 64 KiB read cap can still make the plan that carries it longer than the cap
    the next open reads a plan with, and a kill after that write's install would leave a plan nothing recovers.
    The write is ``write.plan_too_large`` and the path keeps its bytes (bead bhn-sfrdp)."""
    folder = _project(tmp_path)
    op_id = new_ulid()
    reply = _largest_stored(op_id)
    store = find_store(folder)
    assert isinstance(store, Store)
    project_id = tomllib.loads((folder / "benchhand.toml").read_text())["project"]["id"]

    with hold_store_lock(store.common_dir, project_id):
        result = write_one_path(folder, OnePathWrite(SPEC, sha256_of(START), GOAL, op_id=op_id, reply=reply))

    assert (result.written, _codes(result.findings)) == (False, [("write.plan_too_large", "error")])
    assert (folder / SPEC).read_bytes() == START
    assert _tmp_writes(folder) == []
