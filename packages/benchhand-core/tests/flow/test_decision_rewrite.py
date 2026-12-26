# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A decision rewrite keeps its number (spec 012, FR-013, FR-014, FR-071, SC-007; bead `bhn-pl62`).

A rewrite of a decision's body and front-matter fields goes through `update_decision`, like a retitle: the decision
keeps its id and its file number, and every citation of it still resolves. The register cases IR-240 and IR-214 and
the prototype's `reference/skills/cad-record/tests/test_decision_records.py` cases on `superseded_by` and the file
number run by their own names. The retitle's recovery cases reuse the flow write's crash fixture
(`test_flow_write.py`): a writer killed by `os._exit` at one step of its record transaction."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decisions import DecisionUpdate, RecordStoreDecisionWriter, update_decision
from benchhand_core.record import store
from benchhand_core.record.model import Decision, as_json
from store_support import patch_store

from .test_decision_update import CITING, DECISIONS, INDEX, NOTE, PINS, boundary, cite_pins, tree
from .test_decision_writer import design, write
from .test_flow_write import CRASH_HOOK, crash_child

SHOULDER = "DR-003-press-fit-pivot-pins-with-a-shoulder.md"
RETITLE = "Press-fit pivot pins, with a shoulder"
SUPERSEDED = f"{DECISIONS}/DR-002-rebaseline-part-mass-targets-from-f3-references.md"
SUPERSEDING = f"{DECISIONS}/DR-004-bushings-lampholder-insert-and-retaining-rings-for-production.md"
NEW_BODY = "\n# Rewritten\n\n## Context and Problem Statement\n\nThe rewrite replaces the whole body.\n"


def raw_front(root: Path, path: str) -> dict[str, object]:
    """The front matter of the file at `path`, parsed from its YAML text alone."""
    return yaml.safe_load((root / path).read_text(encoding="utf-8").split("---\n")[1])


@pytest.fixture
def empty(tmp_path: Path) -> Path:
    """A project folder with no record at all."""
    root = tmp_path / "project"
    root.mkdir()
    return root


@pytest.fixture
def cited(lamp_arm: Path) -> Path:
    cite_pins(lamp_arm)
    return lamp_arm


def never_removed(monkeypatch: pytest.MonkeyPatch, name: str) -> list[str]:
    """Make every unlink, remove, and rename or replace away from a file called `name` raise, and record each
    replace onto it; the list of those replaces, by file name."""
    replaced: list[str] = []

    def guarded(real: Callable[..., Any], moves: bool) -> Callable[..., Any]:
        def call(path: Any, *rest: Any, **options: Any) -> Any:
            if os.path.basename(os.fspath(path)) == name:
                raise AssertionError(f"{name} was removed or moved away")
            if moves and os.path.basename(os.fspath(rest[0])) == name:
                replaced.append(name)
            return real(path, *rest, **options)

        return call

    for attribute in ("unlink", "remove"):
        monkeypatch.setattr(os, attribute, guarded(getattr(os, attribute), moves=False))
    for attribute in ("rename", "replace"):
        monkeypatch.setattr(os, attribute, guarded(getattr(os, attribute), moves=True))
    monkeypatch.setattr(Path, "unlink", guarded(Path.unlink, moves=False))
    return replaced


# --- the rewrite (FR-014, SC-007) ---------------------------------------------------------------------------


