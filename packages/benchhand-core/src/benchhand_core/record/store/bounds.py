# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record reads' work bounds and the bounded read of one record file."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordTooLargeError, WorkLimit
from benchhand_core.record.formats import MAX_CSV_ROWS, MAX_TEXT_BYTES, MAX_YAML_ALIASES, MAX_YAML_DEPTH
from benchhand_core.record.limits import ENTRIES
from benchhand_core.record.rules import run_limits
from benchhand_core.storage.inside import FileOverCapError, read_regular

# FR-041's work bounds on the reads below, fixed (ADR-0026): each an estimate well above the lamp-arm record.
MAX_DOCUMENT_BYTES = WorkLimit("record.text_bytes", MAX_TEXT_BYTES, "bytes")
"""For every record file, the matrix and the BOM included."""
MAX_DOCUMENT_DEPTH = WorkLimit("record.yaml_depth", MAX_YAML_DEPTH, "levels of nesting")
YAML_ALIASES = WorkLimit("record.yaml_aliases", MAX_YAML_ALIASES, "aliases")
CSV_ROWS = WorkLimit("record.csv_rows", MAX_CSV_ROWS, "rows")
# Spec 005's bounds (FR-083), fixed (ADR-0026): the bytes, depth and aliases of a file are the ones above; past one
# of them, or past these two counts, the profile check and the annotation rules give one `record.work_limit`.
ANNOTATION_REFERENCES = WorkLimit("record.max_annotation_references", 10_000, "references")
"""The most references (ids an edit names) the annotation rules resolve in one annotations document."""
PROFILE_PART_FILES = WorkLimit("record.max_profile_part_files", 2_000, "part files")
"""The most part files (`parts/<PN>/part.yaml`) `check_profile` reads (`read_pass`, `part_files`)."""
YAML_FILE_BYTES = ENTRIES["record.yaml_max_bytes"]
"""The registry entry of the size bound of one record YAML file: 1 MiB unless the run resolved another value."""


def byte_limit(path: str) -> WorkLimit:
    """The byte bound of the record file `path`, the one every reader of a record file applies: for a YAML file,
    `record.yaml_max_bytes` in force (`run_limits.in_force`, else its default; owner decision 2026-12-14), at
    most the fixed text-read cap, for a YAML file the loader parses (`documents.is_parsed_yaml`); for any other,
    a supporting `.yaml` file included, `MAX_DOCUMENT_BYTES`. A transaction's recovery reads keep the fixed cap,
    so a changed setting never strands a journal."""
    if not documents.is_parsed_yaml(path):
        return MAX_DOCUMENT_BYTES
    value = run_limits.yaml_max_bytes(YAML_FILE_BYTES.default)
    return WorkLimit(YAML_FILE_BYTES.name, min(value, MAX_DOCUMENT_BYTES.value), "bytes")


def read_bounded(file: Path, path: str) -> bytes:
    """The bytes of the regular file `file`, the record file `path`, by `read_regular` up to `byte_limit(path)`:
    past it RecordTooLargeError naming `path`, before the file is read; a file that isn't regular an OSError, and
    an absent one FileNotFoundError."""
    limit = byte_limit(path)
    try:
        return read_regular(file, limit.value)
    except FileOverCapError:
        raise RecordTooLargeError(path, limit) from None


def _bound_limit(bound: str) -> WorkLimit:
    """The limit a `TooLarge` bound `bound` names."""
    return {
        "max_bytes": MAX_DOCUMENT_BYTES,
        "max_depth": MAX_DOCUMENT_DEPTH,
        "max_aliases": YAML_ALIASES,
        "max_rows": CSV_ROWS,
    }[bound]
