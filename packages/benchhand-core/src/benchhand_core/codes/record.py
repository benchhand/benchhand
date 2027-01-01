# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of record: reading, validating and writing the record."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "record.check_skipped": "a check didn't run, because a document it needs can't be used",
    "record.edit_unsupported": "record.edit changes only a project file with a contract: a decision goes through record.write_decision, and a file with no contract through the agent's own editor",
    "record.empty": "a project file has no bytes: it was emptied or never written",
    "record.error": "a record document can't be read or written, with no more specific code",
    "record.list_capped": "record.list reached a bound of the call, more files than its payload holds, more folder entries than its walk looks at or more bytes than it reads, so it lists the files it reached and names what it left out",
    "record.list_paged": "record.list returned the first files of its listing, as many as fit the result bound; the next record.list with cursor set to next_cursor reads on",
    "record.list_unfit": "record.list can't fit even one file of the page in the result bound with its warnings and cursor, so it returns an error with no page and no cursor",
    "record.missing": "a required record file is missing",
    "record.over_limit": "a record value is longer or more numerous than a build output holds, such as an id past 64 characters: the record reads it, and the save check and record.edit refuse it, naming the field, the limit and the size; the build stops at it with build.request_invalid, which names the same",
    "record.path_outside": (
        "a record path leads out of the design/ folder through a link, or design/ is itself a link, so it isn't read"
    ),
    "record.path_refused": "a record file can't be read or written where it is: it resolves outside the project, it is a link, a folder, a FIFO or another entry that isn't a file, or another file has its name",
    "record.project_id_changed": "an edit of benchhand.toml would change or remove its [project] id, which identifies the project, so nothing was written",
    "record.read_paged": "record.read returned the first page of a text past the result bound; the next record.read at next_offset reads on",
    "record.read_range": "record.read's offset is past the end of the file or falls inside a character, or its length is under the bytes of the character at offset, so no page of that range exists",
    "record.schema": "a record document breaks its contract at the pointer shown",
    "record.tag_prefix_too_long": "an edit of benchhand.toml would set a new [git] tag_prefix of more than 218 bytes, which leaves a version name no room in a tag of 250 bytes, so nothing was written; a prefix the file holds already is left as it is",
    "record.too_large": "a record document or folder is past a size limit",
    "record.unit_dimension_mismatch": "a quantity's unit has a dimension that its field doesn't take",
    "record.unit_incomparable": "two quantities have units that can't be compared",
    "record.unit_overflow": "a quantity is too large to compare",
    "record.unit_unknown": "a quantity's unit isn't on the unit list",
    "record.unreadable": "a record file can't be read: the system refused the read, or it can't be read as its format",
    "record.work_limit": "the profile check or the annotation rules stopped at a work bound: the document, or its count of references or part files, is past it, so nothing is judged",
    "record.write_pending": "a named save or a one-path write, such as a record.edit, hasn't finished in this worktree, from a kill or because it still runs, or its record can't be read, so record.list can't say its files are the record's; the next open finishes it",
}