def test_a_new_decision_takes_the_number_after_the_highest_and_a_rewrite_keeps_its_number(
    empty: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """IR-240: DR-002 of four decisions is rewritten, body and front-matter fields, in place. It keeps its id and
    its file, which is never unlinked, removed or moved away, DR-001's `superseded_by` and DR-004's link still
    resolve to it, and the next new decision is DR-005."""
    for title in ("Use aluminium", "Use steel", "Use brass", "Use bronze"):
        assert write(empty, design(title)).findings == ()
    superseded = update_decision(
        boundary(empty), DecisionUpdate("DR-001", status="superseded", superseded_by=("DR-002",))
    )
    assert superseded.findings == ()
    linking = empty / DECISIONS / "DR-004-use-bronze.md"
    linking.write_text(linking.read_text(encoding="utf-8") + "\nSee [DR-002](DR-002-use-steel.md).\n")
    names = sorted(path.name for path in (empty / DECISIONS).iterdir())
    replaced = never_removed(monkeypatch, "DR-002-use-steel.md")

    outcome = update_decision(
        boundary(empty), DecisionUpdate("DR-002", body=NEW_BODY, fields={"decision_makers": ["Sjors", "Ana"]})
    )

    assert outcome.findings == () and outcome.rewritten == ()
    assert replaced == ["DR-002-use-steel.md"]  # the one write of the live file is an atomic replace onto it
    monkeypatch.undo()
    assert sorted(path.name for path in (empty / DECISIONS).iterdir()) == names
    rewritten = store.read_decision(empty, "DR-002-use-steel.md")
    assert (rewritten.id, rewritten.front.title, rewritten.body) == ("DR-002", "Use steel", NEW_BODY)
    assert as_json(rewritten.front)["decision_makers"] == ["Sjors", "Ana"]
    assert as_json(store.read_decision(empty, "DR-001-use-aluminium.md").front)["superseded_by"] == ["DR-002"]
    assert "[DR-002](DR-002-use-steel.md)" in linking.read_text(encoding="utf-8")
    assert "| [DR-002](DR-002-use-steel.md) | Use steel |" in (empty / INDEX).read_text(encoding="utf-8")
    assert write(empty, design("Use titanium")).decision_id == "DR-005"


def test_a_retitled_decision_renames_its_file_and_rewrites_every_link_and_a_rewritten_superseding_one_stays_readable(
    cited: Path,
) -> None:
    """IR-214 (FR-013, SC-007): a retitle of DR-003 leaves no link in the record or the index at its old file name.
    DR-004, which supersedes DR-002, is then rewritten in place; it keeps its file, and DR-002, which names it in
    `superseded_by`, stays valid."""
    retitled = update_decision(boundary(cited), DecisionUpdate("DR-003", title=RETITLE))
    assert retitled.findings == () and set(retitled.rewritten) == {INDEX, CITING, NOTE}
    after = tree(cited)
    assert f"{DECISIONS}/{PINS}" not in after and f"{DECISIONS}/{SHOULDER}" in after
    assert not (cited / DECISIONS / PINS).exists() and (cited / DECISIONS / SHOULDER).is_file()
    assert (
        after[CITING]
        .decode()
        .endswith(
            "\nSee [the pins](DR-003-press-fit-pivot-pins-with-a-shoulder.md#context) and"
            " `[x](DR-003-press-fit-pivot-pins.md)`.\n\n```\n[x](DR-003-press-fit-pivot-pins.md)\n```\n"
        )
    )
    assert (
        after[NOTE]
        .decode()
        .endswith("# pins: [DR-003](../../decisions/DR-003-press-fit-pivot-pins-with-a-shoulder.md)\n")
    )
    assert (
        "| [DR-003](DR-003-press-fit-pivot-pins-with-a-shoulder.md) | Press-fit pivot pins, with a shoulder"
        " | superseded | 2026-10-26 |"
    ) in after[INDEX].decode().splitlines()
    assert all(PINS not in after[path].decode() for path in after if path != CITING)
    assert (
        update_decision(
            boundary(cited), DecisionUpdate("DR-002", status="superseded", superseded_by=("DR-004",))
        ).findings
        == ()
    )

    outcome = update_decision(
        boundary(cited), DecisionUpdate("DR-004", body=NEW_BODY, fields={"consulted": ["Machinist"]})
    )

    assert outcome.findings == () and outcome.decision is not None
    assert f"{DECISIONS}/{outcome.decision.file_name}" == SUPERSEDING
    assert store.read_decision(cited, Path(SUPERSEDING).name).body == NEW_BODY
    assert as_json(store.read_decision(cited, Path(SUPERSEDED).name).front)["superseded_by"] == ["DR-004"]
    assert store.read_record(cited).errors == []
    store.load_record(cited)


OWN_FIELDS = {
    "id": "DR-002",
    "title": "Another title",
    "status": "accepted",
    "superseded_by": ["DR-004"],
    "slug": "another-slug",
}


@pytest.mark.parametrize(("key", "value"), OWN_FIELDS.items(), ids=list(OWN_FIELDS))
def test_a_rewrite_field_that_has_its_own_update_field_is_refused_and_writes_nothing(
    cited: Path, key: str, value: object
) -> None:
    before = tree(cited)

    outcome = update_decision(boundary(cited), DecisionUpdate("DR-003", body=NEW_BODY, fields={key: value}))

    assert outcome.decision is None and outcome.rewritten == ()
    assert [(finding.code, finding.path, finding.pointer) for finding in outcome.findings] == [
        ("record.schema", "design/decisions", f"/{key}")
    ]
    assert tree(cited) == before


def test_a_rewrite_and_retitle_with_an_own_field_is_refused_before_the_taken_new_name_is_seen(
    cited: Path,
) -> None:
    """A rewrite's `fields` that name `status` are refused with `record.schema` before anything on disk is
    judged, even when the retitle's new file name is taken by a folder, which alone gives `flow.write.conflict`."""
    (cited / DECISIONS / "DR-003-taken.md").mkdir()
    before = tree(cited)

    outcome = update_decision(
        boundary(cited), DecisionUpdate("DR-003", title="Taken", body=NEW_BODY, fields={"status": "accepted"})
    )

    assert outcome.decision is None and outcome.rewritten == ()
    assert [(finding.code, finding.path, finding.pointer) for finding in outcome.findings] == [
        ("record.schema", "design/decisions", "/status")
    ]
    assert tree(cited) == before and (cited / DECISIONS / "DR-003-taken.md").is_dir()


def test_a_rewrite_field_set_to_none_removes_the_key_and_keeps_the_rest(empty: Path) -> None:
    assert write(empty, design(decision_makers=["Sjors"], consulted=["Machinist"])).findings == ()
    name = "DR-001-press-fit-pivot-pins.md"
    body = store.read_decision(empty, name).body

    outcome = update_decision(boundary(empty), DecisionUpdate("DR-001", fields={"decision_makers": None}))

    assert outcome.findings == ()
    front = raw_front(empty, f"{DECISIONS}/{name}")
    assert "decision_makers" not in front and front["consulted"] == ["Machinist"]
    assert store.read_decision(empty, name).body == body


# --- the prototype's cases, by name ---------------------------------------------------------------------------


def test_superseded_by_is_written_as_a_front_matter_list(lamp_arm: Path) -> None:
    outcome = update_decision(
        boundary(lamp_arm), DecisionUpdate("DR-002", status="superseded", superseded_by=("DR-004",))
    )

    assert outcome.findings == ()
    assert raw_front(lamp_arm, SUPERSEDED)["superseded_by"] == ["DR-004"]
    assert as_json(store.read_decision(lamp_arm, Path(SUPERSEDED).name).front)["superseded_by"] == ["DR-004"]


REPLACEMENTS = {
    "absent": (("DR-099",), "decision.reference"),
    "malformed": (("DR-9",), "record.schema"),
    "itself": (("DR-002",), "decision.reference"),
    "twice": (("DR-004", "DR-004"), "record.schema"),
}


@pytest.mark.parametrize(("names", "code"), REPLACEMENTS.values(), ids=list(REPLACEMENTS))
def test_superseded_by_must_name_an_existing_other_record(
    lamp_arm: Path, names: tuple[str, ...], code: str
) -> None:
    before = tree(lamp_arm)

    outcome = update_decision(
        boundary(lamp_arm), DecisionUpdate("DR-002", status="superseded", superseded_by=names)
    )

    assert outcome.decision is None and [finding.code for finding in outcome.findings] == [code]
    assert tree(lamp_arm) == before


def test_the_file_number_names_the_record_not_the_title(lamp_arm: Path) -> None:
    """After a retitle the file is `DR-003-a-b.md`: its number is the record's, its slug the new title's."""
    outcome = update_decision(boundary(lamp_arm), DecisionUpdate("DR-003", title="A b"))

    assert outcome.findings == ()
    read = store.read_decision(lamp_arm, "DR-003-a-b.md")
    assert (read.id, read.slug) == ("DR-003", "a-b")


# --- an interrupted retitle and its recovery (FR-071) -----------------------------------------------------------

_CRASHER = (
    CRASH_HOOK
    + r"""
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decisions import DecisionUpdate, RecordStoreDecisionWriter, update_decision

os.unlink = crashing(os.unlink, at=0)
update_decision(WriteBoundary(root, RecordStoreDecisionWriter()), DecisionUpdate("DR-003", title=plan["title"]))
"""
)
"""A retitle of DR-003, killed at `plan["crash"]` (`CRASH_HOOK`), or right after its first `os.unlink` of it."""


def crashed_retitle(root: Path, name: str) -> None:
    crash_child(root, _CRASHER, {"crash": name, "title": RETITLE})


NONE_OF_IT, ALL_OF_IT = "none", "all"


def record_tree(root: Path) -> dict[str, bytes]:
    """`tree` without the staging copies (`.<name>.<token>.tmp`) a writer killed between its staging and its link
    leaves beside a target; no reader of the record reads one."""
    return {
        path: data
        for path, data in tree(root).items()
        if not (Path(path).name.startswith(".") and path.endswith(".tmp"))
    }


RETITLE_CRASH_POINTS = {
    "journal-named": ("journal", NONE_OF_IT),
    "new-name-linked": (SHOULDER, NONE_OF_IT),
    "old-name-removed": (PINS, NONE_OF_IT),
    "citing-decision-replaced": (Path(CITING).name, NONE_OF_IT),
    "index-replaced": ("index.md", NONE_OF_IT),
    "linked-note-replaced": ("part.yaml", NONE_OF_IT),
    "generation-bumped": ("generation", NONE_OF_IT),
    "journal-renamed-away": (store._DISCARD_PREFIX, ALL_OF_IT),
}


@pytest.mark.parametrize("point", RETITLE_CRASH_POINTS.values(), ids=RETITLE_CRASH_POINTS.keys())
def test_a_retitle_interrupted_after_staging_and_recovered_gives_all_of_it_or_none(
    cited: Path, point: tuple[str, str]
) -> None:
    """A retitle killed at one step of its record transaction, then recovered by the next write session: the file
    names, the links and the index match, with the whole retitle or none of it."""
    name, expected = point
    before = tree(cited)

    crashed_retitle(cited, name)
    with boundary(cited).write([]) as session:
        recovered = [finding.code for finding in session.state.records]

    assert not (cited / store.TXN_JOURNAL).exists()
    after = record_tree(cited)
    if expected == NONE_OF_IT:
        assert recovered == ["record.transaction_recovered"]
        assert after == before
    else:
        assert recovered == []
        assert f"{DECISIONS}/{PINS}" not in after and f"{DECISIONS}/{SHOULDER}" in after
        assert f"[DR-003]({SHOULDER})" in after[INDEX].decode()
        assert f"]({SHOULDER}#context)" in after[CITING].decode()
        assert f"../../decisions/{SHOULDER})" in after[NOTE].decode()
    assert store.read_record(cited).errors == []


def test_a_linked_document_edited_after_an_interrupted_retitle_refuses_writes_with_recovery_conflict(
    cited: Path,
) -> None:
    """Spec 005 FR-081: a retitle is killed once the linked part note is published, before its commit point, and
    the note is then edited by hand. The next update's recovery leaves the journal and every file as they are and
    refuses with `record.recovery_conflict`, naming the note."""
    crashed_retitle(cited, "part.yaml")
    edited = (cited / NOTE).read_text(encoding="utf-8") + "# edited by hand\n"
    (cited / NOTE).write_text(edited, encoding="utf-8")
    left = tree(cited)
    journal = (cited / store.TXN_JOURNAL).read_bytes()

    outcome = update_decision(boundary(cited), DecisionUpdate("DR-002", status="accepted"))

    assert outcome.decision is None
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("record.recovery_conflict", store.TXN_JOURNAL)
    ]
    assert NOTE in outcome.findings[0].message
    assert (cited / store.TXN_JOURNAL).read_bytes() == journal
    assert tree(cited) == left


