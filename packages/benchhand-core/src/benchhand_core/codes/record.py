# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of record: reading, validating and writing the record."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "record.busy": "another process holds the record's lock",
    "record.changed_on_disk": "a record file changed on disk after an update read it, so nothing was written",
    "record.check_skipped": "a check didn't run, because a document it needs can't be used",
    "record.commit_unconfirmed": "an update is in place, but its commit isn't known to be on disk",
    "record.csv_columns": "a CSV header lacks a required column, or names an unknown or repeated one",
    "record.csv_row_width": "a CSV row has more or fewer fields than its header",
    "record.edit_unsupported": "record.edit changes only a project file with a contract: a decision goes through record.write_decision, and a file with no contract through the agent's own editor",
    "record.empty": "a project file has no bytes: it was emptied or never written",
    "record.error": "a record document can't be read or written, with no more specific code",
    "record.evidence_anchor": "a record's evidence anchor doesn't match the evidence it names",
    "record.evidence_anchor_unassessed": "a record's evidence anchor has no assessment to compare with",
    "record.list_capped": "record.list reached a bound of the call, more files than its payload holds, more folder entries than its walk looks at or more bytes than it reads, so it lists the files it reached and names what it left out",
    "record.missing": "a required record file is missing",
    "record.no_parts": "the record has no part where its stage needs one",
    "record.path_outside": (
        "a record path leads out of the design/ folder through a link, or design/ is itself a link, so it isn't read"
    ),
    "record.path_refused": "a record file can't be read or written where it is: it resolves outside the project, it is a link, a folder, a FIFO or another entry that isn't a file, or another file has its name",
    "record.project_id_changed": "an edit of benchhand.toml would change or remove its [project] id, which identifies the project, so nothing was written",
    "record.read_inconsistent": "the record changed while it was read, so the read is not consistent",
    "record.recovery_conflict": "an interrupted update can't be completed, because a file changed since",
    "record.schema": "a record document breaks its contract at the pointer shown",
    "record.service_class_downgrade": "the product's service class is lower than in the frozen version",
    "record.too_large": "a record document or folder is past a size limit",
    "record.transaction_open": "an update of the record is still open in another process",
    "record.transaction_recovered": "an interrupted update of the record was completed on this read",
    "record.transaction_too_large": "an update's journal would pass the record's fixed cap, so nothing was written",
    "record.transaction_unrecoverable": "an interrupted update of the record can't be completed or undone",
    "record.unit_dimension_mismatch": "a quantity's unit has a dimension that its field doesn't take",
    "record.unit_incomparable": "two quantities have units that can't be compared",
    "record.unit_overflow": "a quantity is too large to compare",
    "record.unit_unknown": "a quantity's unit isn't on the unit list",
    "record.unreadable": "a record file can't be read: the system refused the read, or it can't be read as its format",
    "record.unused_part": "a part is in no bill of materials line",
    "record.version_unsupported": "the record's record_version isn't the one this release reads",
    "record.work_limit": "the profile check or the annotation rules stopped at a work bound: the document, or its count of references or part files, is past it, so nothing is judged",
    "record.write_pending": "a named save or a one-path write, such as a record.edit, hasn't finished in this worktree, from a kill or because it still runs, or its record can't be read, so record.list can't say its files are the record's; the next open finishes it",
}
