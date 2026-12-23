# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand recovered list|clear`` through the chain (design-v8.7 §5 Write plans, Completion; bead bhn-gp6tx.2):
the list reads the slot records after the plan is finished, and clear deletes one plan's slots or refuses a call
that names no plan, or one whose slots a killed one-path write still needs."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import tomllib
from pathlib import Path

import pygit2
import pytest
from benchhand.cli import main
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.onepath import OnePathWrite, sha256_of, write_one_path
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import Plan, PlanStep, Replayed, begin_plan
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.refs import WorktreeState, create_ref
from benchhand_core.project.store import Store, find_store, new_ulid
from benchhand_core.storage import atomic
from benchhand_core.storage.lock import hold_store_lock

OLD, NEW = b"old = 1\n", b"new = 2\n"
# The child of a fork runs only code the test process has already imported, and xdist's threads hold no lock it
# takes, so the fork warning of a multi-threaded process doesn't apply.
pytestmark = pytest.mark.filterwarnings("ignore:This process .* is multi-threaded:DeprecationWarning")


def _commit(repo: pygit2.Repository, data: bytes) -> pygit2.Oid:
    index = pygit2.Index()
    index.add(pygit2.IndexEntry("part.toml", repo.create_blob(data), pygit2.enums.FileMode.BLOB))
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    return repo.create_commit(None, signature, signature, "draft", index.write_tree(repo), [])


@pytest.fixture
def finished(tmp_path: Path) -> Path:
    """A project whose one-path plan from OLD to NEW finished, leaving OLD in its slot."""
    folder = tmp_path / "project"
    folder.mkdir()
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened)
    store = find_store(opened.folder)
    assert isinstance(store, Store)
    site = PlanSite(
        store, WorktreeState(opened.project_id, opened.worktree_id), opened.folder, opened.project_path
    )
    (opened.folder / "part.toml").write_bytes(OLD)
    start, goal = _commit(store.repo, OLD), _commit(store.repo, NEW)
    create_ref(store, site.state.ref("head"), start)
    step = PlanStep("part.toml", pygit2.hash(OLD), pygit2.hash(NEW), 0o644, 0o644)
    done = begin_plan(site, Plan(PlanKind.restore, new_ulid(), start, goal, [step]))
    assert isinstance(done, Replayed) and done.finished
    return opened.folder


def _run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, object]]:
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    return code, json.loads(capsys.readouterr().out)


