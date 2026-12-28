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
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.provider.protocol_schema import ExportTreeLeaf, ExportTreeNode
from benchhand_contracts.models.report.report_schema import ReportAnalysisCase, ReportStep
from benchhand_contracts.models.viewer.glb_extras_schema import GlbOccurrenceMark
from benchhand_core.kernel.scene import Built, load_scene
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.checks.instances import Tree
from benchhand_core.report.steps import report_steps
from benchhand_core.viewer import INDEX_PATH, ViewerError, render_viewer, viewer_size, write_viewer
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


class Leaf(NamedTuple):
    """One occurrence of a GLB: its part number, instance path and role, and whether its mark starts it hidden."""

    pn: str
    path: str
    role: str = "make"
    hidden: bool = False


def product_glb(leaves: Sequence[Leaf] | None = None) -> bytes:
    """A GLB as the kernel writes one: a group over occurrences of a unit cube, no material, one ``POSITION``
    attribute, each cube moved 2 m along x from the one before. No normals, as in the kernel's own GLB. By default
    two make occurrences, of LMP-0001 and LMP-0004; else one per leaf of ``leaves``, each marked as the kernel marks
    it, with the generated model of ``viewer/glb-extras``."""
    positions = b"".join(struct.pack("<3f", *corner) for corner in CUBE_CORNERS)
    indices = b"".join(struct.pack("<H", index) for triangle in CUBE_TRIANGLES for index in triangle)
    blob = positions + indices
    named = [Leaf(pn, pn.lower()) for pn in ("LMP-0001", "LMP-0004")] if leaves is None else list(leaves)
    nodes: list[dict[str, Any]] = [
        {
            "name": "product",
            "children": list(range(1, len(named) + 1)),
            "extras": {"benchhand": {"kind": "group", "key": "p"}},
        }
    ]
    for index, (pn, path, role, hidden) in enumerate(named):
        mark = GlbOccurrenceMark.model_validate(
            {"kind": "occurrence", "pn": pn, "occurrence": path, "role": role, "hidden": hidden}
        )
        node: dict[str, Any] = {
            "name": pn if path == pn.lower() else f"{pn}@{path}",
            "mesh": 0,
            "extras": {"benchhand": mark.model_dump(mode="json")},
        }
        if index:
            node["translation"] = [2 * index, 0, 0]
        nodes.append(node)
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": nodes,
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


def probe(page: Path, *options: str, fragment: str = "") -> dict[str, Any]:
    result = subprocess.run(
        ["node", str(PROBE), page.as_uri() + fragment, *options],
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
    assert (
        page.count("<script") == 4
    )  # the GLB, the steps and the check rows (none here) and the page's script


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


STEPS_FIXTURE = REPO / "tests" / "fixtures" / "lamp-fdm-steps"


def _lamp_scene(*, existing_hidden: bool = False) -> list[Leaf]:
    """Each occurrence of the scene of lamp-fdm-steps, as ``load_scene`` gives it, with the role the scene tree
    gives its leaf, and the existing part starting hidden when ``existing_hidden``."""
    built = load_scene(STEPS_FIXTURE, "assembly")
    assert isinstance(built, Built), built
    found = []
    for leaf in _scene_leaves(built.tree.scene):
        assert leaf.role is not None
        found.append(
            Leaf(leaf.pn, leaf.occurrence, leaf.role.value, existing_hidden and leaf.role.value == "existing")
        )
    return found


def _scene_leaves(node: ExportTreeNode) -> list[ExportTreeLeaf]:
    found: list[ExportTreeLeaf] = []
    for child in node.children:
        found.extend([child] if isinstance(child, ExportTreeLeaf) else _scene_leaves(child))
    return found


def _lamp_steps() -> tuple[list[Leaf], list[ReportStep]]:
    """Each part instance of lamp-fdm-steps, as ``_lamp_scene`` gives it, and its report's steps."""
    assembly = load_assembly(STEPS_FIXTURE).model
    assert assembly is not None
    assert sorted((leaf.pn, leaf.path) for leaf in Tree.expand(assembly).leaves) == sorted(
        (each.pn, each.path) for each in _lamp_scene()
    )
    return _lamp_scene(), report_steps(assembly)


@pytest.fixture(scope="module")
def stepped(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], list[Leaf]]:
    """The viewer of a lamp-fdm-steps scene under a path with spaces, stepped from 0 to its last step through its
    slider.

    PR-justified: it starts Chrome (about 2 s) because M4.10's acceptance, that the viewer at step n shows exactly
    the parts steps 1 to n installed on top of those with no step, is the page script's behaviour, which only a
    browser runs."""
    leaves, steps = _lamp_steps()
    root = tmp_path_factory.mktemp("a stepped build") / "lamp with steps v1"
    write_viewer(root, product_glb(leaves), steps)
    return probe(root / INDEX_PATH), leaves


