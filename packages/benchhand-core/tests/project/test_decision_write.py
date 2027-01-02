# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``record.write_decision`` through the installed server's chain on a v8 project (design-v8.7 §5 Decisions; bead
bhn-gp6tx.13) [INV-1, O18]: numbering, a retry by ``op_id``, an update from the caller's start, a retitle that
renames the file and rewrites the links to it, and the statuses only the user's approval sets. Ported from
``flow/test_decision_writer.py``, ``flow/test_decision_rewrite.py``, ``flow/test_decision_update.py`` and the old
``api/test_record_write_decision.py``; their index and gate-decision cases retire with the index and gate
decisions, which v8 doesn't have."""

from __future__ import annotations

import errno
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.middleware import ProjectSession, ServerSession, Surface
from benchhand_core.project import decision_rename, plan
from benchhand_core.project.decisions import decision_digest
from benchhand_core.project.load import parse_decision
from benchhand_core.project.plan_records import result_ref
from benchhand_core.project.refs import RefSyncError
from benchhand_core.project.ulid import new_ulid
from git_support import git, plain_git
from git_support import refs as listed_refs

from .decision_support import (
    APPROVE,
    Inputs,
    Project,
    SessionSlot,
    codes,
    files_of,
    open_project,
    server,
    sha256,
    unchanged,
)
from .plan_support import as_rc8, site_at

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

PINS = "decisions/DR-003-press-fit-pivot-pins.md"
SHOULDER = "decisions/DR-003-pins-with-a-shoulder.md"


@pytest.fixture(scope="module")
def run() -> tuple[Inputs, Any]:
    return server()


@pytest.fixture
def project(run: tuple[Inputs, Any], tmp_path: Path) -> Project:
    inputs, chain = run
    return open_project(inputs, chain, tmp_path)


def _three(project: Project) -> list[dict[str, Any]]:
    return [project.create(title) for title in ("Print in PETG", "Use M3 screws", "Press-fit pivot pins")]


@dataclass(frozen=True)
class _Worktrees:
    """The sessions of the project in its main worktree and in a linked one, each bound to its own folder."""

    slot: SessionSlot
    sessions: dict[Path, ProjectSession]

    def write(self, project: Project, op_id: str, title: str) -> dict[str, Any]:
        self.slot.current = self.sessions[project.folder]
        return project.write(op_id, title=title)


def _linked(run: tuple[Inputs, Any], project: Project, name: str) -> tuple[Project, _Worktrees]:
    """The project committed, and opened in a linked worktree of its repository whose folder is ``name``."""
    inputs, chain = run
    git(project.folder, "add", "-A")
    git(project.folder, "commit", "-q", "-m", "project")
    folder = project.folder.parent / "linked" / name
    git(project.folder, "worktree", "add", "-q", "--detach", str(folder))
    main = inputs.session.current
    inputs.session.current = ServerSession()
    linked = Project(chain, inputs.session, folder)
    opened = linked.call("project.open", {"folder": str(folder)})
    assert opened["status"] == "ok", opened
    return linked, _Worktrees(inputs.session, {project.folder: main, folder: inputs.session.current})


def _hand_written(project: Project, name: str, front: str, body: str = "Why.\n") -> Path:
    path = project.folder / "decisions" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(f"+++\n{front}+++\n{body}", encoding="utf-8")
    return path


# --- numbering -------------------------------------------------------------------------------------------------


def test_three_creates_in_an_empty_folder_give_dr_001_to_dr_003(project: Project) -> None:
    written = _three(project)

    assert [reply["decision"] for reply in written] == ["DR-001", "DR-002", "DR-003"]
    assert project.decisions() == [
        "DR-001-print-in-petg.md",
        "DR-002-use-m3-screws.md",
        "DR-003-press-fit-pivot-pins.md",
    ]
    assert [reply["created"] for reply in written] == [True, True, True]
    assert project.front(PINS) == {
        "id": "DR-003",
        "title": "Press-fit pivot pins",
        "status": "proposed",
        "date": project.front(PINS)["date"],
    }


