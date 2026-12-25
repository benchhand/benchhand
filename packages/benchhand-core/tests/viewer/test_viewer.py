# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The offline viewer of a build (design-v8.7 §14, M4.2). The page is opened in a real Chrome by
ui/viewer/scripts/probe.mjs, from a ``file://`` path with spaces and with every host name refused.

Locally the browser tests skip when no Chrome or no ``pnpm install`` in ui/ is there; with ``CI=true`` they fail
instead."""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.viewer import INDEX_PATH, ViewerError, render_viewer, write_viewer
from repo_support import CHECKOUT

REPO = CHECKOUT
PROBE = REPO / "ui" / "viewer" / "scripts" / "probe.mjs"
CHROME_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
IN_CI = os.environ.get("CI") == "true"


def _chrome() -> str | None:
    configured = os.environ.get("PUPPETEER_EXECUTABLE_PATH")
    if configured:
        return configured if Path(configured).is_file() else None
    return next((found for name in CHROME_NAMES if (found := shutil.which(name))), None)


def _ready() -> bool:
    return _chrome() is not None and (REPO / "ui" / "viewer" / "node_modules" / "puppeteer-core").is_dir()


needs_browser = pytest.mark.skipif(
    not _ready() and not IN_CI, reason="needs a Chrome (PUPPETEER_EXECUTABLE_PATH) and `pnpm install` in ui/"
)

CUBE_CORNERS = [(x, y, z) for x in (0, 1) for y in (0, 1) for z in (0, 1)]
CUBE_TRIANGLES = [
    (0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
    (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3),
]  # fmt: skip


def product_glb() -> bytes:
    """A product GLB as the kernel writes one: a group over two occurrences of a unit cube, no material, one
    ``POSITION`` attribute, the second cube moved 2 m along x. No normals, as in the kernel's own GLB."""
    positions = b"".join(struct.pack("<3f", *corner) for corner in CUBE_CORNERS)
    indices = b"".join(struct.pack("<H", index) for triangle in CUBE_TRIANGLES for index in triangle)
    blob = positions + indices
    mark = {"kind": "occurrence", "hidden": False}
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [
            {"name": "product", "children": [1, 2], "extras": {"benchhand": {"kind": "group", "key": "p"}}},
            {"name": "LMP-0001", "mesh": 0, "extras": {"benchhand": {**mark, "pn": "LMP-0001"}}},
            {
                "name": "LMP-0004",
                "mesh": 0,
                "translation": [2, 0, 0],
                "extras": {"benchhand": {**mark, "pn": "LMP-0004"}},
            },
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 8,
                "type": "VEC3",
                "min": [0, 0, 0],
                "max": [1, 1, 1],
            },
            {"bufferView": 1, "componentType": 5123, "count": 36, "type": "SCALAR"},
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(positions)},
            {"buffer": 0, "byteOffset": len(positions), "byteLength": len(indices)},
        ],
        "buffers": [{"byteLength": len(blob)}],
    }
    text = json.dumps(document).encode()
    text += b" " * (-len(text) % 4)
    blob += b"\0" * (-len(blob) % 4)
    body = struct.pack("<II", len(text), 0x4E4F534A) + text + struct.pack("<II", len(blob), 0x004E4942) + blob
    return struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body


