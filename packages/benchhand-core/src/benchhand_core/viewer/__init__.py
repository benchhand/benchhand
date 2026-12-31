# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The offline viewer of a build (design-v8.7 §10, M4.2).

``write_viewer`` puts ``viewer/product.glb`` and ``viewer/index.html`` into a build tree. The page holds three.js and
the GLB inline, so it opens from a ``file://`` path, whatever the path holds, and makes no request: its content
security policy allows none. The script is ``viewer.js``, bundled from ``ui/viewer`` by ``task viewer``.

A build with assembly steps passes them, as its report holds them (M4.10). The page holds them as JSON, ``<``
escaped so no step can end its script, and its step control shows the scene at each step: the occurrences the
steps up to it put in place, on top of those no step moves.

The page is rendered only for the scene its GLB depicts (:mod:`~benchhand_core.viewer.marks`): the caller names the
scene's occurrences, each as its instance path, part number, role, ``hidden`` and placement, and a GLB whose marks
aren't exactly those, that holds geometry no occurrence owns, or that places an occurrence elsewhere than its placement
does, is a :class:`ViewerError` (PR #1443 review r1, PR #1464 review r1).

The page also holds the check rows of each part, as the report's ``analyses`` hold them (M6.3a): one row for each
load case, as its ``strength`` and ``stiffness`` results. Its part selector opens one part number in the scene,
also through ``#part=<PN>``: every occurrence of it, where the scene places it, the rest hidden, with the part's
rows beside it. It shows the scene's own geometry of the part, not the part's standalone built files.

The scene the caller names holds its joints too (M6.3b), as :func:`scene_joints` gives them, and the GLB must hold
exactly their frames. The page gives each revolute or prismatic joint a slider over its ``range``, which turns or slides the
child's occurrences, and those that ride on them, about the joint's axis: kinematics only, which no check reads."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Sequence
from importlib.resources import files
from pathlib import Path

from benchhand_contracts.models.report.report_schema import ReportAnalysisCase, ReportStep
from benchhand_contracts.models.viewer.glb_extras_schema import GlbJointMark

from benchhand_core.storage.atomic import write_atomic
from benchhand_core.viewer.marks import SceneMark, mark_problem, scene_joints, scene_marks

__all__ = [
    "GLB_PATH",
    "INDEX_PATH",
    "SceneMark",
    "ViewerError",
    "render_viewer",
    "scene_joints",
    "scene_marks",
    "viewer_size",
    "write_viewer",
]

GLB_PATH = "viewer/product.glb"
INDEX_PATH = "viewer/index.html"
_GLB_MAGIC = b"glTF"
_GLB_VERSION = 2
_GLB_JSON_CHUNK = b"JSON"
_GLB_BIN_CHUNK = b"BIN\0"
_GLB_HEADER, _GLB_CHUNK_HEADER = 12, 8
_GLTF_VERSION = re.compile(r"2\.[0-9]+")
"""The glTF asset versions the page's loader reads: 2.0 and any later minor version of 2."""
_GLB_SLOT, _STEPS_SLOT, _CHECKS_SLOT, _SCRIPT_SLOT = "@@GLB@@", "@@STEPS@@", "@@CHECKS@@", "@@SCRIPT@@"


class ViewerError(ValueError):
    """The bytes given as the product GLB aren't a GLB 2.0 file."""


def _asset(name: str) -> str:
    return files(__name__).joinpath(name).read_text(encoding="utf-8")


def _check_glb(glb: bytes) -> dict[str, object]:
    """``ViewerError`` unless ``glb`` is a whole GLB 2.0 file: the header, a declared length equal to the actual
    length, chunks that each fit in the file and end exactly at its end, a first chunk that is a JSON chunk holding a
    JSON object whose asset is glTF 2.x, every buffer in the file, none named by a ``uri``, and a binary chunk that
    holds every byte the first buffer declares, so the page's loader reads every mesh it names. Gives the JSON."""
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
    _check_asset(document)
    _check_buffer(document, chunks)
    return document


def _check_scene(document: dict[str, object], scene: Sequence[SceneMark | GlbJointMark]) -> None:
    """``ViewerError`` unless the GLB's marks show the occurrences and the joints ``scene`` names, and only those."""
    problem = mark_problem(
        document,
        [each for each in scene if isinstance(each, SceneMark)],
        [each for each in scene if isinstance(each, GlbJointMark)],
    )
    if problem is not None:
        raise ViewerError(f"the scene GLB {problem}, so no viewer is written")


def _check_asset(document: dict[str, object]) -> None:
    """``ViewerError`` unless the JSON's ``asset.version`` is a glTF 2.x version, ``2.<minor>``: the page's loader
    reads no other, so a GLB 2.0 container that holds a glTF 1.0 asset would give a page that can't show it."""
    asset = document.get("asset")
    version = asset.get("version") if isinstance(asset, dict) else None
    if not isinstance(version, str) or _GLTF_VERSION.fullmatch(version) is None:
        shown = "none" if version is None else repr(version)[:40]
        raise ViewerError(
            f"the product GLB's asset version is {shown}, not a glTF 2.x version the viewer reads, so no viewer "
            "is written"
        )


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
    """``ViewerError`` when a buffer of the JSON names a ``uri``, a file or a data URI the offline page never loads,
    or when the first buffer, the file's binary chunk, is past what the file's binary chunk holds: no binary chunk
    second, or one shorter than the buffer's ``byteLength``."""
    buffers = document.get("buffers", [])
    if not isinstance(buffers, list):
        raise ViewerError("the product GLB's buffers aren't a list, so no viewer is written")
    listed: list[object] = buffers
    if any(not isinstance(each, dict) or "uri" in each for each in listed):
        raise ViewerError(
            "the product GLB names a buffer outside the file, which the offline viewer can't load, so no viewer "
            "is written"
        )
    first = listed[0] if listed else None
    if not isinstance(first, dict):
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


def _parts() -> tuple[str, str, str, str, str]:
    """The page's text around its four slots: before the GLB, between it and the steps, between them and the check
    rows, between them and the script, and after the script."""
    head, _, rest = _asset("page.html").partition(_GLB_SLOT)
    middle, _, rest = rest.partition(_STEPS_SLOT)
    between, _, rest = rest.partition(_CHECKS_SLOT)
    after, _, tail = rest.partition(_SCRIPT_SLOT)
    return head, middle, between, after, tail


def _json(found: Sequence[object]) -> str:
    """``found`` as the page's JSON, with ``<`` escaped, which JSON reads back as the same character; empty for none."""
    if not found:
        return ""
    return json.dumps(found, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def _steps(steps: Sequence[ReportStep]) -> str:
    return _json([each.model_dump(mode="json", by_alias=True, exclude_none=True) for each in steps])


def _checks(analyses: Sequence[ReportAnalysisCase]) -> str:
    """The check rows of each part as the report holds them: each load case's part, id, and the matched result of its
    strength and stiffness checks, in the report's order. Its solve and its picture stay in the report."""
    keep = {"part", "load_case", "strength", "stiffness"}
    return _json(
        [each.model_dump(mode="json", by_alias=True, exclude_none=True, include=keep) for each in analyses]
    )


def _page(glb: str, steps: str, checks: str) -> str:
    head, middle, between, after, tail = _parts()
    return head + glb + middle + steps + between + checks + after + _asset("viewer.js") + tail


def viewer_size(
    glb: bytes, steps: Sequence[ReportStep] = (), analyses: Sequence[ReportAnalysisCase] = ()
) -> int:
    """The size in bytes of the ``viewer/index.html`` that :func:`render_viewer` gives for ``glb``, ``steps`` and
    ``analyses``, worked out without rendering it: the page's text, the steps, the check rows, the script, and the
    GLB in base64."""
    text = _page("", _steps(steps), _checks(analyses))
    return len(text.encode("utf-8")) + 4 * ((len(glb) + 2) // 3)


def render_viewer(
    glb: bytes,
    scene: Sequence[SceneMark | GlbJointMark],
    steps: Sequence[ReportStep] = (),
    analyses: Sequence[ReportAnalysisCase] = (),
) -> str:
    """The text of ``viewer/index.html`` for the GLB ``glb`` of the scene whose occurrences and joints are ``scene``,
    the build's assembly ``steps`` and the ``analyses`` whose check rows it lists beside each part. ``ViewerError``
    when ``glb`` isn't a whole GLB 2.0 or doesn't depict ``scene``."""
    _check_scene(_check_glb(glb), scene)
    return _page(base64.b64encode(glb).decode("ascii"), _steps(steps), _checks(analyses))


def write_viewer(
    build_root: Path,
    glb: bytes,
    scene: Sequence[SceneMark | GlbJointMark],
    steps: Sequence[ReportStep] = (),
    analyses: Sequence[ReportAnalysisCase] = (),
) -> None:
    """Write ``viewer/product.glb`` and ``viewer/index.html`` of the scene whose occurrences and joints are
    ``scene``, with the build's assembly ``steps`` and ``analyses``, under ``build_root``. The GLB is checked and the page
    rendered before anything is written, so a bad GLB leaves the tree, an earlier viewer included, as it was. Each
    file goes to a temporary name and is renamed over its target; the page's temporary file is complete before the
    GLB is replaced, so a failed write of the page leaves the GLB alone."""
    page = render_viewer(glb, scene, steps, analyses).encode("utf-8")
    (build_root / "viewer").mkdir(parents=True, exist_ok=True)
    write_atomic(
        build_root / INDEX_PATH, page, before_replace=lambda: write_atomic(build_root / GLB_PATH, glb)
    )