def test_a_create_takes_the_number_after_the_highest_on_disk(project: Project) -> None:
    _hand_written(
        project, "DR-007-x.md", 'id = "DR-007"\ntitle = "X"\nstatus = "proposed"\ndate = "2026-12-01"\n'
    )

    assert project.create("Next one")["decision"] == "DR-008"


def test_a_create_after_dr_998_takes_dr_999_the_last_number(project: Project) -> None:
    _hand_written(
        project, "DR-998-x.md", 'id = "DR-998"\ntitle = "X"\nstatus = "proposed"\ndate = "2026-12-01"\n'
    )

    assert project.create("Last one")["decision"] == "DR-999"


def test_a_create_past_dr_999_is_numbers_exhausted_and_writes_nothing(project: Project) -> None:
    _hand_written(
        project, "DR-999-last.md", 'id = "DR-999"\ntitle = "L"\nstatus = "proposed"\ndate = "2026-12-01"\n'
    )
    before = unchanged(project.folder)

    refused = project.write(title="One too many")

    assert (refused["status"], codes(refused)) == ("refused", ["decision.numbers_exhausted"])
    assert unchanged(project.folder) == before


def test_a_retry_with_the_same_op_id_returns_the_first_reply_and_takes_no_second_number(
    project: Project,
) -> None:
    _three(project)
    op_id = new_ulid()
    first = project.write(op_id, title="Hinge pin")

    again = project.write(op_id, title="Hinge pin")

    assert first["payload"]["decision"] == "DR-004"
    assert again["payload"] == first["payload"]
    assert [name for name in project.decisions() if name.startswith("DR-005")] == []


def _refused_as_unknown(reply: dict[str, Any]) -> bool:
    return (
        reply["status"] == "refused"
        and codes(reply) == ["write.result_owner_unknown"]
        and not reply.get("payload")
    )


def test_a_retry_after_an_upgrade_from_rc8_is_refused_and_takes_no_second_number(project: Project) -> None:
    """rc.8 kept the reply under a worktree's folder name, which never shows whose it is: the retry after the
    upgrade is ``write.result_owner_unknown``, names the ``op_id``, writes nothing, and the reply stays."""
    op_id = new_ulid()
    first = project.write(op_id, title="Hinge pin")
    as_rc8(project.folder, op_id)
    files, refs = files_of(project.folder), listed_refs(project.folder)

    again = project.write(op_id, title="Hinge pin")

    assert first["payload"]["decision"] == "DR-001"
    assert _refused_as_unknown(again), again
    assert op_id in again["findings"][0]["message"] and "new op_id" in again["findings"][0]["message"]
    assert (files_of(project.folder), listed_refs(project.folder)) == (files, refs)


def test_a_reply_rc8_kept_for_a_removed_linked_worktree_main_is_refused_in_the_main_worktree(
    run: tuple[Inputs, Any], project: Project
) -> None:
    """The review's case: a linked worktree called ``main`` wrote under rc.8, then ``git worktree remove`` deleted
    it, which leaves its reply under ``main``. The main worktree's call with that ``op_id`` gets no success and no
    decision."""
    linked, worktrees = _linked(run, project, "main")
    op_id = new_ulid()
    written = worktrees.write(linked, op_id, "Pins with a shoulder")
    git(linked.folder, "add", "-A")
    git(linked.folder, "commit", "-q", "-m", "decision")
    assert as_rc8(linked.folder, op_id).endswith(f"/results/main/{op_id}")
    git(project.folder, "worktree", "remove", str(linked.folder))

    refused = worktrees.write(project, op_id, "Pins with a shoulder")

    assert written["payload"]["decision"] == "DR-001"
    assert _refused_as_unknown(refused), refused
    assert project.decisions() == []


