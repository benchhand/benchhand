# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The annotation edits in design/annotations.yaml (spec 005, FR-084): each edit's id appears once in its
subject's set, across every entry kind, which the contract can't state. A record without the file gives no
finding (FR-042). The reference, mismatch and orphan-edit rules (FR-040, FR-037) are spec 005's annotation rules
task, T026 in its tasks.graph.json."""

from __future__ import annotations

from collections.abc import Iterator

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.model import AnnotationEdits

ANNOTATIONS = documents.ANNOTATIONS.path
# The entry kinds of a set, as its keys name them, in the contract's order.
ENTRY_KINDS = ("groups", "callouts", "materials", "finishes", "notes", "welds", "assembly_steps")


def _duplicate_ids(subject: str, edits: AnnotationEdits) -> Iterator[Finding]:
    """One finding at each edit of `subject`'s set whose id an earlier edit of the set already holds."""
    seen: set[str] = set()
    edit_set = edits.sets[subject]
    for kind in ENTRY_KINDS:
        for index, edit in enumerate(getattr(edit_set, kind) or ()):
            if edit.id in seen:
                message = (
                    f"the edit at sets/{subject}/{kind}/{index} repeats the id of an earlier edit in its set; "
                    "each edit id appears once in its set"
                )
                location = pointer("sets", subject, kind, index, "id")
                yield error(
                    "annotations.duplicate_id", ANNOTATIONS, message, pointer=location, subject=edit.id
                )
            seen.add(edit.id)


def check(edits: AnnotationEdits) -> list[Finding]:
    """The annotation findings on a contract-valid design/annotations.yaml."""
    return [finding for subject in edits.sets for finding in _duplicate_ids(subject, edits)]
