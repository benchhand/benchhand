# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The file routes of the read API: the files of a saved version's tree, and the bytes of each (design-v8.8-m6 §M6.1;
bead bhn-bn3w.9.1).

``GET /api/files/<V>`` lists the regular files of the version's project folder as its commit holds them, by path and
size, and ``GET /api/files/<V>/<path>`` is the bounded file route that gives one file's bytes. Both read git, never
the folder on disk, so a link or a file moved there shows nothing. A file is named only by its path in the tree, after
percent-decoding, one segment at a time: a segment that is empty, ``.``, ``..`` or starts with ``.`` (so ``.git``,
``.benchhand`` and every hidden folder are out), holds a slash or a backslash, a NUL or a control character, names nothing; nor
does an absolute path, a top-level name that starts with a drive letter (``C:notes.md``), a link entry or a
submodule, which are neither listed nor served. A file over
:data:`FILE_MAX_BYTES` is listed and isn't served. Nothing is written and no lock is taken."""

from __future__ import annotations

import mimetypes
import re
import subprocess
from collections.abc import Iterator
from http import HTTPStatus
from typing import Final

import pygit2
from benchhand_contracts.models.serve.files_schema import ServeFiles

from benchhand_core.preview.api_reply import NOT_FOUND, READ_FAILED, ApiError, Reply, json_reply
from benchhand_core.preview.api_saved import Saved
from benchhand_core.project.committed import FILE_MODES
from benchhand_core.project.versions import object_header

__all__ = ["FILE_MAX_BYTES", "MOST_FILES", "file_bytes", "listing", "served_file", "served_segment"]

FILE_MAX_BYTES: Final = 64 * 1024 * 1024
"""The most bytes of one file the file route gives."""
MOST_FILES: Final = 100_000
"""The most files ``serve/files`` lists, which its contract holds."""
_MOST_ENTRIES: Final = 1_000_000
"""The most tree entries one listing looks at, so a huge tree is refused and never walked to its end."""
CHUNK_BYTES: Final = 64 * 1024
"""The most bytes of a file held at once while the file route gives it."""
_OCTETS: Final = "application/octet-stream"
_DRIVE: Final = re.compile(r"[A-Za-z]:")


def served_segment(name: str) -> bool:
    """Whether ``name`` can be one segment of a served path (the module's rules)."""
    if not name or name.startswith("."):
        return False
    return not any(char in "/\\" or ord(char) < 0x20 or ord(char) == 0x7F for char in name)


def _served_at(base: str, name: str) -> bool:
    """Whether ``name`` can be served below ``base`` (``""`` at the top): a top-level name can't start with a drive
    letter, such as ``C:notes.md``, which ``common/finding``'s ``ProjectPath`` refuses."""
    return served_segment(name) and not (base == "" and _DRIVE.match(name) is not None)


def listing(saved: Saved) -> Reply:
    """``GET /api/files/<V>``: the regular, visible files of the version's tree, by path."""
    found = sorted(_walk(saved.store.repo, saved.tree, saved.version))
    files = [{"path": path, "size": size} for path, size in found]
    body = {"version": saved.version, "version_commit": str(saved.commit), "files": files}
    return json_reply(ServeFiles.model_validate(body))


def _walk(repo: pygit2.Repository, root: pygit2.Tree, version: str) -> list[tuple[str, int]]:
    """The listed files of ``root``. Each folder's entries count against :data:`_MOST_ENTRIES` before one of them
    is looked at, and the walk stops at the file past :data:`MOST_FILES`, so a huge tree is never walked to its end."""
    found: list[tuple[str, int]] = []
    pending: list[tuple[str, pygit2.Tree]] = [("", root)]
    looked = 0
    while pending:
        base, tree = pending.pop()
        looked += len(tree)
        if looked > _MOST_ENTRIES:
            raise _too_large(
                f"version {version}'s tree holds more than the {_MOST_ENTRIES:,} entries a list reads"
            )
        for entry in tree:
            _visit(repo, base, entry, pending, found)
            if len(found) > MOST_FILES:
                raise _too_large(f"version {version} holds more than the {MOST_FILES:,} files the list takes")
    return found


