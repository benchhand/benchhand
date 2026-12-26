# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record documents a flow write may change as its effect, the project lock a record writer holds, and how a failed read or write is reported."""

from __future__ import annotations

import contextlib
import errno
from collections.abc import Iterator
from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.store.vocabulary import BUSY
from benchhand_core.storage.inside import NotRegularFileError, PathOutsideRootError
from benchhand_core.storage.lock import LOCK_PATH, ProjectLock, StorageBusyError


def _read_failure(failure: OSError) -> str:
    """A fixed message with the errno's symbolic name: the system's own text can name a host path."""
    if isinstance(failure, NotRegularFileError):
        return "cannot be read: it is not a regular file"
    name = errno.errorcode.get(failure.errno) if failure.errno is not None else None
    return f"cannot be read: the system refused it ({name})" if name else "cannot be read"


# the record documents a flow write may change as its effect, besides its decision file (spec 001, FR-061)
FLOW_EFFECT_DOCUMENTS = frozenset(
    {
        documents.PRODUCT.path,
        documents.POLICY.path,
        documents.TRIALS.path,
        documents.manufacturing("selection").path,
    }
)


PATH_REFUSED = "storage.path_refused"  # spec 003, FR-063
_LOCK_OUTSIDE = (
    "the project lock's folder or file resolves outside the project folder, so nothing was created"
)


@contextlib.contextmanager
def record_lock(root: Path, *, code: str | None = None) -> Iterator[ProjectLock]:
    """Hold the project lock of `root` (spec 003, FR-069) for a record writer. A wait that runs out gives
    `record.busy` (FR-081), or `code` when the caller passes one, as a flow write passes `storage.busy`. A lock
    path that resolves outside the project gives `storage.path_refused` (FR-063), and any other failure to take it
    a fixed message with its errno's name."""
    with contextlib.ExitStack() as stack:
        try:
            held = stack.enter_context(ProjectLock.hold(root))
        except StorageBusyError as busy:
            raise RecordError(
                LOCK_PATH, busy.finding().message, code=BUSY if code is None else code
            ) from None
        except PathOutsideRootError:
            raise RecordError(LOCK_PATH, _LOCK_OUTSIDE, code=PATH_REFUSED) from None
        except OSError as failure:
            raise RecordError(LOCK_PATH, _write_failure(failure)) from None
        yield held


NEW_DOCUMENT_MODE = 0o644  # a record file is text the project shares, like a file git checks out
_NOT_REGULAR = "is not a regular file"


def _write_failure(failure: OSError) -> str:
    """A fixed message with the errno's symbolic name: the system's own text can name a host path."""
    name = errno.errorcode.get(failure.errno) if failure.errno is not None else None
    return f"cannot be written: the system refused it ({name})" if name else "cannot be written"


def _path_refused(path: str, message: str) -> RecordError:
    return RecordError(path, message, code="record.path_refused")


def _plain_parts(path: str) -> list[str]:
    """The parts of a document path. A DocumentSpec path is built by code, and a finding can't locate one with
    an empty, . or .. part, so such a path is a programming error, not a finding."""
    parts = path.split("/")
    if any(part in ("", ".", "..") or "\0" in part for part in parts):
        raise ValueError("a document path is relative, with no empty, . or .. part")
    return parts
