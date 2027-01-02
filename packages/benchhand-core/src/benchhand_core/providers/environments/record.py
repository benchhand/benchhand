# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The receipt of each provider's last environment (bead bhn-kv5q6; bhn-90mcr; spec 010, FR-036, FR-045; spec 009,
FR-024; ADR-0034).

A build or reuse of a ``uv`` provider's environment resolves its key, which takes the interpreter's exact version and
the resolved set, so only a run of Python and uv can say which folder of the cache is the provider's. Each time the
builder hands out a finished environment for a provider it writes ``<cache>/env-records/<name>.json``, a
``provider/environment-receipt`` ``EnvironmentReceipt``: the key, the digest of the manifest inputs the key was
resolved from (``declared_inputs``), the pinned files it was built with, and when. A plain doctor, in another process,
reads it back without resolving, building or touching the network (``recorded_environment``):

- ``built``: the receipt's key names a folder of the cache that a launch would use: ``locate_environment`` reuses it
  with the receipt's pinned files, and it holds ``bin/python`` and the manifest's program (``uv_layout_problem``).
  The manifest's environment inputs are the ones it was resolved from. For a locked provider that is the key a build
  would resolve now, unless the interpreter changed; an unlocked one may resolve a newer wheel, which only
  ``benchhand doctor --warm`` asks uv about. The packages installed in it aren't checked.
- ``changed``: the same, but the manifest's environment inputs differ from the receipt's.
- ``absent``: no receipt, or its key names no folder.
- ``broken``: the receipt isn't one, or the folder it names is there but a launch wouldn't use it; ``reason`` says
  why, as fixed text.
- ``unreadable``: the receipt or the folder can't be read (an OS error, not a missing file), so the evidence is
  unavailable; ``reason`` says why.

The receipt is derivable: losing it only makes a plain doctor read ``absent`` until the next warm-up or launch. It is
written whole or not at all, synced, through the ``env-records`` folder opened with no link followed
(``storage.atomic.write_atomic_at``), so two processes that write it at once leave one of theirs and a reader sees a
whole old or new one. It is read the same way, as a regular file of at most ``MAX_RECORD_BYTES``, and a receipt
that names a member twice is refused."""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from benchhand_contracts import ProviderManifest
from benchhand_contracts.models.provider.environment_receipt_schema import EnvironmentReceipt, PinnedFileRef
from pydantic import ValidationError

from benchhand_core.config.provider_limits import ENTRIES
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.providers.environments.key import EnvironmentKey
from benchhand_core.providers.environments.key import PinnedFileRef as KeyFileRef
from benchhand_core.providers.environments.store import (
    Unreadable,
    environments_folder,
    locate_environment,
    read_file_at,
    unique_members,
    uv_layout_problem,
)
from benchhand_core.storage.atomic import write_atomic_at
from benchhand_core.storage.inside import (
    FileOverCapError,
    LinkedFolderError,
    NotRegularFileError,
    open_folder_below,
)

__all__ = [
    "MAX_RECORD_BYTES",
    "RECORDS_FOLDER",
    "EnvironmentRecord",
    "RecordInvalid",
    "RecordUnreadable",
    "RecordedEnvironment",
    "declared_inputs",
    "read_record",
    "record_path",
    "recorded_environment",
    "write_record",
]

RECORDS_FOLDER = "env-records"
"""The folder under the cache root, beside ``envs``, that holds one receipt for each provider."""
MAX_RECORD_BYTES = 16 * 1024
"""A receipt holds two digests, a name, a time and at most 64 pinned files; a larger file isn't one."""
DOWNLOAD_MAX_BYTES = int(ENTRIES["providers.download_max_bytes"].default)
"""The most a pinned file's download keeps by default: a larger file in its place is refused unread."""
_STAMP = "%Y-%m-%dT%H:%M:%SZ"

RecordState = Literal["built", "changed", "absent", "broken", "unreadable"]


class RecordUnreadable(Exception):
    """The receipt is there but can't be read (an OS error); the message is fixed text, never a path."""


class RecordInvalid(Exception):
    """The receipt's place holds something that isn't a receipt of the provider; the message is fixed text."""


@dataclass(frozen=True)
class EnvironmentRecord:
    """One provider's last environment: its key, the digest of the inputs it was resolved from, the pinned files it
    was built with, and when, as ``YYYY-MM-DDTHH:MM:SSZ``."""

    key: str
    inputs: str
    files: tuple[KeyFileRef, ...]
    at: str


@dataclass(frozen=True)
class RecordedEnvironment:
    """What the receipt says of one provider's environment now (the module's list). ``at`` is when the receipt was
    written, ``locked`` whether the manifest names a lock, and ``reason`` why a ``broken`` or ``unreadable`` one
    can't be credited."""

    state: RecordState
    at: str | None = None
    locked: bool = False
    reason: str | None = None


def declared_inputs(manifest: ProviderManifest) -> str:
    """The digest of what a manifest gives its environment's key: its name and its ``environment`` table, which
    holds ``requires-python``, the dependencies, the lock's path and sha256 and the pinned files."""
    environment = manifest.environment.model_dump(mode="json", by_alias=True, exclude_none=True)
    return canonical_sha256({"provider": manifest.name, "environment": environment})


def record_path(cache: Path, provider: str) -> Path:
    """Where the receipt of ``provider``, a manifest name (``^[a-z][a-z0-9-]{1,63}$``), lives."""
    return cache / RECORDS_FOLDER / f"{provider}.json"