def test_after_an_upgrade_a_linked_worktree_rc8_named_after_the_main_worktrees_id_never_answers_its_retry(
    run: tuple[Inputs, Any], project: Project
) -> None:
    """rc.8 kept the linked worktree's reply under its folder name, here the main worktree's id, which never reads
    as the main worktree's result: the main worktree's retry gets its own reply, and the linked one's is refused."""
    worktree_id = site_at(project.folder).state.worktree_id
    linked, worktrees = _linked(run, project, worktree_id)
    op_id = new_ulid()
    first = worktrees.write(project, op_id, "Hinge pin")
    other = worktrees.write(linked, op_id, "Pins with a shoulder")
    assert as_rc8(linked.folder, op_id).endswith(f"/results/{worktree_id}/{op_id}")

    again = worktrees.write(project, op_id, "Hinge pin")
    linked_again = worktrees.write(linked, op_id, "Pins with a shoulder")

    assert (first["status"], other["status"]) == ("ok", "ok")
    assert again["payload"] == first["payload"]
    assert _refused_as_unknown(linked_again), linked_again
    assert linked.decisions() == ["DR-001-pins-with-a-shoulder.md"]


def test_after_an_upgrade_a_linked_worktree_rc8_named_by_id_never_takes_the_main_worktrees_bucket(
    run: tuple[Inputs, Any], project: Project
) -> None:
    """rc.8 kept a reply of a linked worktree whose folder is ``by-id`` at ``<P>/results/by-id/<op_id>``, here with
    the main worktree's id as its ``op_id``. The main worktree's bucket is ``by-id/wt-<wtid>/``, which no rc.8 name
    is, so its next write stores and replays its reply, and the linked one's retry is still refused."""
    worktree_id = site_at(project.folder).state.worktree_id
    linked, worktrees = _linked(run, project, "by-id")
    other = worktrees.write(linked, worktree_id, "Pins with a shoulder")
    legacy = as_rc8(linked.folder, worktree_id)
    op_id = new_ulid()

    first = worktrees.write(project, op_id, "Hinge pin")
    again = worktrees.write(project, op_id, "Hinge pin")
    linked_again = worktrees.write(linked, worktree_id, "Pins with a shoulder")

    project_id = site_at(project.folder).project_id
    assert (legacy, result_ref(site_at(project.folder), op_id)) == (
        f"refs/benchhand/{project_id}/results/by-id/{worktree_id}",
        f"refs/benchhand/{project_id}/results/by-id/wt-{worktree_id}/{op_id}",
    )
    assert (other["status"], first["status"], first["payload"]["decision"]) == ("ok", "ok", "DR-001")
    assert again["payload"] == first["payload"]
    assert _refused_as_unknown(linked_again), linked_again


def test_after_an_upgrade_a_reply_rc8_kept_under_main_beside_a_linked_worktree_main_is_refused_in_both(
    run: tuple[Inputs, Any], project: Project
) -> None:
    """rc.8 kept the replies of the main worktree and of a linked worktree called ``main`` under one name: a retry
    of its ``op_id`` in either is ``write.result_owner_unknown``, and neither writes a decision."""
    linked, worktrees = _linked(run, project, "main")
    op_id = new_ulid()
    first = worktrees.write(project, op_id, "Hinge pin")
    as_rc8(project.folder, op_id)

    refused = [worktrees.write(folder, op_id, "Hinge pin") for folder in (project, linked)]

    assert first["payload"]["decision"] == "DR-001"
    assert all(_refused_as_unknown(reply) for reply in refused), refused
    assert (project.decisions(), linked.decisions()) == (["DR-001-hinge-pin.md"], [])


def test_a_title_with_no_ascii_letter_or_digit_is_refused(project: Project) -> None:
    refused = project.write(title="???")

    assert codes(refused) == ["decision.file_name"] and project.decisions() == []


def test_a_supersedes_naming_no_decision_is_refused_and_writes_nothing(project: Project) -> None:
    refused = project.write(title="New pins", supersedes=["DR-042"])

    assert (refused["status"], codes(refused)) == ("refused", ["decision.reference"])
    assert project.decisions() == []


def test_a_written_decision_reads_back_with_its_lists_and_body(project: Project) -> None:
    project.create("Print in PETG")

    reply = project.create(
        "Press-fit pins", supersedes=["DR-001"], affects=["LMP-0004", "flow"], body="Because.\n"
    )

    assert project.front(reply["path"])["supersedes"] == ["DR-001"]
    assert project.front(reply["path"])["affects"] == ["LMP-0004", "flow"]
    assert project.read(reply["path"])["text"].endswith("+++\nBecause.\n")


