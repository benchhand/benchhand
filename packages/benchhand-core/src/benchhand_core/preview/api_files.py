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
does an absolute path, a link entry or a submodule, which are neither listed nor served. A file over
:data:`FILE_MAX_BYTES` is listed and isn't served. Nothing is written and no lock is taken."""

from __future__ import annotations

import mimetypes
from http import HTTPStatus
from typing import Final

import pygit2
from benchhand_contracts.models.serve.files_schema import ServeFiles

from benchhand_core.preview.api_reply import NOT_FOUND, READ_FAILED, ApiError, Reply, json_reply
from benchhand_core.preview.api_saved import Saved
from benchhand_core.project.committed import FILE_MODES
from benchhand_core.project.versions import object_header

__all__ = ["FILE_MAX_BYTES", "MOST_FILES", "file_bytes", "listing", "served_segment"]

FILE_MAX_BYTES: Final = 64 * 1024 * 1024
"""The most bytes of one file the file route gives."""
MOST_FILES: Final = 100_000
"""The most files ``serve/files`` lists, which its contract holds."""
_MOST_ENTRIES: Final = 1_000_000
"""The most tree entries one listing looks at, so a huge tree is refused and never walked to its end."""
_OCTETS: Final = "application/octet-stream"


def served_segment(name: str) -> bool:
    """Whether ``name`` can be one segment of a served path (the module's rules)."""
    if not name or name.startswith("."):
        return False
    return not any(char in "/\\" or ord(char) < 0x20 or ord(char) == 0x7F for char in name)


def listing(saved: Saved) -> Reply:
    """``GET /api/files/<V>``: the regular, visible files of the version's tree, by path."""
    found = sorted(_walk(saved.store.repo, saved.tree))
    if len(found) > MOST_FILES:
        message = f"version {saved.version} holds more than the {MOST_FILES:,} files the list takes"
        raise ApiError.of(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message, saved.version)
    files = [{"path": path, "size": size} for path, size in found]
    body = {"version": saved.version, "version_commit": str(saved.commit), "files": files}
    return json_reply(ServeFiles.model_validate(body))


def _walk(repo: pygit2.Repository, root: pygit2.Tree) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    pending: list[tuple[str, pygit2.Tree]] = [("", root)]
    looked = 0
    while pending:
        base, tree = pending.pop()
        looked += len(tree)
        for entry in tree:
            _visit(repo, base, entry, pending, found)
        if looked > _MOST_ENTRIES or len(found) > MOST_FILES:
            message = "the version's tree is too large to list"
            raise ApiError.of(HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message)
    return found


def _visit(
    repo: pygit2.Repository,
    base: str,
    entry: pygit2.Object,
    pending: list[tuple[str, pygit2.Tree]],
    found: list[tuple[str, int]],
) -> None:
    """Queue the folder ``entry`` or list the regular file ``entry``; a hidden name, a link and a submodule are
    neither."""
    if entry.name is None or not served_segment(entry.name):
        return
    path = f"{base}{entry.name}"
    if isinstance(entry, pygit2.Tree):
        pending.append((f"{path}/", entry))
    elif isinstance(entry, pygit2.Blob) and entry.filemode in FILE_MODES:
        found.append((path, object_header(repo, entry.id)[1]))


def file_bytes(saved: Saved, segments: tuple[str, ...]) -> Reply:
    """``GET /api/files/<V>/<path>``: the bytes of one regular, visible file of the version's tree."""
    path = "/".join(segments)
    if not segments or not all(served_segment(each) for each in segments):
        raise _absent(saved, path)
    try:
        entry = saved.tree[path]
    except (KeyError, ValueError):
        raise _absent(saved, path) from None
    if not isinstance(entry, pygit2.Blob) or entry.filemode not in FILE_MODES:
        raise _absent(saved, path)
    size = object_header(saved.store.repo, entry.id)[1]
    if size > FILE_MAX_BYTES:
        message = f"{path} holds {size} bytes, over the {FILE_MAX_BYTES} the file route gives"
        raise ApiError.of(HTTPStatus.NOT_FOUND, NOT_FOUND, message, path)
    kind = mimetypes.guess_type(path, strict=True)[0] or _OCTETS
    return Reply(HTTPStatus.OK, entry.data, kind)


def _absent(saved: Saved, path: str) -> ApiError:
    message = f"version {saved.version} holds no served file {path!r}"
    return ApiError.of(HTTPStatus.NOT_FOUND, NOT_FOUND, message, path[:200] or None)
