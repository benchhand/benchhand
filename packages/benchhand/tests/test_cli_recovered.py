# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand recovered list|clear`` through the chain (design-v8.7 §5 Write plans, Completion; bead bhn-gp6tx.2):
the list reads the slot records after the plan is finished, and clear deletes one plan's slots or refuses a call
that names no plan."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pygit2
import pytest
from benchhand.cli import main
from benchhand_contracts.models.store.intent_schema import PlanKind
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import Plan, PlanStep, Replayed, begin_plan
from benchhand_core.project.plan_records import PlanSite
from benchhand_core.project.refs import WorktreeState, create_ref
from benchhand_core.project.store import Store, find_store, new_ulid

OLD, NEW = b"old = 1\n", b"new = 2\n"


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
    assert after["payload"] == {"slots": [], "total_bytes": 0}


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