def write_record(
    cache: Path, provider: str, key: EnvironmentKey, inputs: str, files: Sequence[KeyFileRef] = ()
) -> None:
    """Record that ``provider``'s environment is the finished folder of ``key``, resolved from ``inputs`` and built
    with the pinned ``files``, now. The file appears whole or not at all, and never through a link at
    ``env-records``. Raises ``OSError``, and ``ValueError`` for a receipt the contract refuses."""
    receipt = EnvironmentReceipt(
        provider=provider,
        key=key.digest,
        inputs=inputs,
        files=[PinnedFileRef(name=each.name, sha256=each.sha256) for each in files],
        at=datetime.now(UTC).strftime(_STAMP),
    )
    data = receipt.model_dump_json(by_alias=True).encode("utf-8")
    folder = open_folder_below(cache, [RECORDS_FOLDER], create=True)
    if folder is None:  # open_folder_below makes what is missing, so only a race removed it
        raise FileNotFoundError(f"{RECORDS_FOLDER}: missing")
    try:
        write_atomic_at(folder, record_path(cache, provider).name, data)
    finally:
        os.close(folder)


def read_record(cache: Path, provider: str) -> EnvironmentRecord | None:
    """The receipt of ``provider``, or None when there is none. Raises ``RecordUnreadable`` for one that can't be
    read, and ``RecordInvalid`` for one that isn't a receipt of ``provider``."""
    raw = _read_bytes(cache, provider)
    if raw is None:
        return None
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_members)
    except (ValueError, RecursionError):
        raise RecordInvalid("the provider's record isn't JSON with each member once") from None
    try:
        receipt = EnvironmentReceipt.model_validate(document)
    except ValidationError:
        raise RecordInvalid("the provider's record isn't one this benchhand writes") from None
    if receipt.provider != provider:
        raise RecordInvalid("the provider's record isn't one this benchhand writes")
    files = tuple(KeyFileRef(each.name, each.sha256) for each in receipt.files)
    return EnvironmentRecord(receipt.key, receipt.inputs, files, receipt.at)


def _read_bytes(cache: Path, provider: str) -> bytes | None:
    """The receipt's bytes, read through ``env-records`` opened with no link followed, or None when either is
    missing."""
    try:
        folder = open_folder_below(cache, [RECORDS_FOLDER])
    except LinkedFolderError:
        raise RecordInvalid(f"the environment store's {RECORDS_FOLDER} isn't a folder") from None
    except FileNotFoundError:
        return None
    except OSError as error:
        raise RecordUnreadable(_os_reason("the environment store", error)) from None
    if folder is None:
        return None
    try:
        return read_file_at(folder, record_path(cache, provider).name, MAX_RECORD_BYTES)
    except FileNotFoundError:
        return None
    except NotRegularFileError:
        raise RecordInvalid("the provider's record isn't a regular file") from None
    except FileOverCapError:
        raise RecordInvalid(f"the provider's record is larger than {MAX_RECORD_BYTES} bytes") from None
    except OSError as error:
        raise RecordUnreadable(_os_reason("the provider's record", error)) from None
    finally:
        os.close(folder)


def _os_reason(what: str, error: OSError) -> str:
    return f"{what} can't be read: {error.strerror or 'an OS error'}"


def recorded_environment(
    cache: Path, manifest: ProviderManifest, *, max_file_bytes: int = DOWNLOAD_MAX_BYTES
) -> RecordedEnvironment:
    """What the receipt of ``manifest``'s provider says now (the module's list): read only, resolving, building,
    downloading and repairing nothing. The folder it names counts only as a launch would use it: ``locate_environment``
    reuses it with the receipt's own pinned files, each of at most ``max_file_bytes``, and it holds ``bin/python``
    and the manifest's program. So a manifest that adds or changes a pin reads ``changed``, not ``absent``."""
    locked = getattr(manifest.environment, "lock", None) is not None
    try:
        record = read_record(cache, manifest.name)
    except RecordUnreadable as unreadable:
        return RecordedEnvironment("unreadable", locked=locked, reason=str(unreadable))
    except RecordInvalid as invalid:
        return RecordedEnvironment("broken", locked=locked, reason=str(invalid))
    if record is None:
        return RecordedEnvironment("absent", locked=locked)
    problem = _folder_problem(cache, record, manifest.command[0], max_file_bytes)
    if problem is not None:
        if problem == _ABSENT:
            return RecordedEnvironment("absent", locked=locked)
        state: RecordState = "unreadable" if isinstance(problem, Unreadable) else "broken"
        return RecordedEnvironment(state, at=record.at, locked=locked, reason=str(problem))
    state = "built" if record.inputs == declared_inputs(manifest) else "changed"
    return RecordedEnvironment(state, at=record.at, locked=locked)


_ABSENT = "absent"


def _folder_problem(cache: Path, record: EnvironmentRecord, program: str, cap: int) -> str | None:
    """Why the folder of ``record`` isn't one a launch of ``program`` would use, ``_ABSENT`` when it isn't there,
    or None. An ``Unreadable`` problem says the folder couldn't be read."""
    folder = environments_folder(cache) / record.key
    try:
        folder.stat()
    except FileNotFoundError:
        return _ABSENT
    except OSError as error:
        return Unreadable(_os_reason("the environment's folder", error))
    lookup = locate_environment(EnvironmentKey(record.key), record.files, cache=cache, max_file_bytes=cap)
    if lookup.found is None:
        return lookup.refused[0].reason if lookup.refused else "the environment's folder isn't a folder"
    return uv_layout_problem(lookup.found.path, program)
