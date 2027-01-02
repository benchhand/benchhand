# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The record of each provider's last environment (bead bhn-kv5q6; bhn-90mcr; spec 010, FR-036, FR-045; spec 009,
FR-024; ADR-0034).

A build or reuse of a ``uv`` provider's environment resolves its key, which takes the interpreter's exact version and
the resolved set, so only a run of Python and uv can say which folder of the cache is the provider's. Each time the
builder hands out a finished environment for a provider it writes ``<cache>/env-records/<name>.json``: the key,
the digest of the manifest inputs the key was resolved from (``declared_inputs``) and when. A plain doctor, in
another process, reads it back without resolving, building or touching the network (``recorded_environment``):

- ``built``: the record's key names a finished folder of the cache, and the manifest's environment inputs are the
  ones it was resolved from. For a locked provider that is the key a build would resolve now, unless the interpreter
  changed; an unlocked one may resolve a newer wheel, which only ``benchhand doctor --warm`` asks uv about.
- ``changed``: the folder is there, but the manifest's environment inputs differ from the record's.
- ``absent``: no record, or its key names no finished folder.
- ``unreadable``: the record or its folder can't be read, or isn't a record; its reason is fixed text.

The record is derivable: losing it only makes a plain doctor read ``absent`` until the next warm-up or launch. It is
written whole or not at all, with a unique temporary name, so two processes that write it at once leave one of
theirs. It is read as a regular file of at most ``MAX_RECORD_BYTES``, never through a link."""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from benchhand_contracts import ProviderManifest

from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.providers.environments.key import EnvironmentKey, pinned_files
from benchhand_core.providers.environments.store import locate_environment, read_root_file
from benchhand_core.storage.inside import FileOverCapError, NotRegularFileError

__all__ = [
    "MAX_RECORD_BYTES",
    "RECORDS_FOLDER",
    "EnvironmentRecord",
    "RecordUnreadable",
    "RecordedEnvironment",
    "declared_inputs",
    "read_record",
    "record_path",
    "recorded_environment",
    "write_record",
]

RECORDS_FOLDER = "env-records"
"""The folder under the cache root, beside ``envs``, that holds one record for each provider."""
MAX_RECORD_BYTES = 4096
"""A record holds two digests, a name and a time; a larger file isn't one."""
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_STAMP = "%Y-%m-%dT%H:%M:%SZ"
_STAMP_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_FIELDS = frozenset({"provider", "key", "inputs", "at"})

RecordState = Literal["built", "changed", "absent", "unreadable"]


class RecordUnreadable(Exception):
    """The record is there but can't be read or isn't a record; the message is fixed text, never a path."""


@dataclass(frozen=True)
class EnvironmentRecord:
    """One provider's last environment: its key, the digest of the inputs it was resolved from, and when, as
    ``YYYY-MM-DDTHH:MM:SSZ``."""

    key: str
    inputs: str
    at: str


@dataclass(frozen=True)
class RecordedEnvironment:
    """What the record says of one provider's environment now (the module's list). ``at`` is when the record was
    written, ``locked`` whether the manifest names a lock, and ``reason`` why an ``unreadable`` one can't be read."""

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
    """Where the record of ``provider``, a manifest name (``^[a-z][a-z0-9-]{1,63}$``), lives."""
    return cache / RECORDS_FOLDER / f"{provider}.json"


def write_record(cache: Path, provider: str, key: EnvironmentKey, inputs: str) -> None:
    """Record that ``provider``'s environment is the finished folder of ``key``, resolved from ``inputs``, now. The
    file appears whole or not at all. Raises ``OSError``."""
    path = record_path(cache, provider)
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "provider": provider,
        "key": key.digest,
        "inputs": inputs,
        "at": datetime.now(UTC).strftime(_STAMP),
    }
    temporary = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        temporary.write_text(json.dumps(document, sort_keys=True), encoding="utf-8")
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def read_record(cache: Path, provider: str) -> EnvironmentRecord | None:
    """The record of ``provider``, or None when there is none. Raises ``RecordUnreadable`` for one that can't be
    read or isn't a record of ``provider``."""
    path = record_path(cache, provider)
    try:
        raw = read_root_file(path.parent, path.name, MAX_RECORD_BYTES)
    except FileNotFoundError:
        return None
    except NotRegularFileError:
        raise RecordUnreadable("the provider's record isn't a regular file") from None
    except FileOverCapError:
        raise RecordUnreadable(f"the provider's record is larger than {MAX_RECORD_BYTES} bytes") from None
    except OSError as error:
        raise RecordUnreadable(
            f"the provider's record can't be read: {error.strerror or 'an OS error'}"
        ) from None
    try:
        document = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise RecordUnreadable("the provider's record isn't JSON") from None
    if not _valid(document, provider):
        raise RecordUnreadable("the provider's record isn't one this benchhand writes")
    return EnvironmentRecord(document["key"], document["inputs"], document["at"])


def _valid(document: object, provider: str) -> bool:
    if not isinstance(document, dict) or set(document) != _FIELDS:
        return False
    if not all(isinstance(document[name], str) for name in _FIELDS):
        return False
    return (
        document["provider"] == provider
        and bool(_DIGEST.match(document["key"]))
        and bool(_DIGEST.match(document["inputs"]))
        and bool(_STAMP_PATTERN.match(document["at"]))
    )


def recorded_environment(cache: Path, manifest: ProviderManifest) -> RecordedEnvironment:
    """What the record of ``manifest``'s provider says now (the module's list): read only, resolving, building and
    downloading nothing. The folder the record names counts only as ``locate_environment`` would reuse it: its
    marker records the key and each pinned file still hashes to its sha256."""
    locked = getattr(manifest.environment, "lock", None) is not None
    try:
        record = read_record(cache, manifest.name)
    except RecordUnreadable as unreadable:
        return RecordedEnvironment("unreadable", locked=locked, reason=str(unreadable))
    if record is None:
        return RecordedEnvironment("absent", locked=locked)
    found = locate_environment(EnvironmentKey(record.key), pinned_files(manifest), cache=cache).found
    if found is None:
        return RecordedEnvironment("absent", locked=locked)
    state: RecordState = "built" if record.inputs == declared_inputs(manifest) else "changed"
    return RecordedEnvironment(state, at=record.at, locked=locked)
