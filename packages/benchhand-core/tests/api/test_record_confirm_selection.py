# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`record.write_decision` with `confirm` (spec 013 FR-046, FR-049, FR-051; bead `bhn-zqzeo`): a new design decision
confirms a selection candidate, and the decision and the confirmed `selection.yaml` are one commit or nothing. Each
test calls the tool through the chain on the lamp-arm record copied into tmp_path, with a final machined candidate
for the first part. The lamp-arm decisions are DR-001 to DR-010, so the decision a confirmation writes is DR-011."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.record.selection import refresh
from benchhand_core.record.selection.digest import is_current
from benchhand_core.record.store import load_record
from flow.conftest import lamp_arm as lamp_arm  # noqa: F401  (a fixture the `ready` fixture needs)
from record.selection.test_confirm import (  # noqa: F401  (`ready` is a fixture)
    FIRST_PART,
    change_input,
    ready,
    reviewed,
    selection_data,
)

from api.test_record_write_decision import call, files_under

SELECTION = "design/manufacturing/selection.yaml"
DECISION_FILE = "design/decisions/DR-011-confirm-the-machined-bracket.md"
TITLE = "Confirm the machined bracket"


def arguments(digest: str, candidate: str = "machined") -> dict[str, Any]:
    return {
        "title": TITLE,
        "status": "accepted",
        "body": "# Confirm the machined bracket\n\nThe user reviewed the report.\n",
        "confirm": {"report_sha256": digest, "part": FIRST_PART, "candidate": candidate},
    }


def test_a_matching_digest_writes_the_decision_and_the_confirmed_selection_in_one_commit(ready: Path) -> None:  # noqa: F811
    digest = reviewed(ready)
    before = files_under(ready)

    shown = call(ready, arguments(digest))

    assert shown.status is EnvelopeStatus.ok, shown.findings
    assert shown.model_dump(mode="json")["payload"]["decision"] == "DR-011"
    after = files_under(ready)
    changed = {path for path in after if before.get(path) != after[path]}
    assert changed == {DECISION_FILE, SELECTION, "design/decisions/index.md"}
    data = selection_data(ready)
    assert (data["status"], data["assessment"]["decision"]) == ("confirmed", "DR-011")
    assert data["recommendation"]["primary"] == "machined"
    assert "id: DR-011" in (ready / DECISION_FILE).read_text(encoding="utf-8")
    assert is_current(load_record(ready)) is True


def test_a_stale_digest_is_refused_with_confirm_stale_and_writes_nothing(ready: Path) -> None:  # noqa: F811
    digest = reviewed(ready)
    change_input(ready)
    before = files_under(ready)

    shown = call(ready, arguments(digest))

    assert shown.status is EnvelopeStatus.refused
    assert [f.code for f in shown.findings] == ["selection.confirm_stale"]
    assert files_under(ready) == before


def test_an_input_changed_between_confirm_and_commit_is_refused_with_a_write_conflict(
    ready: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    digest = reviewed(ready)
    original = refresh.SelectionRefresh.confirm
    edited: dict[str, bytes] = {}

    def confirm_then_edit(self: refresh.SelectionRefresh, *args: Any, **kwargs: Any) -> refresh.Confirmation:
        confirmation = original(self, *args, **kwargs)
        change_input(ready)  # a concurrent editor saves a selection input after the confirmation read it
        edited.update(files_under(ready))
        return confirmation

    monkeypatch.setattr(refresh.SelectionRefresh, "confirm", confirm_then_edit)

    shown = call(ready, arguments(digest))

    assert shown.status is EnvelopeStatus.refused
    assert [f.code for f in shown.findings] == ["flow.write.conflict"]
    assert edited, "the edit ran between the confirmation and the commit"
    assert files_under(ready) == edited, "only the editor's change is on disk"


def test_a_part_added_between_confirm_and_commit_is_refused_with_a_write_conflict(
    ready: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    digest = reviewed(ready)
    original = refresh.SelectionRefresh.confirm
    added = ready / "design/parts/ZZ-9999/part.yaml"
    edited: dict[str, bytes] = {}

    def confirm_then_add(self: refresh.SelectionRefresh, *args: Any, **kwargs: Any) -> refresh.Confirmation:
        confirmation = original(self, *args, **kwargs)
        added.parent.mkdir()  # a concurrent editor adds a valid part after the confirmation listed the parts
        text = (ready / f"design/parts/{FIRST_PART}/part.yaml").read_text(encoding="utf-8")
        added.write_text(text.replace(FIRST_PART, "ZZ-9999"), encoding="utf-8")
        edited.update(files_under(ready))
        return confirmation

    monkeypatch.setattr(refresh.SelectionRefresh, "confirm", confirm_then_add)

    shown = call(ready, arguments(digest))

    assert shown.status is EnvelopeStatus.refused
    assert [f.code for f in shown.findings] == ["flow.write.conflict"]
    assert edited, "the part was added between the confirmation and the commit"
    assert files_under(ready) == edited, "only the editor's part is on disk"


@pytest.mark.parametrize(
    "change",
    [{"status": "proposed"}, {"decision_id": "DR-002"}, {"slug": "confirm-it"}],
    ids=["not accepted", "an update", "a slug"],
)
def test_a_confirmation_that_isnt_a_new_accepted_decision_is_refused_before_anything_runs(
    ready: Path,  # noqa: F811
    change: dict[str, Any],
) -> None:
    before = files_under(ready)

    shown = call(ready, {**arguments(reviewed(ready)), **change})

    assert shown.status is EnvelopeStatus.error
    assert {f.code for f in shown.findings} == {"chain.validation.argument_invalid"}
    assert files_under(ready) == before
