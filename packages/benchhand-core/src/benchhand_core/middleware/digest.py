# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The digests of spec 011 (research R5, FR-049): the sha256 of a JSON value in RFC 8785 (JCS) canonical JSON,
the arguments digest, the sha256 of a file read in chunks, and the sorted-key JSON digest of the kernel's reuse keys.
Specs 002, 003 and 004 reuse these.

Every digest is 64 lowercase hex digits. A caller must pass only values inside the I-JSON domain of RFC 8785.
A value outside it (a ``NaN``, an integer beyond ±2^53, a type JSON has no form for) raises
``rfc8785.CanonicalizationError``, a ``ValueError``. This module doesn't check the domain first: the validation
step (bead ``bhn-prte``) refuses such values, and lone surrogates, with the FR-067 finding before it digests."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from io import BufferedIOBase, RawIOBase
from pathlib import Path
from typing import Any

import rfc8785
from pydantic import JsonValue

HANDLE_CHUNK_BYTES = 1 << 20
"""The size of each read from an open handle."""


def canonical_json(value: JsonValue) -> bytes:
    """The RFC 8785 canonical JSON bytes of ``value``."""
    return rfc8785.dumps(value)


def canonical_sha256(value: JsonValue) -> str:
    """The sha256 of the RFC 8785 bytes of ``value``."""
    return hashlib.sha256(canonical_json(value)).hexdigest()


def sorted_json_sha256(value: Any) -> str:
    """The sha256 of ``value`` as ``json.dumps`` writes it with sorted keys, no whitespace and no ASCII escapes, as
    UTF-8; a value JSON has no form for is written as its ``str``, and NaN or Infinity raises ValueError. It isn't
    RFC 8785: the kernel's reuse keys (``kernel.keys``) were formed with it before the record evidence it came from
    was deleted (M5.7 slice (e)), so a stored key still matches."""
    text = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False, default=str
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def arguments_digest(arguments: Mapping[str, JsonValue], idempotency_key_field: str | None) -> str:
    """The sha256 of the validated arguments in RFC 8785 canonical JSON, less the descriptor's idempotency key
    field, so that a retry under another key gives the same digest (FR-049). Only the top-level field is left
    out; a nested field of the same name stays. ``idempotency_key_field`` is None for a descriptor with none."""
    kept = {name: value for name, value in arguments.items() if name != idempotency_key_field}
    return canonical_sha256(kept)


def file_sha256(source: Path | BufferedIOBase | RawIOBase) -> str:
    """The sha256 of a file's bytes, read in chunks so that a large file is never held in memory.

    A ``Path`` is opened and closed here. An open binary file object is hashed from its current position to
    its end, so a caller that opened a file can hash that handle and never reopen the path; it is neither moved
    back nor closed, and its position is left at the end."""
    if isinstance(source, Path):
        with source.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    # Not hashlib.file_digest: for a BytesIO it hashes the whole buffer and ignores the cursor.
    digest = hashlib.sha256()
    while chunk := source.read(HANDLE_CHUNK_BYTES):
        digest.update(chunk)
    return digest.hexdigest()
