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

__all__ = ["GLB_PATH", "INDEX_PATH", "ViewerError", "render_viewer", "write_viewer"]

GLB_PATH = "viewer/product.glb"
INDEX_PATH = "viewer/index.html"
_GLB_MAGIC = b"glTF"
_GLB_VERSION = 2
_GLB_JSON_CHUNK = b"JSON"
_GLB_HEADER, _GLB_CHUNK_HEADER = 12, 8
_GLB_SLOT, _SCRIPT_SLOT = "@@GLB@@", "@@SCRIPT@@"


class ViewerError(ValueError):
    """The bytes given as the product GLB aren't a GLB 2.0 file."""


def _asset(name: str) -> str:
    return files(__name__).joinpath(name).read_text(encoding="utf-8")


def _check_glb(glb: bytes) -> None:
    """``ViewerError`` unless ``glb`` is a whole GLB 2.0 file: the header, a declared length equal to the actual
    length, and a first chunk that is a JSON chunk inside the file holding a JSON object."""
    if len(glb) < _GLB_HEADER + _GLB_CHUNK_HEADER or glb[:4] != _GLB_MAGIC:
        raise ViewerError("the product GLB isn't a GLB 2.0 file, so no viewer is written")
    if int.from_bytes(glb[4:8], "little") != _GLB_VERSION:
        raise ViewerError("the product GLB isn't a GLB 2.0 file, so no viewer is written")
    declared = int.from_bytes(glb[8:12], "little")
    if declared != len(glb):
        raise ViewerError(
            f"the product GLB declares {declared} bytes but holds {len(glb)}, so no viewer is written"
        )
    json_length = int.from_bytes(glb[12:16], "little")
    json_end = _GLB_HEADER + _GLB_CHUNK_HEADER + json_length
    if glb[16:20] != _GLB_JSON_CHUNK or json_end > len(glb):
        raise ViewerError("the product GLB has no whole JSON chunk, so no viewer is written")
    try:
        document = json.loads(glb[_GLB_HEADER + _GLB_CHUNK_HEADER : json_end])
    except ValueError as error:
        raise ViewerError("the product GLB's JSON chunk isn't JSON, so no viewer is written") from error
    if not isinstance(document, dict):
        raise ViewerError("the product GLB's JSON chunk isn't an object, so no viewer is written")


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