def test_recovered_list_names_the_slot_and_clear_of_its_plan_deletes_it(
    finished: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, listed = _run(["recovered", "list", "--project", str(finished), "--json"], capsys)
    assert (code, listed["status"]) == (0, "ok")
    payload = listed["payload"]
    assert isinstance(payload, dict)
    (slot,) = payload["slots"]
    assert (slot["path"], slot["direction"], slot["start"], slot["equals_start"]) == (
        "part.toml",
        "resume",
        hashlib.sha256(OLD).hexdigest(),
        True,
    )

    code, cleared = _run(
        ["recovered", "clear", slot["plan_id"], "--project", str(finished), "--json"], capsys
    )
    assert (code, cleared["status"]) == (0, "ok")
    assert not (finished / slot["slot"]).exists()
    code, after = _run(["recovered", "list", "--project", str(finished), "--json"], capsys)
    assert after["payload"] == {"slots": [], "total_bytes": 0, "goals_kept": []}


def test_recovered_clear_with_no_plan_and_no_all_is_refused_and_deletes_nothing(
    finished: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    slots = sorted((finished / ".benchhand/recovered").rglob("*"))

    code, refused = _run(["recovered", "clear", "--project", str(finished), "--json"], capsys)

    assert code != 0 and refused["status"] == "refused"
    findings = refused["findings"]
    assert isinstance(findings, list) and [finding["code"] for finding in findings] == [
        "recovered.target_missing"
    ]
    assert sorted((finished / ".benchhand/recovered").rglob("*")) == slots


def _killed_write(folder: Path, point: str) -> None:
    """A one-path write of NEW over OLD at ``part.toml``, under the store lock, in a forked child that stops itself
    with SIGKILL at the fault point ``point``."""
    project_id = tomllib.loads((folder / "benchhand.toml").read_text())["project"]["id"]
    store = find_store(folder)
    assert isinstance(store, Store)
    pid = os.fork()
    if pid == 0:

        def kill(name: str) -> None:
            if name == point:
                os.kill(os.getpid(), signal.SIGKILL)

        try:
            with fault_hook(kill), hold_store_lock(store.common_dir, project_id):
                write_one_path(folder, OnePathWrite("part.toml", sha256_of(OLD), NEW))
        finally:
            os._exit(1)
    _, status = os.waitpid(pid, 0)
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL, status


def test_recovered_clear_keeps_the_slot_a_killed_one_path_write_needs_so_the_reopen_puts_the_file_back(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A one-path write killed after it displaced the file and before it installed the goal leaves the file only
    in its slot: clear --all before the reopen is refused and deletes nothing, and the reopen rolls the write
    back."""
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "part.toml").write_bytes(OLD)
    assert isinstance(open_project(folder, init=True), Opened)
    _killed_write(folder, "displaced")
    assert not (folder / "part.toml").exists()
    slots = sorted((folder / ".benchhand/recovered").rglob("*"))

    code, refused = _run(["recovered", "clear", "--all", "--project", str(folder), "--json"], capsys)

    assert code != 0 and refused["status"] == "error"
    findings = refused["findings"]
    assert isinstance(findings, list) and [finding["code"] for finding in findings] == [
        "recovered.write_pending"
    ]
    assert sorted((folder / ".benchhand/recovered").rglob("*")) == slots
    assert isinstance(open_project(folder), Opened)
    assert (folder / "part.toml").read_bytes() == OLD
    code, cleared = _run(["recovered", "clear", "--all", "--project", str(folder), "--json"], capsys)
    assert (code, cleared["status"]) == (0, "ok")


def _text(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    return code, capsys.readouterr().out


def test_recovered_list_text_shows_a_goal_only_plan_s_kept_goal_and_clear_says_it_removed_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plan that only adds ``part.toml``, on a file system with no no-replace rename, moves nothing aside but
    keeps its goal's other name: the text of ``recovered list`` names it, its plan, path and size, and the text of
    ``recovered clear`` names what it removed."""
    folder = tmp_path / "project"
    folder.mkdir()
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened)
    store = find_store(opened.folder)
    assert isinstance(store, Store)
    site = PlanSite(
        store, WorktreeState(opened.project_id, opened.worktree_id), opened.folder, opened.project_path
    )
    signature = pygit2.Signature("Test", "test@example.invalid", 1767225600, 0)
    start = store.repo.create_commit(
        None, signature, signature, "empty", pygit2.Index().write_tree(store.repo), []
    )
    create_ref(store, site.state.ref("head"), start)
    monkeypatch.setattr(atomic, "_load_rename_new", lambda: None)
    step = PlanStep("part.toml", None, pygit2.hash(NEW), None, 0o644)
    done = begin_plan(site, Plan(PlanKind.restore, new_ulid(), start, _commit(store.repo, NEW), [step]))
    assert isinstance(done, Replayed) and done.finished
    (kept,) = (opened.folder / ".benchhand/recovered").glob("*/kept-*/part.toml")
    shown, plan_id = kept.relative_to(opened.folder).as_posix(), kept.parent.parent.name
    line = f"{shown}: kept goal of plan {plan_id}, part.toml, {len(NEW)} bytes, installed at its path"

    code, listed = _text(["recovered", "list", "--project", str(opened.folder)], capsys)

    assert code == 0
    assert listed.splitlines() == [line, f"0 slots, 0 bytes; 1 kept goals, {len(NEW)} bytes"]

    code, cleared = _text(["recovered", "clear", plan_id, "--project", str(opened.folder)], capsys)

    assert code == 0 and not kept.exists()
    assert cleared.splitlines() == [line, f"removed 0 slots, 0 bytes; 1 kept goals, {len(NEW)} bytes"]
