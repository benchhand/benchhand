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

import json
import os
import signal
import time
import tomllib
from collections.abc import Callable, Collection
from pathlib import Path

import pytest
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.onepath import OnePathResult, OnePathWrite, sha256_of, write_one_path
from benchhand_core.project.open import Opened, Refused, open_project
from benchhand_core.project.store import Store, find_store
from benchhand_core.storage.lock import hold_store_lock
from git_support import snapshot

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
    folder: Path, goal: bytes = GOAL, *, start: bytes | None = START, path: str = SPEC
) -> OnePathResult:
    """A one-path write under the project's store lock, as a write tool runs it."""
    store = find_store(folder)
    assert isinstance(store, Store)
    project_id = tomllib.loads((folder / "benchhand.toml").read_text())["project"]["id"]
    with hold_store_lock(store.common_dir, project_id):
        return write_one_path(folder, OnePathWrite(path, None if start is None else sha256_of(start), goal))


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
    return sorted(path for path in (folder / ".benchhand" / "recovered").glob("*/*/*"))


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
            deadline = time.monotonic() + _WAIT_SECONDS
            while not (signals / f"{name}.go").exists():
                if time.monotonic() > deadline:
                    os._exit(3)
                time.sleep(0.001)
        if name == kill:
            os.kill(os.getpid(), signal.SIGKILL)

    try:
        with fault_hook(hook):
            work()
    except BaseException:  # noqa: BLE001 - the child reports any failure by its exit code
        code = 1
    os._exit(code)


def _ready(signals: Path, point: str) -> None:
    deadline = time.monotonic() + _WAIT_SECONDS
    while not (signals / f"{point}.ready").exists():
        assert time.monotonic() < deadline, f"the child never reached {point}"
        time.sleep(0.001)


def _release(signals: Path, point: str) -> None:
    (signals / f"{point}.go").touch()


def _killed(pid: int) -> None:
    _, status = os.waitpid(pid, 0)
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status


def _killed_write(folder: Path, point: str, signals: Path) -> None:
    """A write of GOAL over START killed at ``point``."""
    _killed(_child(lambda: _write(folder), signals, kill=point))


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


@pytest.mark.parametrize("in_place", [False, True], ids=["start", "in-place"])
def test_wb9_killed_after_the_install_open_names_a_changed_slot_and_a_retry_finds_the_goal(
    tmp_path: Path, in_place: bool
) -> None:
    """Row "the install": the path holds goal; an editor that wrote through a descriptor it opened before the write,
    after the install and after the kill, has its bytes in a named slot, and the open names it write.recovered."""
    folder = _project(tmp_path)
    fd = _held(folder / SPEC)
    _killed_write(folder, "installed", tmp_path / "signals")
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


# --- WB8a [FI-1] -------------------------------------------------------------------------------------------------


def test_wb8a_live_a_second_editor_save_after_the_put_back_leaves_the_first_edit_in_its_named_slot(
    tmp_path: Path,
) -> None:
    """(i) live: editor 1 rename-saves E1 at ``classified`` and keeps fd1; benchhand puts E1 back; editor 2
    rename-saves E2 at ``putback.linked``, where the write is killed; then reopen."""
    folder = _project(tmp_path)
    signals = tmp_path / "signals"
    pid = _child(lambda: _write(folder), signals, pause=("classified",), kill="putback.linked")
    _ready(signals, "classified")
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
    _ready(signals, "rollback.linked")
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