def test_a_call_with_no_open_project_is_an_error(run: tuple[Inputs, Any], tmp_path: Path) -> None:
    inputs, chain = run
    project = open_project(inputs, chain, tmp_path)
    inputs.session.current = type(inputs.session.current)()  # a fresh session that no project.open bound

    failed = project.write(title="Anything")

    assert (failed["status"], codes(failed)) == ("error", ["decision.no_project"])


# --- update ----------------------------------------------------------------------------------------------------


def test_a_body_change_keeps_the_number_and_the_file_name(project: Project) -> None:
    created = _three(project)[2]

    updated = project.write(decision_id="DR-003", sha256=created["sha256"], body="A new reason.\n")

    assert updated["status"] == "ok", updated
    assert (updated["payload"]["decision"], updated["payload"]["path"]) == ("DR-003", PINS)
    assert project.decisions()[2] == "DR-003-press-fit-pivot-pins.md"
    assert project.read(PINS)["text"].endswith("+++\nA new reason.\n")


def test_a_stale_start_is_a_write_conflict_and_the_editors_bytes_stay(project: Project) -> None:
    created = _three(project)[2]
    editor = project.read(PINS)["text"].replace("Press-fit", "Press fit") + "an editor's line\n"
    temporary = project.folder / "decisions" / ".editor"
    temporary.write_text(editor, encoding="utf-8")
    os.replace(temporary, project.folder / PINS)

    refused = project.write(decision_id="DR-003", sha256=created["sha256"], body="Mine.\n")

    assert (refused["status"], codes(refused)) == ("refused", ["write.conflict"])
    assert (project.folder / PINS).read_text(encoding="utf-8") == editor


def test_front_matter_with_another_id_is_decision_id_changed(project: Project) -> None:
    _three(project)
    text = (project.folder / PINS).read_text(encoding="utf-8").replace('id = "DR-003"', 'id = "DR-009"')
    (project.folder / PINS).write_text(text, encoding="utf-8")
    before = unchanged(project.folder)

    refused = project.write(decision_id="DR-003", sha256=project.read(PINS)["sha256"], body="Mine.\n")

    assert (refused["status"], codes(refused)) == ("refused", ["decision.id_changed"])
    assert unchanged(project.folder) == before


def test_an_update_of_a_decision_file_that_doesnt_parse_is_refused_and_its_bytes_stay(
    project: Project,
) -> None:
    """Ported from F6's malformed decision: the file the update reads breaks its TOML."""
    _three(project)
    malformed = b'+++\nid = "DR-003"\ntitle = [Press-fit\n+++\nA body.\n'
    (project.folder / PINS).write_bytes(malformed)
    before = unchanged(project.folder)

    refused = project.write(decision_id="DR-003", sha256=project.read(PINS)["sha256"], body="Mine.\n")

    assert (refused["status"], codes(refused)) == ("refused", ["save.invalid"])
    assert refused["findings"][0]["path"] == PINS
    assert unchanged(project.folder) == before


def test_an_update_of_an_unknown_decision_is_refused(project: Project) -> None:
    refused = project.write(decision_id="DR-003", sha256="0" * 64, body="x\n")

    assert (refused["status"], codes(refused)) == ("refused", ["decision.reference"])


def test_an_empty_list_removes_it_and_a_new_one_replaces_it(project: Project) -> None:
    project.create("Print in PETG")
    created = project.create("Pins", supersedes=["DR-001"], affects=["LMP-0004"])

    updated = project.write(
        decision_id="DR-002", sha256=created["sha256"], supersedes=[], affects=["LMP-0005"]
    )

    assert updated["status"] == "ok", updated
    front = project.front(created["path"])
    assert ("supersedes" in front, front["affects"]) == (False, ["LMP-0005"])