@needs_browser
def test_the_viewer_at_step_n_shows_the_parts_steps_1_to_n_installed_on_top_of_those_with_no_step(
    stepped: tuple[dict[str, Any], list[Leaf]],
) -> None:
    opened, leaves = stepped
    every = [leaf.path for leaf in leaves]
    _, steps = _lamp_steps()
    stepless = [path for path in every if not any(path in each.installs for each in steps)]
    assert sorted(stepless) == ["base", "upper-link"]

    assert opened["errors"] == []
    assert set(opened["requests"]) == {"file"}
    assert [each["label"] for each in opened["steps"]] == [
        "Before the first of 4 steps.",
        "Step 1 of 4: heat_set_base_bushing (heat_set).",
        "Step 2 of 4: place_head (place).",
        "Step 3 of 4: heat_set_head_bushing (heat_set).",
        "Step 4 of 4: heat_set_socket_insert (heat_set).",
    ]
    installed = ["base-bushing", "head", "head-bushing", "head-insert"]
    for count, each in enumerate(opened["steps"]):
        assert sorted(each["visible"]) == sorted([*stepless, *installed[:count]]), count
        assert each["boxes"] == [path in each["visible"] for path in every]
    assert sorted(opened["first"]["parts"][i]["occurrence"] for i in range(len(every))) == sorted(every)
    assert all(part["visible"] for part in opened["first"]["parts"])


@needs_browser
def test_a_viewer_with_no_steps_shows_no_step_control(opened: dict[str, Any]) -> None:
    assert opened["steps"] == []


def test_the_page_holds_the_steps_whole_even_when_an_instruction_closes_a_script(tmp_path: Path) -> None:
    leaves, steps = _lamp_steps()
    told = steps[0].model_copy(update={"instructions": ["</script><b>press</b>"]})
    page = render_viewer(product_glb(leaves), [told, *steps[1:]])

    data = page.partition('<script id="product-steps" type="application/json">')[2].partition("</script>")[0]
    assert [each["id"] for each in json.loads(data)] == [each.id for each in steps]
    assert json.loads(data)[0]["instructions"] == ["</script><b>press</b>"]
    assert len(page.encode("utf-8")) == viewer_size(product_glb(leaves), [told, *steps[1:]])


def _check(check: str, status: str, message: str) -> CheckResult:
    return CheckResult.model_validate(
        {
            "milestone": "build",
            "check": check,
            "subject": "LMP-0004/tip",
            "status": status,
            "reason": None if status == "pass" else "check.not_built",
            "message": message,
        }
    )


HEAD_ROWS = [
    ReportAnalysisCase(
        part="LMP-0004",
        load_case="tip",
        strength=_check("fea.strength", "pass", "safety factor 3.2 over the limit of 2"),
        stiffness=_check("fea.stiffness", "unknown", "not built"),
    )
]


def _opened_scene(root: Path, leaves: list[Leaf], fragment: str = "") -> dict[str, Any]:
    write_viewer(root, product_glb(leaves), _lamp_steps()[1], HEAD_ROWS)
    return probe(root / INDEX_PATH, fragment=fragment)