def _too_large(message: str) -> ApiError:
    return ApiError.api_refusal(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message)


def _visit(
    repo: pygit2.Repository,
    base: str,
    entry: pygit2.Object,
    pending: list[tuple[str, pygit2.Tree]],
    found: list[tuple[str, int]],
) -> None:
    """Queue the folder ``entry`` or list the regular file ``entry``; a hidden name, a link, a submodule and a
    top-level name with a drive letter are neither."""
    if entry.name is None or not _served_at(base, entry.name):
        return
    path = f"{base}{entry.name}"
    if isinstance(entry, pygit2.Tree):
        pending.append((f"{path}/", entry))
    elif isinstance(entry, pygit2.Blob) and entry.filemode in FILE_MODES:
        found.append((path, object_header(repo, entry.id)[1]))


def file_bytes(saved: Saved, segments: tuple[str, ...]) -> Reply:
    """``GET /api/files/<V>/<path>``: the bytes of one regular, visible file of the version's tree."""
    path = "/".join(segments)
    entry = _served_blob(saved, segments)
    if entry is None:
        raise _absent(saved, path)
    size = object_header(saved.store.repo, entry.id)[1]
    if size > FILE_MAX_BYTES:
        message = f"{path} holds {size} bytes, over the {FILE_MAX_BYTES} the file route gives"
        raise ApiError.api_refusal(HTTPStatus.NOT_FOUND, NOT_FOUND, message, path)
    kind = mimetypes.guess_type(path, strict=True)[0] or _OCTETS
    chunks = _blob_chunks(saved.store.repo, entry.id)
    return Reply(HTTPStatus.OK, b"", kind, stream=chunks, length=size)


def _blob_chunks(repo: pygit2.Repository, oid: pygit2.Oid) -> Iterator[bytes]:
    """The bytes of blob ``oid`` in reads of at most :data:`CHUNK_BYTES`, from ``git cat-file``, so the file is never
    held whole. Nothing starts until the first chunk is asked for, and the child is ended when the reader is closed,
    however far it got. A child that fails or ends short raises, so the connection breaks and a truncated file is
    never taken for a whole one."""
    command = ["git", "--git-dir", repo.path, "cat-file", "blob", str(oid)]
    with subprocess.Popen(  # noqa: S603 - a fixed program and argument list, never a shell
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0
    ) as child:
        try:
            stdout = child.stdout
            if stdout is None:  # pragma: no cover - PIPE always gives one
                raise OSError("git cat-file gave no output pipe")
            while chunk := stdout.read(CHUNK_BYTES):
                yield chunk
            if child.wait() != 0:
                raise OSError(f"git cat-file of {oid} failed")
        finally:
            child.kill()


def served_file(saved: Saved, path: str) -> bool:
    """Whether ``GET /api/files/<V>/<path>`` gives the bytes of ``path``: a regular, visible file of the version's
    tree within the route's cap, what a link to it may promise."""
    entry = _served_blob(saved, tuple(path.split("/")))
    return entry is not None and object_header(saved.store.repo, entry.id)[1] <= FILE_MAX_BYTES


def _served_blob(saved: Saved, segments: tuple[str, ...]) -> pygit2.Blob | None:
    """The regular file of the version's tree at ``segments`` when each of them can be served, else None."""
    if not segments or not all(_served_at("" if at == 0 else "/", each) for at, each in enumerate(segments)):
        return None
    try:
        entry = saved.tree["/".join(segments)]
    except (KeyError, ValueError):
        return None
    if not isinstance(entry, pygit2.Blob) or entry.filemode not in FILE_MODES:
        return None
    return entry


def _absent(saved: Saved, path: str) -> ApiError:
    message = f"version {saved.version} holds no served file {path!r}"
    return ApiError.api_refusal(HTTPStatus.NOT_FOUND, NOT_FOUND, message, path[:200] or None)
