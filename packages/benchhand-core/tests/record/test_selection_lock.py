# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The selection file under spec 001's lock span (001 FR-061; bead bhn-zu8y).

Spec 013's refresh writes `manufacturing/selection.yaml` only while it holds the project lock, and a flow write
may carry the file as an effect. Both run on a copy of the migrated lamp-arm record in tmp_path."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.flow.decision_writer import FlowDecisionWriter
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordError
from benchhand_core.storage import lock as lock_module

SELECTION = documents.manufacturing("selection")
SOURCE_DECISION = "DR-004-bushings-lampholder-insert-and-retaining-rings-for-production.md"


def test_a_selection_write_without_the_project_lock_is_refused_with_record_busy(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refresh's save of selection.yaml waits out the lock's bound, here shortened, while a flow write holds
    the project lock, and is refused with one record.busy; selection.yaml is as it was."""
    monkeypatch.setattr(lock_module, "LOCK_WAIT_SECONDS", 0.2)
    before = (lamp_arm / SELECTION.path).read_bytes()
    refreshed = before.decode() + "# refreshed\n"

    with WriteBoundary(lamp_arm, FlowDecisionWriter()).write([SELECTION.path]):
        with pytest.raises(RecordError) as caught:
            store.save_document_text(lamp_arm, SELECTION, refreshed)

    assert [finding.code for finding in caught.value.findings()] == ["record.busy"]
    assert (lamp_arm / SELECTION.path).read_bytes() == before


def test_a_selection_write_with_no_lock_held_publishes(lamp_arm: Path) -> None:
    """The refusal above comes from the held lock: the same save with no other writer is written."""
    refreshed = (lamp_arm / SELECTION.path).read_text(encoding="utf-8") + "# refreshed\n"

    store.save_document_text(lamp_arm, SELECTION, refreshed)

    assert (lamp_arm / SELECTION.path).read_text(encoding="utf-8") == refreshed


def test_the_write_boundary_commits_selection_yaml_as_a_flow_effect(lamp_arm: Path) -> None:
    """spec 013's confirmation publishes a decision and selection.yaml together: the boundary writes both."""
    refreshed = (lamp_arm / SELECTION.path).read_text(encoding="utf-8") + "# confirmed\n"

    with WriteBoundary(lamp_arm, FlowDecisionWriter()).write([SELECTION.path]) as session:
        outcome = session.commit(store.read_decision(lamp_arm, SOURCE_DECISION), {SELECTION.path: refreshed})

    assert outcome.written and outcome.findings == ()
    assert (lamp_arm / SELECTION.path).read_text(encoding="utf-8") == refreshed
