# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Read and write a project's design/ record, validated against the record contracts on every read and write.

`read_record` is lenient: it reads every document it can and keeps each problem as a typed error, so
validation can report them all. `load_record` is strict: it raises the first error. `save_record` and
`save_document` validate every document before any file is touched, then replace each changed file
atomically. A saved file keeps the key order it had, and a file whose content is unchanged is not rewritten.
`save_document_text` writes one document's checked text inside the root (FR-080): its target is resolved under the
project folder by `inside`, and one that resolves outside it, through `..` or a link that leads out, is refused.

Every store write is one `RecordTransaction` (spec 005, FR-006, FR-080, FR-081; data-model.md, Record transaction):
`save_record`, `save_document`, `save_document_text` and `save_decision` each run their checks and write their
files through one. The decisions this module takes where the spec leaves them open:

- **Where it lives.** Here, in the store: the transaction reuses the store's bounded reads and its checks,
  which a second module would have to import back from this one.
- **The lock.** Every transaction runs under the project lock (`storage.lock.ProjectLock`, spec 003 FR-069): it
  waits for it up to the lock's bound, and a wait that runs out is `record.busy`, the store's name for 003's
  `storage.busy`. A caller that already holds the lock, such as spec 001's write boundary, passes it down
  (`lock=`), and the transaction takes none of its own, since `flock` blocks across two handles in one process.
  The boundary settles a journal first (`settle_journal`), under the lock it holds, and refuses its publication
  when the journal can't be restored.
- **The next store open.** The store has no open object, so a write is the open: each transaction, under the
  lock and before its own work, settles what an earlier one left. It restores a journal's earlier bytes and
  reports `record.transaction_recovered` (info) in its `recovered` findings, which every save returns; `recover`
  does only that. A journal that can't be read or parsed, or holds an earlier copy of another length than it
  records, is never treated as absent: it refuses the write, and every later one, with
  `record.transaction_unrecoverable`. A `/2` journal is restored only when every target holds its earlier bytes
  or its after-state; one edited since refuses with `record.recovery_conflict` and is left as it is.
- **Readers.** A reader takes no lock, needs no write access, creates nothing and never restores (FR-081). It
  can't tell a live writer's journal from one a killed writer left, so `read_record`
  reports any journal it finds when it starts as `record.transaction_open`: an open or interrupted transaction,
  either way not a committed state. A read that sees the generation or the journal change from its first file to
  its last reads once more, and on a second change reports `record.read_inconsistent`. Each is a
  `RecordTransactionError` alone in `RecordRead.errors`, with no document: `load_record` raises it, and
  `validate()` reports its findings alone, so the record is never reported valid. Another reader of record files
  makes the same check with `settled_transaction_state` and `transaction_state`.
- **The journal format** is this module's private recovery state, not a wire shape, so it has no contract:
  `.benchhand/record-txn/journal` is one JSON file in format `benchhand.record-txn.journal/2`, written by
  `write_atomic`. Each entry holds a target's resolved destination, its earlier bytes in base64 and their size
  (both null for an absent target), and the sha256 of its after-state. The previous release's `/1` journal, a
  folder of `manifest.json` and one file of earlier bytes per entry, is read for recovery only. A journal is
  retired by a rename to `.discard-*` and a sync of its folder, the commit point; a leftover discard or temporary
  file is cleared by the next writer. `.benchhand/record-txn/` is recovery state, never a cache (plan M17).
- **Targets** are record files under design/, each resolved under the project folder by `inside`, read by
  `read_regular` and replaced whole by `write_atomic`, which syncs the target's folder. A folder a transaction
  created stays when it rolls back; every file it created is removed and its folder synced. Every folder a write
  creates, on the journal's side or a target's, has its parent synced as it is made (`make_dirs`). A crash and a
  power loss together, after a killed writer's mkdir and before its parent's sync, can lose that folder; nothing
  else is deleted then, and it is an accepted gap (ADR-0026).
