# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's code digest (spec 010 FR-029, research R14).

The digest is reported provenance, not attestation: the provider says what it is, and nobody checks it
(security review S7, ``docs/contract/provider-protocol.md``).

What is hashed, byte for byte, with one sha256 over the concatenation of:

1. one line per regular file under the code roots, sorted by the bytes of its path: the file's path relative
   to its root (``/`` as the separator, encoded with the filesystem encoding), a NUL byte, the lowercase hex
   sha256 of the file's bytes, and a line feed;
2. then the trailer: ``env-key``, a NUL byte and the environment key (UTF-8), with no line feed.

Left out: every ``__pycache__`` folder, every ``*.pyc`` file, and everything that is not a regular file
(symbolic links included).

When two roots hold the same relative path, both files are listed, one line each, in the order the roots were
given. Swapping the two roots, or changing either file, changes the digest: the file that wins may be the
first one or the second one, and a digest that ignored the other would pass a change it can't see.
A root named twice counts once.
"""

from __future__ import annotations

import hashlib
import os
import sys
from collections.abc import Iterable
from pathlib import Path

ENV_KEY_VARIABLE = "BENCHHAND_ENV_KEY"
_CHUNK = 1 << 20


def code_digest(roots: Iterable[Path | str], env_key: str) -> str:
    """The 64-hex digest of the files under ``roots`` and of ``env_key`` (the module doc says how)."""
    entries: list[tuple[bytes, str]] = []
    seen: set[Path] = set()
    for root in roots:
        resolved = Path(root).resolve()
        if resolved not in seen:
            seen.add(resolved)
            entries.extend(_entries(resolved))
    entries.sort(key=lambda entry: entry[0])  # stable: equal paths stay in root order
    outer = hashlib.sha256()
    for path, file_digest in entries:
        outer.update(path + b"\0" + file_digest.encode("ascii") + b"\n")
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


def _entries(root: Path) -> Iterable[tuple[bytes, str]]:
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files:
            path = Path(folder, name)
            if name.endswith(".pyc") or path.is_symlink() or not path.is_file():
                continue
            yield os.fsencode(path.relative_to(root).as_posix()), _file_digest(path)


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()
