# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The reader's view of the transaction state: whether a journal is present and the generation, read without a lock."""

from __future__ import annotations

import os
from pathlib import Path

from benchhand_core.record.errors import RecordError, RecordTooLargeError, RecordTransactionError
from benchhand_core.record.store.containment import _target
from benchhand_core.record.store.effects import _read_failure, _write_failure
from benchhand_core.record.store.vocabulary import (
    _GENERATION_LIMIT,
    _GENERATION_NAME,
    _JOURNAL_NAME,
    TRANSACTION_OPEN,
    TRANSACTION_UNRECOVERABLE,
    TXN_FOLDER,
    TXN_FOLDER_MODE,
    TXN_GENERATION,
    TXN_JOURNAL,
)
from benchhand_core.storage.atomic import make_dirs
from benchhand_core.storage.inside import FileOverCapError, read_regular


def transaction_state(root: Path) -> tuple[bytes | None, bool]:
    """Whether a journal is present and then the generation's bytes (None when absent), in that order (FR-081),
    given as (generation, present). Read without a lock, without write access and without creating anything: a
    reader samples it after its last file, and compares it with `settled_transaction_state` sampled before its
    first. `root` is the project folder. A state folder that resolves outside it, or a state that can't be read,
    gives a RecordTransactionError: a reader never takes an unknown state for a settled one."""
    try:
        folder = _target(root, TXN_FOLDER)
        present = os.path.lexists(folder / _JOURNAL_NAME)
        generation = _read_generation(folder)
    except RecordError as refusal:
        raise RecordTransactionError(refusal.path, refusal.message, code=refusal.code) from None
    except OSError as failure:
        raise RecordTransactionError(
            TXN_FOLDER, _read_failure(failure), code=TRANSACTION_UNRECOVERABLE
        ) from None
    return generation, present


def settled_transaction_state(root: Path) -> tuple[bytes | None, bool]:
    """The transaction state at the start of a read pass, refused with `record.transaction_open` when a journal
    is present: a writer holds it, or one was interrupted and the next write restores it."""
    state = transaction_state(root)
    if state[1]:
        message = (
            "a record transaction is open or was interrupted, so the record is not read until it settles"
        )
        raise RecordTransactionError(TXN_JOURNAL, message, code=TRANSACTION_OPEN)
    return state


def _read_generation(folder: Path) -> bytes | None:
    """The bytes of the generation in `folder`, `.benchhand/record-txn/`; None when it is absent."""
    try:
        return read_regular(folder / _GENERATION_NAME, _GENERATION_LIMIT.value)
    except FileNotFoundError:
        return None
    except FileOverCapError:
        raise RecordTooLargeError(TXN_GENERATION, _GENERATION_LIMIT) from None


def _transaction_folder(root: Path) -> Path:
    """`.benchhand/record-txn/` under `root`, made when missing and kept to this user."""
    folder = _target(root, TXN_FOLDER)
    try:
        make_dirs(folder)
        os.chmod(folder, TXN_FOLDER_MODE)
    except OSError as failure:
        raise RecordError(TXN_FOLDER, _write_failure(failure)) from None
    return folder
