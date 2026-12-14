# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The verified copy of a provider's artifacts (FR-014, FR-015; protocol section 6; security review S2).

A result lists its files with an absolute path under the request's `outDir`, a size and a sha256. The host opens
each one beneath `outDir`, one path part at a time, with `O_NOFOLLOW` at every part, so a link anywhere in the path
is refused and a file swapped for a link after the check can't be followed. It requires a regular file on the open
descriptor, so a FIFO never blocks the host, and reads the bytes once: it counts them, hashes them and keeps them
as it goes. What the caller gets is that copy, never the provider's path, so a provider that rewrites a file after
it answered changes nothing that was handed over.

A file under `outDir` that the result doesn't list is refused as well: nothing in the folder reaches the record
unverified (FR-014). Every refusal is `provider-output-invalid`.
"""

from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass
from typing import Any

from benchhand_core.providers import sinks
from benchhand_core.providers.diagnostics import PROVIDER_OUTPUT_INVALID, ProviderFailure, host_failure

CHUNK_BYTES = 1 << 20
ROOT = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
DIRECTORY = ROOT | os.O_NOFOLLOW
REGULAR = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC  # non-blocking: a FIFO opens at once


@dataclass(frozen=True)
class VerifiedArtifact:
    """One artifact as the host copied it. `name` is its path under `outDir`, never the provider's absolute path;
    `data` is the copy, whose size and sha256 are the listed ones."""

    name: str
    media_type: str
    role: str
    size: int
    sha256: str
    data: bytes


def _q(text: object) -> str:
    """Text of the provider's, or an OS error that quotes its path, cut to the excerpt limit for a diagnostic."""
    return sinks.cap(str(text), sinks.EXCERPT_BYTES)


def _invalid(message: str) -> ProviderFailure:
    return host_failure(PROVIDER_OUTPUT_INVALID, message)


def relative_parts(out_dir: str, path: str) -> list[str]:
    """The parts of `path` beneath `out_dir`. Raises when the path is outside it, or holds an empty, `.` or `..`
    part, which no honest provider writes."""
    prefix = out_dir.rstrip("/") + "/"
    if "\0" in path:
        raise _invalid(f"the artifact {_q(path)} is not a plain path beneath the request's outDir")
    if not path.startswith(prefix) or len(path) == len(prefix):
        raise _invalid(f"the artifact {_q(path)} is not beneath the request's outDir")
    parts = path[len(prefix) :].split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise _invalid(f"the artifact {_q(path)} is not a plain path beneath the request's outDir")
    return parts


def _open_beneath(out_dir: str, parts: list[str], path: str) -> int:
    """A descriptor of the regular file at `parts` beneath `out_dir`, opened without following a link at any
    part. `out_dir` is the host's own folder and may itself be reached through a link. The caller closes the
    descriptor."""
    held = os.open(out_dir, ROOT)
    try:
        for part in parts[:-1]:
            held = _step(held, part, DIRECTORY)
        opened = _step(held, parts[-1], REGULAR)
    except BaseException:
        os.close(held)
        raise
    try:
        if not stat.S_ISREG(os.fstat(opened).st_mode):
            raise _invalid(f"the artifact {_q(path)} is not a regular file")
    except BaseException:
        os.close(opened)
        raise
    return opened


def _step(parent: int, name: str, flags: int) -> int:
    """Open `name` in the directory `parent`, and close `parent` once it is open. On a failure `parent` stays
    open, for the caller to close."""
    try:
        opened = os.open(name, flags, dir_fd=parent)
    except OSError as exc:
        raise _invalid(
            f"the artifact path part {_q(repr(name))} is a link, or is missing or unreadable: {_q(exc)}"
        ) from exc
    os.close(parent)
    return opened


def _copy(descriptor: int, entry: dict[str, Any]) -> bytes:
    """Read the file once: count, hash and keep its bytes. A file longer than listed is read one byte past the
    listed size and refused there."""
    listed, path = entry["bytes"], entry["path"]
    digest, chunks, total = hashlib.sha256(), [], 0
    while chunk := os.read(descriptor, min(CHUNK_BYTES, listed + 1 - total)):
        digest.update(chunk)
        chunks.append(chunk)
        total += len(chunk)
        if total > listed:
            raise _invalid(f"the artifact {_q(path)} is longer than the {listed} bytes the result lists")
    if total != listed:
        raise _invalid(f"the artifact {_q(path)} has {total} bytes, the result lists {listed}")
    if digest.hexdigest() != entry["sha256"]:
        raise _invalid(f"the artifact {_q(path)} doesn't have the sha256 the result lists")
    return b"".join(chunks)


def _verify(out_dir: str, entry: dict[str, Any]) -> tuple[list[str], VerifiedArtifact]:
    parts = relative_parts(out_dir, entry["path"])
    try:
        descriptor = _open_beneath(out_dir, parts, entry["path"])
    except OSError as exc:
        raise _invalid(f"the artifact {_q(entry['path'])} can't be opened beneath outDir: {_q(exc)}") from exc
    try:
        data = _copy(descriptor, entry)
    except OSError as exc:
        raise _invalid(f"the artifact {_q(entry['path'])} can't be read: {_q(exc)}") from exc
    finally:
        os.close(descriptor)
    name = "/".join(parts)
    return parts, VerifiedArtifact(
        name, entry["mediaType"], entry["role"], entry["bytes"], entry["sha256"], data
    )


def _unlisted(out_dir: str, listed: set[str]) -> list[str]:
    """The files and links under `out_dir` that no listed artifact names, as paths beneath it. Links to folders
    count and are not followed."""
    found: list[str] = []

    def unreadable(exc: OSError) -> None:
        raise _invalid(
            f"outDir can't be listed completely, so it may hold files the result doesn't list: {_q(exc)}"
        )

    for folder, folders, files in os.walk(out_dir, followlinks=False, onerror=unreadable):
        names = files + [name for name in folders if os.path.islink(os.path.join(folder, name))]
        base = os.path.relpath(folder, out_dir)
        found.extend(name if base == "." else f"{base}/{name}" for name in names)
    return sorted(set(found) - listed)


def verify_artifacts(out_dir: str, entries: list[dict[str, Any]]) -> tuple[VerifiedArtifact, ...]:
    """The verified copy of each listed artifact. Raises `provider-output-invalid` for a link, a file that isn't
    regular, a path outside `out_dir`, a size or digest that differs, or a file under `out_dir` the list leaves
    out."""
    verified = [_verify(out_dir, entry) for entry in entries]
    if os.path.isdir(out_dir):
        extra = _unlisted(out_dir, {"/".join(parts) for parts, _ in verified})
        if extra:
            raise _invalid(f"outDir holds files the result doesn't list: {_q(', '.join(extra[:5]))}")
    return tuple(copy for _, copy in verified)