def test_a_decision_may_not_supersede_itself(project: Project) -> None:
    created = project.create("Pins")

    refused = project.write(decision_id="DR-001", sha256=created["sha256"], supersedes=["DR-001"])

    assert codes(refused) == ["decision.reference"]


# --- retitle ---------------------------------------------------------------------------------------------------

LINKS = """# Lamp

The pins: [DR-003](decisions/DR-003-press-fit-pivot-pins.md#why), and [ref][pins].

[pins]: ./decisions/DR-003-press-fit-pivot-pins.md

Absolute: [a](/decisions/DR-003-press-fit-pivot-pins.md). With a scheme:
[b](https://example.com/decisions/DR-003-press-fit-pivot-pins.md). Elsewhere:
[c](other/DR-003-press-fit-pivot-pins.md). In a code span: `[d](decisions/DR-003-press-fit-pivot-pins.md)`.

```
[e](decisions/DR-003-press-fit-pivot-pins.md)
```
"""


def _cited(project: Project) -> dict[str, Any]:
    """DR-001 to DR-003, a spec.md that links to DR-003 in every way, and DR-004 whose body links to it."""
    created = _three(project)[2]
    (project.folder / "spec.md").write_text(LINKS, encoding="utf-8")
    project.create("Bushings", body="See [the pins](DR-003-press-fit-pivot-pins.md).\n")
    return created


def test_a_new_title_renames_the_file_and_rewrites_the_relative_links_to_it(project: Project) -> None:
    created = _cited(project)

    retitled = project.write(decision_id="DR-003", sha256=created["sha256"], title="Pins with a shoulder")

    assert retitled["status"] == "ok", retitled
    assert retitled["payload"] | {"sha256": "", "decision_sha256": ""} == {
        "decision": "DR-003",
        "path": SHOULDER,
        "title": "Pins with a shoulder",
        "status": "proposed",
        "created": False,
        "rewritten": ["decisions/DR-004-bushings.md", "spec.md"],
        "sha256": "",
        "decision_sha256": "",
    }
    assert [name for name in project.decisions() if name.startswith("DR-003")] == [
        "DR-003-pins-with-a-shoulder.md"
    ]
    new = "DR-003-pins-with-a-shoulder.md"
    expected = LINKS.replace(
        "](decisions/DR-003-press-fit-pivot-pins.md#why)", f"](decisions/{new}#why)"
    ).replace("[pins]: ./decisions/DR-003-press-fit-pivot-pins.md", f"[pins]: ./decisions/{new}")
    assert (project.folder / "spec.md").read_text(encoding="utf-8") == expected
    assert (
        (project.folder / "decisions/DR-004-bushings.md")
        .read_text(encoding="utf-8")
        .endswith(f"See [the pins]({new}).\n")
    )


def test_a_retry_of_a_retitle_returns_its_first_reply(project: Project) -> None:
    created = _cited(project)
    op_id = new_ulid()
    first = project.write(op_id, decision_id="DR-003", sha256=created["sha256"], title="Pins with a shoulder")

    again = project.write(op_id, decision_id="DR-003", sha256=created["sha256"], title="Pins with a shoulder")

    assert again["payload"] == first["payload"]


