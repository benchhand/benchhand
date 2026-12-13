# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's code digest (spec 010 FR-029, research R14).

The digest is reported provenance, not attestation: the provider says what it is, and nobody checks it
(security review S7, ``docs/contract/provider-protocol.md``).

What is hashed, byte for byte, with one sha256 over the concatenation of:

1. one record per file under the code roots, sorted by the bytes of its path and then by its root's ordinal:
   the root's ordinal (decimal, counting the distinct roots from 0 in the order given), a NUL byte, the file's
   path relative to its root (``/`` as the separator, encoded with the filesystem encoding), a NUL byte, the
   lowercase hex sha256 of the file's bytes, and a line feed;
2. then the trailer: ``env-key``, a NUL byte and the environment key (UTF-8), with no line feed.

The ordinal is in the record because Python imports the first root's file when two roots hold the same name:
moving a file from one root to another changes what runs, so it changes the digest, as does swapping the roots.
A root named twice counts once.

Left out: every ``__pycache__`` folder and the files in it, and files that are neither regular files nor links
(sockets, pipes).

A symbolic link to a regular file inside the same root is listed under the link's own path with the bytes of
its target, so retargeting the link changes the digest.

Fails closed, with ``CodeDigestError`` and no digest, when the digest could not cover what Python may import:
a root that can't be scanned (missing, or a zip archive), a link that dangles or resolves outside its root or
to something that is not a regular file, a link to a folder, a file that can't be read, and a ``*.pyc`` file
outside ``__pycache__`` (a sourceless module). The provider then leaves ``codeDigest`` out of ``initialize``,
and a consumer never treats an absent digest as a match.
"""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Iterable
from pathlib import Path

ENV_KEY_VARIABLE = "BENCHHAND_ENV_KEY"
_CHUNK = 1 << 20


class CodeDigestError(ValueError):
    """The code under the roots can't be covered by a digest: the provider reports none."""


def code_digest(roots: Iterable[Path | str], env_key: str) -> str:
    """The 64-hex digest of the files under ``roots`` and of ``env_key`` (the module doc says how).

    Raises ``CodeDigestError`` when the roots can't be covered, and ``ValueError`` for an env key with NUL."""
    if "\0" in env_key:
        raise ValueError("the environment key can't contain NUL")
    entries: list[tuple[bytes, int, str]] = []
    seen: set[Path] = set()
    for root in roots:
        try:
            resolved = Path(root).resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            entries.extend((path, len(seen) - 1, file_digest) for path, file_digest in _entries(resolved))
        except (OSError, RuntimeError) as error:
            raise CodeDigestError(f"can't scan the code root {root}: {error}") from error
    entries.sort(key=lambda entry: entry[:2])
    outer = hashlib.sha256()
    for path, ordinal, file_digest in entries:
        outer.update(b"%d\0" % ordinal + path + b"\0" + file_digest.encode("ascii") + b"\n")
    outer.update(b"env-key\0" + env_key.encode("utf-8"))
    return outer.hexdigest()


def default_code_roots() -> list[Path]:
    """The folder of the package that holds the entry module: the top-level package of ``python -m pkg.mod``,
    or the folder of a script run by path. Fails when the entry module has no file (an interactive session):
    such a provider names its roots."""
    main = sys.modules.get("__main__")
    spec = getattr(main, "__spec__", None)
    if spec is not None and spec.parent:
        package = sys.modules.get(spec.parent.partition(".")[0])
        paths = getattr(package, "__path__", None)
        if paths:
            return [Path(p) for p in paths]
    file = getattr(main, "__file__", None)
    if not file:
        raise ValueError("the entry module has no file: pass code_roots to Provider")
    return [Path(file).resolve().parent]


def _scan_failed(error: OSError) -> None:
    raise CodeDigestError(f"can't scan the code root: {error}") from error


def _entries(root: Path) -> Iterable[tuple[bytes, str]]:
    for folder, dirs, files in os.walk(root, onerror=_scan_failed):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in dirs:
            if Path(folder, name).is_symlink():
                raise CodeDigestError(f"a link to a folder under the code root: {Path(folder, name)}")
        for name in files:
            path = Path(folder, name)
            if name.endswith(".pyc"):
                raise CodeDigestError(f"a sourceless module under the code root: {path}")
            source = _source(root, path)
            if source is not None:
                yield os.fsencode(path.relative_to(root).as_posix()), _file_digest(source)


def _source(root: Path, path: Path) -> Path | None:
    """The file whose bytes stand for ``path``; ``None`` for a file that isn't regular and isn't a link."""
    if not path.is_symlink():
        return path if path.is_file() else None
    try:
        target = path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise CodeDigestError(f"a link that can't be resolved: {path}") from error
    if not target.is_relative_to(root) or not target.is_file():
        raise CodeDigestError(f"a link that doesn't lead to a regular file inside the code root: {path}")
    return target


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(_CHUNK):
                digest.update(chunk)
    except OSError as error:
        raise CodeDigestError(f"can't read {path}: {error}") from error
    return digest.hexdigest()
