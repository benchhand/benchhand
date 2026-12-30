# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The selection file under spec 001's lock span (001 FR-061; bead bhn-zu8y).

Spec 013's refresh writes `manufacturing/selection.yaml` only while it holds the project lock, and a flow write
may carry the file as an effect. Both run on a copy of the migrated lamp-arm record in tmp_path."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record import documents, store

SELECTION = documents.manufacturing("selection")
SOURCE_DECISION = "DR-004-bushings-lampholder-insert-and-retaining-rings-for-production.md"


def test_a_selection_write_with_no_lock_held_publishes(lamp_arm: Path) -> None:
    """The refusal above comes from the held lock: the same save with no other writer is written."""
    refreshed = (lamp_arm / SELECTION.path).read_text(encoding="utf-8") + "# refreshed\n"

    store.save_document_text(lamp_arm, SELECTION, refreshed)

    assert (lamp_arm / SELECTION.path).read_text(encoding="utf-8") == refreshed