- **Decision ids.** `next_decision_id` is the project's one allocator, which spec 001's write boundary and
  `allocate_decision_id` both call under the project lock: the next free `DR-###` past every id a decision file
  starts with and every commit of the write boundary, so neither writer reuses an id the other published.
- **Stated limit.** The guarantees above hold between benchhand writers of this release, which take the project
  lock; a process of the previous release doesn't (ADR-0026 decision 5). A direct edit of a record file, or
  another process that moves a folder of a target's or the journal's path while a transaction runs, is outside
  them (ADR-0026).
"""

from __future__ import annotations

import secrets
import sys
from types import ModuleType
from typing import Any

from benchhand_core.record import contracts
from benchhand_core.record.errors import RECORD_VERSION, RecordTransactionError
from benchhand_core.record.formats import parse_csv, parse_yaml
from benchhand_core.record.store.bounds import (
    ANNOTATION_REFERENCES,
    CSV_ROWS,
    MAX_DOCUMENT_BYTES,
    MAX_DOCUMENT_DEPTH,
    PROFILE_PART_FILES,
    YAML_ALIASES,
    YAML_FILE_BYTES,
    _bound_limit,
    byte_limit,
    read_bounded,
)
from benchhand_core.record.store.commit import (
    _apply,
    _bump_generation,
    _changed,
    _checked_entries,
    _clear_leftovers,
    _commit,
    _create_target,
    _current,
    _earlier,
    _earlier_copy,
    _entry_1,
    _entry_2,
    _entry_bytes,
    _holds_a_journalled_state,
    _install,
    _is_journalled_state,
    _is_size,
    _journal_data,
    _journal_entry,
    _journal_listing,
    _read_journal,
    _read_journal_1,
    _recover,
    _recovery_conflict,
    _refuse_conflicts,
    _refuse_duplicates,
    _remove,
    _remove_flat_folder,
    _rename_journal_away,
    _resolved_entries,
    _restore,
    _restore_all,
    _retire,
    _roll_back,
    _unrecoverable,
    _write_journal,
    _write_target,
    settle_journal,
)
from benchhand_core.record.store.containment import (
    _at,
    _contained,
    _destination,
    _is_plain_path,
    _is_record_path,
    _make_folder,
    _make_project_folder,
    _new_destination,
    _target,
)
from benchhand_core.record.store.effects import (
    _LOCK_OUTSIDE,
    _NOT_REGULAR,
    FLOW_EFFECT_DOCUMENTS,
    NEW_DOCUMENT_MODE,
    PATH_REFUSED,
    _path_refused,
    _plain_parts,
    _read_failure,
    _write_failure,
    record_lock,
)
from benchhand_core.record.store.reading import (
    PLAIN_HEADER_NAME,
    VERIFICATION_COLUMNS,
    MatrixRow,
    RecordRead,
    VerificationMatrix,
    _at_row,
    _column,
    _column_errors,
    _decision_match,
    _decoded,
    _header_caused,
    _header_label,
    _matrix_row,
    _matrix_violations,
    _may_hold_part,
    _misnamed_part,
    _named_columns,
    _optional_text,
    _parse,
    _part_files,
    _part_folder,
    _part_folders,
    _read_bytes,
    _Reader,
    _rule,
    _scan,
    decision_from_text,
    decoded_text,
    document_from_text,
    load_record,
    matrix_from_text,
    project_file,
    read_bytes,
    read_consistent,
    read_decision,
    read_decisions,
    read_document,
    read_inconsistent,
    read_pass,
    read_record,
    read_text,
    read_yaml,
    unreadable,
)
from benchhand_core.record.store.transaction import (
    RecordTransaction,
    _listing,
    _taken_decision_ids,
    next_decision_id,
    recover,
)
from benchhand_core.record.store.validation import (
    _check_decision_name,
    _decision_front,
    _model,
    _pointer,
    _row_violations,
    check_document,
    check_version,
)
from benchhand_core.record.store.view import (
    _read_generation,
    _transaction_folder,
    settled_transaction_state,
    transaction_state,
)
from benchhand_core.record.store.vocabulary import (
    _DECISION_ONLY,
    _DISCARD_PREFIX,
    _GENERATION_LIMIT,
    _GENERATION_NAME,
    _GENERATION_TEXT,
    _JOURNAL_FORMAT,
    _JOURNAL_FORMAT_1,
    _JOURNAL_NAME,
    _LAST_DECISION,
    _LENGTH_DIFFERS,
    _MANIFEST_NAME,
    _SHA256_HEX,
    _STAGING_PREFIX,
    _UNMATCHED,
    BUSY,
    COMMIT_UNCONFIRMED,
    DECISION_FILE,
    DECISION_ID,
    MAX_JOURNAL_BYTES,
    READ_INCONSISTENT,
    READ_PASSES,
    RECOVERY_CONFLICT,
    TRANSACTION_OPEN,
    TRANSACTION_RECOVERED,
    TRANSACTION_TOO_LARGE,
    TRANSACTION_UNRECOVERABLE,
    TXN_FOLDER,
    TXN_FOLDER_MODE,
    TXN_GENERATION,
    TXN_JOURNAL,
    Journalled,
    ManifestEntry,
    RecordChangedError,
    RecordTargetExistsError,
)
from benchhand_core.record.store.writing import (
    Document,
    _as_data,
    _check_one_file_per_decision,
    _check_publishable,
    _check_record,
    _checked,
    _checked_decision,
    _csv_text,
    _on_disk,
    _past_row_bounds,
    _record_documents,
    _record_files,
    _refuse_past_bounds,
    _render,
    _render_decision,
    render_new_decision,
    save_decision,
    save_document,
    save_document_text,
    save_record,
)
from benchhand_core.storage.atomic import sync_folder, write_atomic, write_new
from benchhand_core.storage.inside import read_regular

__all__ = [
    "RECORD_VERSION",
    "RecordTransactionError",
    "ANNOTATION_REFERENCES",
    "BUSY",
    "COMMIT_UNCONFIRMED",
    "CSV_ROWS",
    "DECISION_FILE",
    "DECISION_ID",
    "Document",
    "FLOW_EFFECT_DOCUMENTS",
    "Journalled",
    "MAX_DOCUMENT_BYTES",
    "MAX_DOCUMENT_DEPTH",
    "MAX_JOURNAL_BYTES",
    "ManifestEntry",
    "MatrixRow",
    "NEW_DOCUMENT_MODE",
    "PATH_REFUSED",
    "PLAIN_HEADER_NAME",
    "PROFILE_PART_FILES",
    "READ_INCONSISTENT",
    "READ_PASSES",
    "RECOVERY_CONFLICT",
    "RecordChangedError",
    "RecordRead",
    "RecordTargetExistsError",
    "RecordTransaction",
    "TRANSACTION_OPEN",
    "TRANSACTION_RECOVERED",
    "TRANSACTION_TOO_LARGE",
    "TRANSACTION_UNRECOVERABLE",
    "TXN_FOLDER",
    "TXN_FOLDER_MODE",
    "TXN_GENERATION",
    "TXN_JOURNAL",
    "VERIFICATION_COLUMNS",
    "VerificationMatrix",
    "YAML_ALIASES",
    "YAML_FILE_BYTES",
    "_DECISION_ONLY",
    "_DISCARD_PREFIX",
    "_GENERATION_LIMIT",
    "_GENERATION_NAME",
    "_GENERATION_TEXT",
    "_JOURNAL_FORMAT",
    "_JOURNAL_FORMAT_1",
    "_JOURNAL_NAME",
    "_LAST_DECISION",
    "_LENGTH_DIFFERS",
    "_LOCK_OUTSIDE",
    "_MANIFEST_NAME",
    "_NOT_REGULAR",
    "_Reader",
    "_SHA256_HEX",
    "_STAGING_PREFIX",
    "_UNMATCHED",
    "_apply",
    "_as_data",
    "_at",
    "_at_row",
    "_bound_limit",
    "_bump_generation",
    "_changed",
    "_check_decision_name",
    "_check_one_file_per_decision",
    "_check_publishable",
    "_check_record",
    "_checked",
    "_checked_decision",
    "_checked_entries",
    "_clear_leftovers",
    "_column",
    "_column_errors",
    "_commit",
    "_contained",
    "_create_target",
    "_csv_text",
    "_current",
    "_decision_front",
    "_decision_match",
    "_decoded",
    "_destination",
    "_earlier",
    "_earlier_copy",
    "_entry_1",
    "_entry_2",
    "_entry_bytes",
    "_header_caused",
    "_header_label",
    "_holds_a_journalled_state",
    "_install",
    "_is_journalled_state",
    "_is_plain_path",
    "_is_record_path",
    "_is_size",
    "_journal_data",
    "_journal_entry",
    "_journal_listing",
    "_listing",
    "_make_folder",
    "_make_project_folder",
    "_matrix_row",
    "_matrix_violations",
    "_may_hold_part",
    "_misnamed_part",
    "_model",
    "_named_columns",
    "_new_destination",
    "_on_disk",
    "_optional_text",
    "_parse",
    "_part_files",
    "_part_folder",
    "_part_folders",
    "_past_row_bounds",
    "_path_refused",
    "_plain_parts",
    "_pointer",
    "_read_bytes",
    "_read_failure",
    "_read_generation",
    "_read_journal",
    "_read_journal_1",
    "_record_documents",
    "_record_files",
    "_recover",
    "_recovery_conflict",
    "_refuse_conflicts",
    "_refuse_duplicates",
    "_refuse_past_bounds",
    "_remove",
    "_remove_flat_folder",
    "_rename_journal_away",
    "_render",
    "_render_decision",
    "_resolved_entries",
    "_restore",
    "_restore_all",
    "_retire",
    "_roll_back",
    "_row_violations",
    "_rule",
    "_scan",
    "_taken_decision_ids",
    "_target",
    "_transaction_folder",
    "_unrecoverable",
    "_write_failure",
    "_write_journal",
    "_write_target",
    "byte_limit",
    "check_document",
    "check_version",
    "contracts",
    "decision_from_text",
    "decoded_text",
    "document_from_text",
    "load_record",
    "matrix_from_text",
    "next_decision_id",
    "parse_csv",
    "parse_yaml",
    "project_file",
    "read_bounded",
    "read_bytes",
    "read_consistent",
    "read_decision",
    "read_decisions",
    "read_document",
    "read_inconsistent",
    "read_pass",
    "read_record",
    "read_regular",
    "read_text",
    "read_yaml",
    "record_lock",
    "recover",
    "render_new_decision",
    "save_decision",
    "save_document",
    "save_document_text",
    "save_record",
    "secrets",
    "settle_journal",
    "settled_transaction_state",
    "sync_folder",
    "transaction_state",
    "unreadable",
    "write_atomic",
    "write_new",
]

_SUBMODULES = tuple(
    sys.modules[f"{__name__}.{name}"]
    for name in (
        "vocabulary",
        "bounds",
        "validation",
        "effects",
        "containment",
        "view",
        "reading",
        "commit",
        "transaction",
        "writing",
    )
)
_ABSENT = object()


class _StoreModule(ModuleType):
    """The store as it was one module: assigning a name here reaches every module that uses it.

    The code that moved into this package reads each name from its own module's namespace. A test or a caller
    that replaces `store.write_atomic` (or any other name) still means every use of it in the store, so an
    assignment or deletion goes on to each module that holds the name's current value.
    """

    def __setattr__(self, name: str, value: Any) -> None:
        old = self.__dict__.get(name, _ABSENT)
        super().__setattr__(name, value)
        if old is not _ABSENT:
            for module in _SUBMODULES:
                if module.__dict__.get(name, _ABSENT) is old:
                    setattr(module, name, value)


sys.modules[__name__].__class__ = _StoreModule