@pytest.fixture(scope="module")
def roled(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The scene of lamp-fdm-steps, its roles as ``load_scene`` gives them, with each role isolated in turn.

    PR-justified: it starts Chrome (about 2 s) because M6.3a's acceptance, what a role's "Only" button shows, is the
    page script's behaviour, which only a browser runs."""
    return _opened_scene(tmp_path_factory.mktemp("a roled build") / "lamp", _lamp_scene())


@needs_browser
def test_isolating_buy_shows_the_three_bought_parts_only(roled: dict[str, Any]) -> None:
    assert roled["errors"] == []
    assert roled["roles"]["roles"] == ["make", "buy", "existing"]
    assert roled["roles"]["isolated"]["buy"]["shown"] == ["LMP-0008", "LMP-0009", "LMP-0010"]
    assert roled["roles"]["isolated"]["buy"]["switches"] == [
        ["make", False],
        ["buy", True],
        ["existing", False],
    ]
    assert roled["roles"]["isolated"]["make"]["shown"] == ["LMP-0001", "LMP-0004"]
    assert roled["roles"]["isolated"]["existing"]["shown"] == ["LMP-0003"]


@needs_browser
def test_show_all_puts_every_role_back(roled: dict[str, Any]) -> None:
    assert [part["visible"] for part in roled["first"]["parts"]] == [True] * 6
    assert roled["first"]["boxes"] == [True] * 6


@needs_browser
def test_an_existing_part_starts_hidden_when_its_mark_says_hidden(tmp_path: Path) -> None:
    opened = _opened_scene(tmp_path / "lamp", _lamp_scene(existing_hidden=True))
    shown = {part["pn"]: part["visible"] for part in opened["first"]["parts"]}
    assert shown == {
        "LMP-0001": True,
        "LMP-0003": False,
        "LMP-0004": True,
        "LMP-0008": True,
        "LMP-0009": True,
        "LMP-0010": True,
    }
    assert opened["roles"]["isolated"]["existing"]["shown"] == ["LMP-0003"]


@needs_browser
def test_an_existing_part_starts_shown_when_its_mark_says_it_isnt_hidden(roled: dict[str, Any]) -> None:
    assert {part["pn"]: part["visible"] for part in roled["first"]["parts"]}["LMP-0003"] is True


@needs_browser
def test_the_part_in_the_url_is_shown_alone_with_its_check_rows(tmp_path: Path) -> None:
    opened = _opened_scene(tmp_path / "lamp", _lamp_scene(), "#part=LMP-0004")
    assert [part["pn"] for part in opened["first"]["parts"] if part["visible"]] == ["LMP-0004"]
    assert opened["partView"] == {
        "selected": "LMP-0004",
        "options": ["", "LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"],
        "panelHidden": False,
        "status": "Check rows of LMP-0004.",
        "rows": [
            ["tip", "fea.strength", "pass", "safety factor 3.2 over the limit of 2"],
            ["tip", "fea.stiffness", "unknown", "not built"],
        ],
    }


@needs_browser
def test_a_part_the_model_doesnt_hold_shows_nothing(tmp_path: Path) -> None:
    opened = _opened_scene(tmp_path / "lamp", _lamp_scene(), "#part=LMP-9999")
    assert [part["pn"] for part in opened["first"]["parts"] if part["visible"]] == []
    assert opened["partView"]["selected"] == "LMP-9999"
    assert opened["partView"]["status"] == "The report holds no check rows for LMP-9999."


@needs_browser
def test_no_part_open_shows_no_check_panel(roled: dict[str, Any]) -> None:
    assert roled["partView"]["selected"] == ""
    assert roled["partView"]["panelHidden"] is True


def test_the_page_holds_the_check_rows_of_the_report_and_sizes_itself_with_them() -> None:
    glb = product_glb(_lamp_scene())
    page = render_viewer(glb, (), HEAD_ROWS)
    data = page.partition('<script id="product-checks" type="application/json">')[2].partition("</script>")[0]
    assert [
        (row["part"], row["strength"]["status"], row["stiffness"]["message"]) for row in json.loads(data)
    ] == [("LMP-0004", "pass", "not built")]
    assert "solve" not in json.loads(data)[0]
    assert len(page.encode("utf-8")) == viewer_size(glb, (), HEAD_ROWS)