def test_a_linked_note_edited_after_the_retitle_read_it_gives_a_conflict_and_the_decision_stays_unrenamed(
    cited: Path,
) -> None:
    """A save of the part note after the retitle read it, caught before publication, gives `flow.write.conflict`
    on the note; the editor's change stands, and nothing of the retitle is written."""
    note = cited / NOTE

    class Saving(RecordStoreDecisionWriter):
        def render_update(self, decision: Decision) -> tuple[str, str]:
            note.write_text(note.read_text(encoding="utf-8") + "# edited by hand\n", encoding="utf-8")
            return super().render_update(decision)

    before = tree(cited)

    outcome = update_decision(WriteBoundary(cited, Saving()), DecisionUpdate("DR-003", title=RETITLE))

    assert outcome.decision is None
    assert [(finding.code, finding.path) for finding in outcome.findings] == [
        ("flow.write.conflict", "design/parts/LMP-0001/part.yaml")
    ]
    edited = before[NOTE] + b"# edited by hand\n"
    assert note.read_bytes() == edited
    assert tree(cited) == before | {NOTE: edited}
    assert (cited / DECISIONS / PINS).is_file() and not (cited / DECISIONS / SHOULDER).exists()


def test_a_refused_retitle_leaves_every_linked_document_byte_identical(
    cited: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A retitle that has read and rewritten its linked documents, refused by its record transaction, writes none
    of them."""
    patch_store(monkeypatch, "MAX_JOURNAL_BYTES", 1024)
    before = tree(cited)

    outcome = update_decision(boundary(cited), DecisionUpdate("DR-003", title=RETITLE))

    assert outcome.decision is None and outcome.rewritten == ()
    assert [finding.code for finding in outcome.findings] == [store.TRANSACTION_TOO_LARGE]
    after = tree(cited)
    assert {path: after[path] for path in (INDEX, CITING, NOTE)} == {
        path: before[path] for path in (INDEX, CITING, NOTE)
    }
    assert after == before


def test_a_rewrite_keeps_its_own_copy_of_fields_so_a_later_change_to_the_callers_mapping_changes_nothing() -> (
    None
):
    """The update snapshots `fields` when it is made: a key the caller adds to its own mapping afterwards, here
    the reserved `title`, is in neither the reserved-key check nor the write (#379 delta1)."""
    mine: dict[str, object] = {"note": "kept"}
    update = DecisionUpdate("DR-002", fields=mine)
    mine["title"] = "Use aluminium"
    assert dict(update.fields or {}) == {"note": "kept"}
    with pytest.raises(TypeError):
        update.fields["title"] = "Use aluminium"  # type: ignore[index]
