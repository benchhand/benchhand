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

import os
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.project.ulid import new_ulid
from git_support import plain_git

from .decision_support import Inputs, Project, codes, open_project, server, unchanged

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
    created = project.create("Pins", body="This one: [me](DR-001-pins.md).\n")

    project.write(decision_id="DR-001", sha256=created["sha256"], title="Shoulder pins")

    text = (project.folder / "decisions/DR-001-shoulder-pins.md").read_text(encoding="utf-8")
    assert text.endswith("This one: [me](DR-001-shoulder-pins.md).\n")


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