def test_a_retry_of_a_finished_retitle_runs_the_b2_of_its_intents_delete_again_before_the_reply(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run that deleted the intent may have died before that delete's B2, so a retry with no intent left runs
    it again before it gives the stored reply (ADR-0032 decision 23; bead bhn-8bx0v)."""
    created = _cited(project)
    arguments = {"decision_id": "DR-003", "sha256": created["sha256"], "title": "Pins with a shoulder"}
    op_id = new_ulid()
    first = project.write(op_id, **arguments)
    barriers: list[str] = []
    real = plan.sync_deleted

    def counted(store: Any, name: str) -> None:
        barriers.append(name)
        real(store, name)

    monkeypatch.setattr(plan, "sync_deleted", counted)

    again = project.write(op_id, **arguments)

    assert (again["status"], again["payload"]) == ("ok", first["payload"])
    assert [name.rsplit("/", 1)[-1] for name in barriers] == ["intent"]


def test_a_failed_b2_of_a_finished_retitles_retry_is_store_sync_failed_and_a_later_retry_gives_the_reply(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A sync that fails on the retry is a finding, not a crash: no payload, refs as they were, and the same op_id
    gives the original reply once the fault is gone (bead bhn-8bx0v)."""
    created = _cited(project)
    arguments = {"decision_id": "DR-003", "sha256": created["sha256"], "title": "Pins with a shoulder"}
    op_id = new_ulid()
    first = project.write(op_id, **arguments)
    refs_before = listed_refs(project.folder)
    files_before = unchanged(project.folder)
    real = plan.sync_deleted

    def failing(store: Any, name: str) -> None:
        raise RefSyncError(name, False, OSError(errno.EIO, "Input/output error"))

    monkeypatch.setattr(plan, "sync_deleted", failing)

    failed = project.write(op_id, **arguments)

    assert failed["status"] == "error", failed
    assert codes(failed) == ["store.sync_failed"]
    assert "payload" not in failed
    assert (listed_refs(project.folder), unchanged(project.folder)) == (refs_before, files_before)

    monkeypatch.setattr(plan, "sync_deleted", real)

    again = project.write(op_id, **arguments)

    assert (again["status"], again["payload"]) == ("ok", first["payload"])


def test_a_slug_rename_without_a_retitle_renames_the_file(project: Project) -> None:
    created = _three(project)[2]

    renamed = project.write(decision_id="DR-003", sha256=created["sha256"], slug="pivot-pins")

    assert renamed["payload"]["path"] == "decisions/DR-003-pivot-pins.md"
    assert project.front("decisions/DR-003-pivot-pins.md")["title"] == "Press-fit pivot pins"


def test_a_retitle_to_the_same_slug_renames_nothing(project: Project) -> None:
    created = _three(project)[2]

    updated = project.write(decision_id="DR-003", sha256=created["sha256"], title="Press-fit, pivot pins")

    assert updated["payload"]["path"] == PINS
    assert project.front(PINS)["title"] == "Press-fit, pivot pins"


def test_a_decision_citing_its_own_file_name_cites_the_new_one(project: Project) -> None:
    """The reply names the bytes the retitle installed, its own link rewritten: the first reply, record.read and a
    retry give one digest, and an approval with it is taken."""
    created = project.create("Pins", body="This one: [me](DR-001-pins.md).\n")
    op_id = new_ulid()
    arguments = {"decision_id": "DR-001", "sha256": created["sha256"], "title": "Shoulder pins"}

    first = project.write(op_id, **arguments)
    again = project.write(op_id, **arguments)

    path = "decisions/DR-001-shoulder-pins.md"
    text = (project.folder / path).read_text(encoding="utf-8")
    assert text.endswith("This one: [me](DR-001-shoulder-pins.md).\n")
    read = project.read(path)
    assert (
        first["payload"]["decision_sha256"] == read["decision_sha256"] == again["payload"]["decision_sha256"]
    )
    assert first["payload"]["sha256"] == read["sha256"] == again["payload"]["sha256"]
    approved = project.approve("DR-001", first["payload"]["decision_sha256"])
    assert approved["status"] == "ok", approved


def test_a_retitle_rewrites_only_the_body_of_a_citing_decision_and_keeps_its_front_matter(
    project: Project,
) -> None:
    """Two affects values that name the old and the new file stay two distinct values: the front matter isn't
    Markdown, and only the body's link changes."""
    created = project.create("Pins")
    affects = ["[a](DR-001-pins.md)", "[a](DR-001-shoulder-pins.md)"]
    project.create("Hinge", affects=affects, body="See [the pins](DR-001-pins.md).\n")
    hinge = project.folder / "decisions/DR-002-hinge.md"
    before = hinge.read_text(encoding="utf-8")

    retitled = project.write(decision_id="DR-001", sha256=created["sha256"], title="Shoulder pins")

    assert retitled["status"] == "ok", retitled
    assert project.front("decisions/DR-002-hinge.md")["affects"] == affects
    after = hinge.read_text(encoding="utf-8")
    assert after == before.replace(
        "See [the pins](DR-001-pins.md)", "See [the pins](DR-001-shoulder-pins.md)"
    )


def test_a_retitle_rewrites_a_note_beside_the_decisions_and_an_encoded_link_and_keeps_a_nested_fence(
    project: Project,
) -> None:
    """``decisions/notes.md`` is a ``decisions/*.md`` that isn't source, a percent-encoded link resolves to the old
    file, and a fence four spaces in, in a list two levels deep, is code."""
    created = project.create("Pins")
    notes = project.folder / "decisions/notes.md"
    notes.write_text("Read [the pins](DR-001-pins.md) first.\n", encoding="utf-8")
    fenced = "- one\n    - two\n\n        ```\n        [x](decisions/DR-001-pins.md)\n        ```\n"
    spec = project.folder / "spec.md"
    spec.write_text(f"# Lamp\n\nThe [pins](decisions/DR-001-%70ins.md).\n\n{fenced}", encoding="utf-8")

    retitled = project.write(decision_id="DR-001", sha256=created["sha256"], title="Shoulder pins")

    assert retitled["status"] == "ok", retitled
    assert retitled["payload"]["rewritten"] == ["decisions/notes.md", "spec.md"]
    assert notes.read_text(encoding="utf-8") == "Read [the pins](DR-001-shoulder-pins.md) first.\n"
    text = spec.read_text(encoding="utf-8")
    assert "The [pins](decisions/DR-001-shoulder-pins.md)." in text
    assert text.endswith(fenced)
    assert (project.folder / "decisions/DR-001-shoulder-pins.md").is_file()


def test_a_second_file_with_the_decisions_number_is_a_duplicate_and_nothing_is_written(
    project: Project,
) -> None:
    created = _three(project)[2]
    (project.folder / SHOULDER).write_text("someone's file\n", encoding="utf-8")
    before = unchanged(project.folder)

    refused = project.write(decision_id="DR-003", sha256=created["sha256"], title="Pins with a shoulder")

    assert (refused["status"], codes(refused)) == ("refused", ["decision.duplicate"])
    assert unchanged(project.folder) == before


# --- statuses only the user's approval sets [O18] ---------------------------------------------------------------


@pytest.mark.parametrize("status", ["accepted", "rejected"])
def test_a_status_only_the_users_approval_sets_is_approval_missing_and_writes_nothing(
    project: Project, status: str
) -> None:
    created = project.create("Pins")
    before = unchanged(project.folder)

    refused_new = project.write(title="Other", status=status)
    refused_update = project.write(decision_id="DR-001", sha256=created["sha256"], status=status)

    assert codes(refused_new) == codes(refused_update) == ["decision.approval_missing"]
    assert refused_new["next_actions"][0]["tool"] == "record.approve_decision"
    assert unchanged(project.folder) == before


def test_an_update_of_an_accepted_decision_writes_it_back_as_proposed_without_its_approval(
    project: Project,
) -> None:
    created = project.create("Pins")
    approved = project.approve("DR-001", created["decision_sha256"])
    assert approved["status"] == "ok", approved

    updated = project.write(decision_id="DR-001", sha256=approved["payload"]["sha256"], body="Changed.\n")

    assert updated["payload"]["status"] == "proposed"
    front = project.front(created["path"])
    assert (front["status"], "approval" in front) == ("proposed", False)


# --- bounds [ADR-0026] ------------------------------------------------------------------------------------------

CAP = 4 * 1024 * 1024
FRONT = 'id = "{id}"\ntitle = "{title}"\nstatus = "proposed"\ndate = "2026-12-22"\n'


def _near_the_cap(project: Project, name: str, identifier: str, title: str, link: str = "") -> Path:
    """A valid decision written by hand, 16 bytes under the cap every reader of a decision reads."""
    front = FRONT.format(id=identifier, title=title)
    head = f"+++\n{front}+++\n{link}"
    return _hand_written(project, name, front, link + "x" * (CAP - 16 - len(head.encode())) + "\n")


def test_an_approval_that_takes_a_decision_past_the_cap_is_refused_and_writes_nothing(
    project: Project,
) -> None:
    file = _near_the_cap(project, "DR-001-pins.md", "DR-001", "Pins")
    loaded = parse_decision("decisions/DR-001-pins.md", file.read_text(encoding="utf-8"))
    assert loaded.document is not None  # record.read's reply of a file this large is cut, so it is taken here
    digest = decision_digest(loaded.document, loaded.body or "")
    before = unchanged(project.folder)

    # over MCP a digest whose text the result bound withheld is never approved, so the command surface runs it
    approval = {"by": "Sjors", "channel": "chat", "quote": "Yes", "status": "accepted"}
    refused = project.call(
        APPROVE, {"op_id": new_ulid(), "id": "DR-001", "decision_sha256": digest, **approval}, Surface.cli
    )

    assert (refused["status"], codes(refused)) == ("refused", ["record.too_large"])
    assert unchanged(project.folder) == before


def test_a_retitle_that_takes_the_decision_past_the_cap_is_refused_and_changes_no_file(
    project: Project,
) -> None:
    file = _near_the_cap(project, "DR-001-pins.md", "DR-001", "Pins")
    before = files_of(project.folder)

    refused = project.write(
        decision_id="DR-001", sha256=sha256(file), title="Pins with a shoulder, pressed in at both ends"
    )

    assert (refused["status"], codes(refused)) == ("refused", ["record.too_large"])
    assert files_of(project.folder) == before


def test_a_retitle_whose_longer_link_takes_a_citing_decision_past_the_cap_is_refused_and_changes_no_file(
    project: Project,
) -> None:
    created = project.create("Pins")
    _near_the_cap(project, "DR-002-hinge.md", "DR-002", "Hinge", "See [the pins](DR-001-pins.md).\n")
    before = files_of(project.folder)

    refused = project.write(decision_id="DR-001", sha256=created["sha256"], title="Pins with a long shoulder")

    assert (refused["status"], codes(refused)) == ("refused", ["record.too_large"])
    assert refused["findings"][0]["path"] == "decisions/DR-002-hinge.md"
    assert files_of(project.folder) == before


def test_an_update_of_a_decision_with_a_65536_byte_title_refuses_or_stores_a_reply_it_replays(
    project: Project,
) -> None:
    file = _hand_written(project, "DR-001-pins.md", FRONT.format(id="DR-001", title="x" * 65_536))
    before = unchanged(project.folder)
    op_id = new_ulid()

    first = project.write(op_id, decision_id="DR-001", sha256=sha256(file), body="Changed.\n")

    if first["status"] != "ok":
        assert unchanged(project.folder) == before
        return
    again = project.write(op_id, decision_id="DR-001", sha256=sha256(file), body="Changed.\n")
    assert again["status"] == "ok" and again["payload"] == first["payload"]


def test_a_by_or_quote_past_its_bound_is_refused_by_the_contract(project: Project) -> None:
    created = project.create("Pins")

    long_by = project.approve("DR-001", created["decision_sha256"], by="x" * 201)
    long_quote = project.approve("DR-001", created["decision_sha256"], quote="x" * 4001)

    assert codes(long_by) == codes(long_quote) == ["chain.validation.argument_invalid"]
    assert (
        long_by["findings"][0]["argument"]["pointer"],
        long_quote["findings"][0]["argument"]["pointer"],
    ) == (
        "/by",
        "/quote",
    )


def test_a_retitle_whose_documents_are_past_the_link_read_budget_is_refused(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    created = project.create("Pins")
    (project.folder / "spec.md").write_text(
        "See [the pins](decisions/DR-001-pins.md).\n" * 10, encoding="utf-8"
    )
    monkeypatch.setattr(decision_rename, "MAX_LINKED_BYTES", 100, raising=False)  # the old writer had none
    before = files_of(project.folder)

    refused = project.write(decision_id="DR-001", sha256=created["sha256"], title="Shoulder pins")

    assert (refused["status"], codes(refused)) == ("refused", ["record.too_large"])
    assert refused["findings"][0]["subject"] == "record.link_bytes"
    assert files_of(project.folder) == before
