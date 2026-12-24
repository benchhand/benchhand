# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The offline viewer of a build (design-v8.7 §10, M4.2).

``write_viewer`` puts ``viewer/product.glb`` and ``viewer/index.html`` into a build tree. The page holds three.js and
the GLB inline, so it opens from a ``file://`` path, whatever the path holds, and makes no request: its content
security policy allows none. The script is ``viewer.js``, bundled from ``ui/viewer`` by ``task viewer``."""

from __future__ import annotations

import base64
import json
from importlib.resources import files
from pathlib import Path

from benchhand_core.storage.atomic import write_atomic

__all__ = ["GLB_PATH", "INDEX_PATH", "ViewerError", "render_viewer", "viewer_size", "write_viewer"]

GLB_PATH = "viewer/product.glb"
INDEX_PATH = "viewer/index.html"
_GLB_MAGIC = b"glTF"
_GLB_VERSION = 2
_GLB_JSON_CHUNK = b"JSON"
_GLB_BIN_CHUNK = b"BIN\0"
_GLB_HEADER, _GLB_CHUNK_HEADER = 12, 8
_GLB_SLOT, _SCRIPT_SLOT = "@@GLB@@", "@@SCRIPT@@"


class ViewerError(ValueError):
    """The bytes given as the product GLB aren't a GLB 2.0 file."""


def _asset(name: str) -> str:
    return files(__name__).joinpath(name).read_text(encoding="utf-8")


def _check_glb(glb: bytes) -> None:
    """``ViewerError`` unless ``glb`` is a whole GLB 2.0 file: the header, a declared length equal to the actual
    length, chunks that each fit in the file and end exactly at its end, a first chunk that is a JSON chunk holding a
    JSON object, and a binary chunk, when the JSON's first buffer is the file's own, that holds every byte that
    buffer declares, so a loader reads every mesh it names."""
    if len(glb) < _GLB_HEADER + _GLB_CHUNK_HEADER or glb[:4] != _GLB_MAGIC:
        raise ViewerError("the product GLB isn't a GLB 2.0 file, so no viewer is written")
    if int.from_bytes(glb[4:8], "little") != _GLB_VERSION:
        raise ViewerError("the product GLB isn't a GLB 2.0 file, so no viewer is written")
    declared = int.from_bytes(glb[8:12], "little")
    if declared != len(glb):
        raise ViewerError(
            f"the product GLB declares {declared} bytes but holds {len(glb)}, so no viewer is written"
        )
    chunks = _chunks(glb)
    if chunks[0][0] != _GLB_JSON_CHUNK:
        raise ViewerError("the product GLB has no whole JSON chunk, so no viewer is written")
    try:
        document = json.loads(bytes(chunks[0][1]))
    except (ValueError, RecursionError) as error:
        raise ViewerError("the product GLB's JSON chunk isn't JSON, so no viewer is written") from error
    if not isinstance(document, dict):
        raise ViewerError("the product GLB's JSON chunk isn't an object, so no viewer is written")
    _check_buffer(document, chunks)


def _chunks(glb: bytes) -> list[tuple[bytes, memoryview]]:
    """Each chunk of ``glb`` as its type and its bytes, in order: ``ViewerError`` when a chunk's header or its bytes
    run past the end of the file."""
    view, at = memoryview(glb), _GLB_HEADER
    found: list[tuple[bytes, memoryview]] = []
    while at < len(glb):
        if at + _GLB_CHUNK_HEADER > len(glb):
            raise ViewerError("the product GLB ends inside a chunk's header, so no viewer is written")
        length = int.from_bytes(glb[at : at + 4], "little")
        kind = glb[at + 4 : at + 8]
        end = at + _GLB_CHUNK_HEADER + length
        if end > len(glb):
            name = "JSON" if not found else kind.decode("latin-1").rstrip("\0")
            raise ViewerError(
                f"the product GLB's {name} chunk declares {length} bytes, past the file's end, so no viewer is "
                "written"
            )
        found.append((kind, view[at + _GLB_CHUNK_HEADER : end]))
        at = end
    return found


def _check_buffer(document: dict[str, object], chunks: list[tuple[bytes, memoryview]]) -> None:
    """``ViewerError`` when the JSON's first buffer has no ``uri``, so it is the file's binary chunk, and the file
    has no binary chunk second or one shorter than the buffer's ``byteLength``."""
    buffers = document.get("buffers")
    first = buffers[0] if isinstance(buffers, list) and buffers else None
    if not isinstance(first, dict) or "uri" in first:
        return
    length = first.get("byteLength")
    if not isinstance(length, int) or isinstance(length, bool) or length < 0:
        raise ViewerError("the product GLB's first buffer declares no byte length, so no viewer is written")
    binary = chunks[1][1] if len(chunks) > 1 and chunks[1][0] == _GLB_BIN_CHUNK else None
    if binary is None or len(binary) < length:
        held = 0 if binary is None else len(binary)
        raise ViewerError(
            f"the product GLB's buffer declares {length} bytes and its binary chunk holds {held}, so no viewer "
            "is written"
        )


def viewer_size(glb: bytes) -> int:
    """The size in bytes of the ``viewer/index.html`` that :func:`render_viewer` gives for ``glb``, worked out
    without rendering it: the page's text, the script, and the GLB in base64."""
    head, _, rest = _asset("page.html").partition(_GLB_SLOT)
    middle, _, tail = rest.partition(_SCRIPT_SLOT)
    text = len((head + middle + _asset("viewer.js") + tail).encode("utf-8"))
    return text + 4 * ((len(glb) + 2) // 3)


def render_viewer(glb: bytes) -> str:
    """The text of ``viewer/index.html`` for the product GLB ``glb``. ``ViewerError`` when it isn't a whole GLB 2.0."""
    _check_glb(glb)
    head, _, rest = _asset("page.html").partition(_GLB_SLOT)
    middle, _, tail = rest.partition(_SCRIPT_SLOT)
    return head + base64.b64encode(glb).decode("ascii") + middle + _asset("viewer.js") + tail


def write_viewer(build_root: Path, glb: bytes) -> None:
    """Write ``viewer/product.glb`` and ``viewer/index.html`` under ``build_root``. The GLB is checked and the page
    rendered before anything is written, so a bad GLB leaves the tree, an earlier viewer included, as it was. Each
    file goes to a temporary name and is renamed over its target; the page's temporary file is complete before the
    GLB is replaced, so a failed write of the page leaves the GLB alone."""
    page = render_viewer(glb).encode("utf-8")
    (build_root / "viewer").mkdir(parents=True, exist_ok=True)
    write_atomic(
        build_root / INDEX_PATH, page, before_replace=lambda: write_atomic(build_root / GLB_PATH, glb)
    )