def probe(page: Path) -> dict[str, Any]:
    result = subprocess.run(
        ["node", str(PROBE), page.as_uri()],
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
        env={**os.environ, "PUPPETEER_EXECUTABLE_PATH": _chrome() or ""},
    )
    assert result.returncode == 0, result.stderr[-3000:]
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def opened(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """One build tree under a path with spaces, opened once; the tests read the probe's report.

    PR-justified: it starts Chrome (about 2 s) because M4.2's acceptance, that the page opens from a path with spaces
    offline and a part toggles, only a browser can show, and every build ships this page, so a break must stop the merge.
    """
    root = tmp_path_factory.mktemp("a build tree") / "my project v1 (draft)"
    write_viewer(root, product_glb())
    return probe(root / INDEX_PATH)


@needs_browser
def test_page_opens_from_a_file_path_with_spaces_and_lists_its_parts(opened: dict[str, Any]) -> None:
    assert opened["errors"] == []
    assert opened["status"] == "2 parts."
    assert [part["label"] for part in opened["first"]["parts"]] == ["LMP-0001", "LMP-0004"]
    assert opened["first"]["boxes"] == [True, True]


@needs_browser
def test_page_makes_no_request_beyond_the_file_itself(opened: dict[str, Any]) -> None:
    """The host names are refused in the probe, and the page's policy allows none, so a request would be an error
    too; the list of requests is what names the scheme."""
    assert set(opened["requests"]) == {"file"}


@needs_browser
def test_a_part_can_be_toggled(opened: dict[str, Any]) -> None:
    assert [part["visible"] for part in opened["hidden"]["parts"]] == [False, True]
    assert opened["hidden"]["boxes"] == [False, True]
    assert opened["hidden"]["drawing"] != opened["first"]["drawing"]
    assert [part["visible"] for part in opened["shown"]["parts"]] == [True, True]
    assert opened["shown"]["drawing"] == opened["first"]["drawing"]


def test_write_viewer_puts_the_page_and_the_glb_in_the_build_tree(tmp_path: Path) -> None:
    glb = product_glb()
    write_viewer(tmp_path, glb)
    assert (tmp_path / "viewer" / "product.glb").read_bytes() == glb
    page = (tmp_path / INDEX_PATH).read_text(encoding="utf-8")
    assert page == render_viewer(glb)
    assert page.count("<script") == 2


def test_the_written_page_carries_the_full_three_js_licence(tmp_path: Path) -> None:
    """three.js's MIT licence asks for its full text in every copy, and the page is copied away from the repo."""
    write_viewer(tmp_path, product_glb())
    page = (tmp_path / INDEX_PATH).read_text(encoding="utf-8")
    for notice in (
        "The MIT License",
        "three.js authors",
        "Permission is hereby granted, free of charge",
        "The above copyright notice and this permission notice shall be included in",
        'THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND',
    ):
        assert notice in page


def test_a_file_that_is_not_a_glb_writes_nothing(tmp_path: Path) -> None:
    with pytest.raises(ViewerError):
        write_viewer(tmp_path, b"not a glb at all")
    assert list(tmp_path.iterdir()) == []


def _cut_glbs() -> dict[str, bytes]:
    glb = product_glb()
    json_length = int.from_bytes(glb[12:16], "little")
    return {
        "after the header": glb[:12],
        "after the first chunk header": glb[:20],
        "in the JSON chunk": glb[: 20 + json_length // 2],
        "after the JSON chunk": glb[: 20 + json_length],
        "in the binary chunk": glb[:-4],
        "with trailing bytes": glb + b"\0\0\0\0",
        "with a JSON chunk past the end": glb[:12] + struct.pack("<II", len(glb), 0x4E4F534A) + glb[20:],
        "with a first chunk that isn't JSON": glb[:16] + struct.pack("<I", 0x004E4942) + glb[20:],
        "with a JSON chunk that isn't JSON": glb[:20] + b"x" * json_length + glb[20 + json_length :],
        # PR #1199 review r1 (P1): the outer length is the file's own, and the binary chunk declares more than it holds
        "with a binary chunk past the end": _with_bin_length(glb, json_length, 8),
        "with a buffer past its binary chunk": _with_bin_length(glb, json_length, -8, outer=-8),
    }


def _with_bin_length(glb: bytes, json_length: int, more: int, *, outer: int = 0) -> bytes:
    """``glb`` with its binary chunk's declared length ``more`` bytes over its own, and ``outer`` bytes cut from its
    end with the outer length declared to match, so only the chunk is wrong."""
    at = 20 + json_length
    length = int.from_bytes(glb[at : at + 4], "little")
    body = glb[12:at] + struct.pack("<I", length + more) + glb[at + 4 : len(glb) + outer]
    return glb[:8] + struct.pack("<I", 12 + len(body)) + body


@pytest.mark.parametrize("glb", _cut_glbs().values(), ids=_cut_glbs().keys())
def test_a_damaged_glb_leaves_an_existing_viewer_as_it_was(tmp_path: Path, glb: bytes) -> None:
    write_viewer(tmp_path, product_glb())
    before = {path: path.read_bytes() for path in sorted((tmp_path / "viewer").iterdir())}
    with pytest.raises(ViewerError):
        write_viewer(tmp_path, glb)
    assert {path: path.read_bytes() for path in sorted((tmp_path / "viewer").iterdir())} == before
    assert len(before) == 2
