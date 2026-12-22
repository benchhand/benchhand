# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The offline viewer of a build (design-v8.7 §10, M4.2).

``write_viewer`` puts ``viewer/product.glb`` and ``viewer/index.html`` into a build tree. The page holds three.js and
the GLB inline, so it opens from a ``file://`` path, whatever the path holds, and makes no request: its content
security policy allows none. The script is ``viewer.js``, bundled from ``ui/viewer`` by ``task viewer``."""

from __future__ import annotations

import base64
from importlib.resources import files
from pathlib import Path

from benchhand_core.storage.atomic import write_atomic

__all__ = ["GLB_PATH", "INDEX_PATH", "ViewerError", "render_viewer", "write_viewer"]

GLB_PATH = "viewer/product.glb"
INDEX_PATH = "viewer/index.html"
_GLB_MAGIC = b"glTF"
_GLB_VERSION = 2
_GLB_SLOT, _SCRIPT_SLOT = "@@GLB@@", "@@SCRIPT@@"


class ViewerError(ValueError):
    """The bytes given as the product GLB aren't a GLB 2.0 file."""


def _asset(name: str) -> str:
    return files(__name__).joinpath(name).read_text(encoding="utf-8")


def render_viewer(glb: bytes) -> str:
    """The text of ``viewer/index.html`` for the product GLB ``glb``. ``ViewerError`` when it isn't a GLB 2.0."""
    if glb[:4] != _GLB_MAGIC or int.from_bytes(glb[4:8], "little") != _GLB_VERSION:
        raise ViewerError("the product GLB isn't a GLB 2.0 file, so no viewer is written")
    head, _, rest = _asset("page.html").partition(_GLB_SLOT)
    middle, _, tail = rest.partition(_SCRIPT_SLOT)
    return head + base64.b64encode(glb).decode("ascii") + middle + _asset("viewer.js") + tail


def write_viewer(build_root: Path, glb: bytes) -> None:
    """Write ``viewer/product.glb`` and ``viewer/index.html`` under ``build_root``. The page is rendered before any
    file is written, so a bad GLB leaves nothing."""
    page = render_viewer(glb)
    (build_root / "viewer").mkdir(parents=True, exist_ok=True)
    write_atomic(build_root / GLB_PATH, glb)
    write_atomic(build_root / INDEX_PATH, page.encode("utf-8"))
