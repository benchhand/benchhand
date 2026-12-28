# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The offline viewer of a build (design-v8.7 §14, M4.2). The page is opened in a real Chrome by
ui/viewer/scripts/probe.mjs, from a ``file://`` path with spaces and with every host name refused.

Locally the browser tests skip when no Chrome or no ``pnpm install`` in ui/ is there; with ``CI=true`` they fail
instead."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import struct
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.provider.protocol_schema import ExportTree, ExportTreeLeaf, ExportTreeNode
from benchhand_contracts.models.report.report_schema import ReportAnalysisCase, ReportStep
from benchhand_contracts.models.viewer.glb_extras_schema import GlbJointMark
from benchhand_core.kernel.scene import Built, load_scene
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.checks.instances import Tree
from benchhand_core.report.steps import report_steps
from benchhand_core.viewer import (
    INDEX_PATH,
    SceneMark,
    ViewerError,
    render_viewer,
    scene_joints,
    scene_marks,
    viewer_size,
    write_viewer,
)
from benchhand_kernel.assembly_glb import assemble_glb
from benchhand_kernel.glb import unpack as glb_unpack
from repo_support import CHECKOUT

from viewer.glb_support import (
    IDENTITY,
    TAMPERED,
    Leaf,
    mesh_mark,
    pack,
    placement_of,
    product_glb,
    scene_document,
    scene_wrapper_mark,
)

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


def marks(leaves: Sequence[Leaf] | None = None) -> list[SceneMark]:
    """The scene the GLB of ``leaves`` depicts, as the build names it to the viewer; by default ``product_glb()``'s."""
    named = [Leaf(pn, pn.lower()) for pn in ("LMP-0001", "LMP-0004")] if leaves is None else leaves
    return [
        SceneMark(each.path, each.pn, each.role, each.hidden, placement_of(each, index))
        for index, each in enumerate(named)
    ]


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
    write_viewer(root, product_glb(), marks())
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
    write_viewer(tmp_path, glb, marks())
    assert (tmp_path / "viewer" / "product.glb").read_bytes() == glb
    page = (tmp_path / INDEX_PATH).read_text(encoding="utf-8")
    assert page == render_viewer(glb, marks())
    assert (
        page.count("<script") == 4
    )  # the GLB, the steps and the check rows (none here) and the page's script


def test_the_written_page_carries_the_full_three_js_licence(tmp_path: Path) -> None:
    """three.js's MIT licence asks for its full text in every copy, and the page is copied away from the repo."""
    write_viewer(tmp_path, product_glb(), marks())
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
        write_viewer(tmp_path, b"not a glb at all", marks())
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
    write_viewer(tmp_path, product_glb(), marks())
    before = {path: path.read_bytes() for path in sorted((tmp_path / "viewer").iterdir())}
    with pytest.raises(ViewerError):
        write_viewer(tmp_path, glb, marks())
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
    write_viewer(root, product_glb(leaves), marks(leaves), steps)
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
    page = render_viewer(product_glb(leaves), marks(leaves), [told, *steps[1:]])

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
    write_viewer(root, product_glb(leaves), marks(leaves), _lamp_steps()[1], HEAD_ROWS)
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


@pytest.fixture(scope="module")
def from_part(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """The scene of lamp-fdm-steps opened at ``#part=LMP-0004``, then put back in that part's view before each role's
    "Only" button, the first occurrence's switch and "Show all".

    PR-justified: it starts Chrome (about 2 s) because whether each control says what the canvas shows, as a reader
    leaves the part view, is the page script's behaviour, which only a browser runs (PR #1443 review r1)."""
    return _opened_scene(tmp_path_factory.mktemp("a part view") / "lamp", _lamp_scene(), "#part=LMP-0004")


@needs_browser
def test_the_part_in_the_url_is_shown_alone_with_its_check_rows(from_part: dict[str, Any]) -> None:
    opened = from_part
    assert opened["errors"] == []
    assert [part["pn"] for part in opened["first"]["parts"] if part["visible"]] == ["LMP-0004"]
    assert opened["partView"] == {
        "selected": "LMP-0004",
        "options": ["", "LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"],
        "panelHidden": False,
        "status": "Check rows of LMP-0004.",
        "where": "LMP-0004 in the scene: 1 occurrence, each where the assembly places it.",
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
    assert opened["partView"]["where"] == "LMP-9999 isn't in this scene, so nothing is shown."


@needs_browser
def test_the_part_view_s_role_switches_say_what_it_shows(from_part: dict[str, Any]) -> None:
    assert from_part["fromPart"]["opened"] == {
        "hash": "#part=LMP-0004",
        "selected": "LMP-0004",
        "panelHidden": False,
        "shown": ["LMP-0004"],
        "switches": [["make", True], ["buy", False], ["existing", False]],
    }


@needs_browser
def test_only_buy_from_the_part_view_shows_the_bought_parts_and_closes_the_part_view(
    from_part: dict[str, Any],
) -> None:
    """PR #1443 review r1 (P0): from ``#part=LMP-0004``, "Only Buy" shows LMP-0008, LMP-0009 and LMP-0010 alone,
    the fragment is gone, the selector reads all parts and the part's check panel is hidden."""
    assert from_part["fromPart"]["only"]["buy"] == {
        "hash": "",
        "selected": "",
        "panelHidden": True,
        "shown": ["LMP-0008", "LMP-0009", "LMP-0010"],
        "switches": [["make", False], ["buy", True], ["existing", False]],
    }
    assert from_part["fromPart"]["only"]["make"]["shown"] == ["LMP-0001", "LMP-0004"]
    assert from_part["fromPart"]["only"]["existing"]["hash"] == ""


@needs_browser
def test_an_occurrence_switch_from_the_part_view_closes_it(from_part: dict[str, Any]) -> None:
    """Opened from the start state, the part view's first occurrence is hidden; its switch closes the part view, so
    the whole scene shows again with that switch on."""
    own = from_part["fromPart"]["own"]
    assert (own["hash"], own["selected"], own["panelHidden"]) == ("", "", True)
    assert sorted(own["shown"]) == ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]


@needs_browser
def test_show_all_from_the_part_view_shows_the_whole_scene_and_closes_the_part_view(
    from_part: dict[str, Any],
) -> None:
    """PR #1443 review r1 (P0): "Show all" straight from the part view restores the scene and drops the fragment and
    the part's check panel with it."""
    shown = from_part["fromPart"]["showAll"]
    assert {**shown, "shown": sorted(shown["shown"])} == {
        "hash": "",
        "selected": "",
        "panelHidden": True,
        "shown": ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"],
        "switches": [["make", True], ["buy", True], ["existing", True]],
    }


def _phantom_elsewhere(document: dict[str, Any], where: str, leaves: list[Leaf]) -> None:
    if where == "scene":
        scene_wrapper_mark(document)
    else:
        mesh_mark(document, 1 + next(index for index, leaf in enumerate(leaves) if leaf.pn == "LMP-0004"))


@needs_browser
@pytest.mark.parametrize("where", ["scene", "mesh"])
def test_a_mark_outside_the_node_definitions_is_no_occurrence(
    tmp_path: Path, from_part: dict[str, Any], where: str
) -> None:
    """PR #1443 review r2 (P0): the host reads marks from the glTF nodes alone, and three.js copies a scene's and a
    mesh's extras to their objects too. A phantom occurrence mark on the scene, or on a mesh under LMP-0004's real
    occurrence, passes the host's check, so the page must read marks as the host does: neither becomes selectable,
    and ``#part=LMP-0004`` draws the same canvas as the clean scene, not one with the phantom's ancestor hidden."""
    leaves = _lamp_scene()
    document, blob = scene_document(leaves)
    _phantom_elsewhere(document, where, leaves)
    root = tmp_path / "lamp"
    write_viewer(root, pack(document, blob), marks(leaves), _lamp_steps()[1], HEAD_ROWS)

    opened = probe(root / INDEX_PATH, fragment="#part=LMP-0004")

    assert opened["errors"] == []
    assert opened["partView"]["options"] == from_part["partView"]["options"]
    assert opened["first"]["parts"] == from_part["first"]["parts"]
    assert opened["first"]["drawing"] == from_part["first"]["drawing"]


@needs_browser
def test_no_part_open_shows_no_check_panel(roled: dict[str, Any]) -> None:
    assert roled["partView"]["selected"] == ""
    assert roled["partView"]["panelHidden"] is True


def test_the_page_holds_the_check_rows_of_the_report_and_sizes_itself_with_them() -> None:
    glb = product_glb(_lamp_scene())
    page = render_viewer(glb, marks(_lamp_scene()), (), HEAD_ROWS)
    data = page.partition('<script id="product-checks" type="application/json">')[2].partition("</script>")[0]
    assert [
        (row["part"], row["strength"]["status"], row["stiffness"]["message"]) for row in json.loads(data)
    ] == [("LMP-0004", "pass", "not built")]
    assert "solve" not in json.loads(data)[0]
    assert len(page.encode("utf-8")) == viewer_size(glb, (), HEAD_ROWS)


_TAMPERED_WHY = {
    "wrong-role": r"marks the occurrence \S+ \(LMP-\d{4}, context\), where the scene has \S+ \(LMP-\d{4}, make\)",
    "phantom": r"marks the occurrence ghost \(LMP-0999, make\), which the scene doesn't hold",
    "nested-mark": r"marks node \d+ \('faces'\) inside the occurrence \S+, and only the assembly's own nodes",
    "unmarked": r"has geometry at node \d+ \('stray'\) that no occurrence owns",
    "mark-without-mesh": r"marks the occurrence \S+ \(LMP-\d{4}, \w+\), which holds no mesh to draw",
    "hidden-0": r"a mark viewer/glb-extras refuses \(occurrence\.hidden: Input should be a valid boolean\)",
    "scalar-child": r"gives node \d+ \('[^']+'\) children that aren't a list",
}


@pytest.mark.parametrize("way", sorted(TAMPERED))
def test_a_glb_whose_marks_are_not_the_scene_writes_no_viewer(tmp_path: Path, way: str) -> None:
    """A whole GLB of the right bytes is still no picture of the scene when its marks aren't the scene's: a wrong
    role, a phantom occurrence, a mark copied inside an occurrence from a part's GLB, or geometry no occurrence
    owns, which no role switch would ever hide (PR #1443 review r1)."""
    leaves = _lamp_scene()
    document, blob = scene_document(leaves)
    TAMPERED[way](document)
    with pytest.raises(ViewerError, match=_TAMPERED_WHY[way]):
        write_viewer(tmp_path, pack(document, blob), marks(leaves))
    assert not (tmp_path / "viewer").exists()


def test_a_glb_that_misses_an_occurrence_or_its_hidden_flag_writes_no_viewer() -> None:
    leaves = _lamp_scene()
    glb = product_glb(leaves)
    extra = SceneMark("spare", "LMP-0001", "make", False, IDENTITY)
    with pytest.raises(
        ViewerError, match=r"has no occurrence spare \(LMP-0001, make\), which the scene holds"
    ):
        render_viewer(glb, [*marks(leaves), extra])
    hidden = [each._replace(hidden=each.role == "existing") for each in marks(leaves)]
    with pytest.raises(ViewerError, match=r"where the scene has \S+ \(LMP-0003, existing, hidden\)"):
        render_viewer(glb, hidden)
    with pytest.raises(ViewerError, match="marks the occurrence"):
        render_viewer(glb, marks(leaves)[1:])


def test_a_glb_that_draws_a_node_twice_or_holds_a_mark_the_contract_refuses_writes_no_viewer() -> None:
    document, blob = scene_document([Leaf("LMP-0001", "lmp-0001")])
    document["scenes"][0]["nodes"] = [0, 1]
    with pytest.raises(ViewerError, match="reaches node 1 twice"):
        render_viewer(pack(document, blob), marks([Leaf("LMP-0001", "lmp-0001")]))
    document, blob = scene_document([Leaf("LMP-0001", "lmp-0001")])
    del document["nodes"][0]["extras"]["benchhand"]["hidden"]
    with pytest.raises(ViewerError, match="a mark viewer/glb-extras refuses"):
        render_viewer(pack(document, blob), marks([Leaf("LMP-0001", "lmp-0001")]))


def test_a_glb_whose_marks_are_the_scene_in_any_order_writes_its_viewer() -> None:
    leaves = _lamp_scene()
    assert render_viewer(product_glb(leaves), list(reversed(marks(leaves))))


# Joint playback (design-v8.8 M6.3b)
#
# The scenes are the kernel's own scene GLB of a fixture: benchhand_kernel.assembly_glb writes it from the trees and
# joints load_scene gives, with a cube for each part, so the frames the viewer poses from are the ones a build writes.
# ui/viewer/scripts/pose.mjs runs the page's pose code (src/joints.ts) on it in Node, and probe.mjs drives the page's
# sliders in Chrome. A point is in mm of its occurrence's own frame, and lands in the glTF world: metres, Y up.

POSE = REPO / "ui" / "viewer" / "scripts" / "pose.mjs"
FIXTURES = REPO / "tests" / "fixtures"
CORNER = [15.0, 40.0, 0.0]
"""The moving hinge plate's corner, in its own frame (tests/fixtures/hinge-sweep/parts/HSW-0002/model.py)."""
CORNER_AT = {
    0.0: (92.99038105676658, 92.14101615137754, 20.0),
    30.0: (95.66987298107781, 87.5, 40.0),
    90.0: (112.99038105676658, 57.5, 60.0),
    -45.0: (98.84824543303563, 81.99489742783178, -8.284271247461902),
}
"""Where hinge-sweep's j-001 puts the corner at each value, in world mm: turned about the fixed plate's +X through its
origin, which the scene places at (100, 50, 20) turned 30 deg about +Z. The kernel's Pinocchio model puts it at the
30 deg point too (providers/kernel/tests/kernel/test_collision_kinematics.py)."""
WITHIN_M = 1e-9
"""1e-6 mm, in the GLB's metres."""
needs_node = pytest.mark.skipif(
    not (shutil.which("node") and (REPO / "ui" / "viewer" / "node_modules" / "esbuild").is_dir())
    and not IN_CI,
    reason="needs Node and `pnpm install` in ui/",
)


def _in_glb(mm: Sequence[float]) -> list[float]:
    """A world point in mm, Z up, as the glTF world holds it: metres, Y up."""
    return [mm[0] / 1000, mm[2] / 1000, -mm[1] / 1000]


def _part() -> tuple[dict[str, Any], bytes]:
    """A part's GLB as the kernel reads one: the cube, on one unmarked node."""
    document, blob = scene_document([Leaf("LMP-0001", "lmp-0001")])
    return {**document, "scenes": [{"nodes": [0]}], "nodes": [{"name": "faces", "mesh": 0}]}, blob


def _kernel_scene(fixture: str, nominal: float | None = None) -> tuple[bytes, list[SceneMark | GlbJointMark]]:
    """The scene GLB the kernel writes for ``fixture``, and the scene the build names to the viewer; with ``nominal``,
    each joint's nominal set to it after the scene is built, which a build's own scene refuses outside the range."""
    built = load_scene(FIXTURES / fixture, "assembly")
    assert isinstance(built, Built), built
    tree = built.tree.model_dump(mode="json", by_alias=True, exclude_none=True)
    for each in tree.get("joints", ()) if nominal is not None else ():
        each["nominal"] = nominal
    pns = {each.pn for each in built.instances}
    glb = assemble_glb(tree["scene"], dict.fromkeys(pns, _part()), tree.get("joints", ()))
    return glb, [*scene_marks(built.tree.scene), *scene_joints(ExportTree.model_validate(tree))]


def _pose(glb: bytes, folder: Path, plan: list[dict[str, Any]]) -> dict[str, Any]:
    (folder / "scene.glb").write_bytes(glb)
    result = subprocess.run(
        ["node", str(POSE), str(folder / "scene.glb"), json.dumps(plan)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    return json.loads(result.stdout)


def _corner(at: float) -> dict[str, Any]:
    return {"values": {"j-001": at}, "points": [["moving", CORNER]]}


HINGE_PLAN = [_corner(30.0), {"values": {}, "points": [["moving", CORNER]]}, _corner(120.0), _corner(-60.0)]
LAMP_OCCURRENCES = ("base", "base-bushing", "upper-link", "head", "head-bushing", "head-insert")
TRIAD = [[0.0, 0.0, 0.0], [100.0, 0.0, 0.0], [0.0, 0.0, 100.0]]
"""Three points off one line: a rigid motion that keeps all three keeps the frame."""
LAMP_POINTS = [[occurrence, point] for occurrence in LAMP_OCCURRENCES for point in TRIAD]
LAMP_PLAN = [
    {"values": {}, "points": LAMP_POINTS},
    {"values": {"j-003": 30.0}, "points": LAMP_POINTS},
    {"values": {"j-003": 0.0}, "points": LAMP_POINTS},
    {"values": {"j-007": 0.0}, "points": []},
    {"values": {"j-099": 1.0}, "points": []},
    {"values": {"j-003": "not a number"}, "points": []},
]


@pytest.fixture(scope="module")
def hinge_posed(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """hinge-sweep posed by the page's code in Node: j-001 at 30 deg, at nominal, and past each end of its range.

    PR-justified: one Node run (about 0.2 s, most of it esbuild bundling the page's modules) because M6.3b's
    acceptance, where the viewer puts the plate, is that code's output; every pose of the plan shares the run."""
    return _pose(_kernel_scene("hinge-sweep")[0], tmp_path_factory.mktemp("hinge"), HINGE_PLAN)


@pytest.fixture(scope="module")
def lamp_posed(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """lamp-fdm posed by the page's code in Node: as shown, j-003 at 30 deg and at nominal, and three refused poses.

    PR-justified: one Node run (about 0.3 s), shared by every pose, for the same reason as ``hinge_posed``."""
    return _pose(_kernel_scene("lamp-fdm")[0], tmp_path_factory.mktemp("lamp"), LAMP_PLAN)


@needs_node
def test_at_nominal_plus_30_degrees_the_plate_corner_lies_where_the_kernel_s_pinocchio_pose_puts_it(
    hinge_posed: dict[str, Any],
) -> None:
    assert hinge_posed["moving"] == ["j-001"]
    turned, nominal = hinge_posed["poses"][:2]
    assert turned["taken"] == {"j-001": 30.0}
    assert math.dist(turned["points"][0], _in_glb(CORNER_AT[30.0])) <= WITHIN_M
    assert math.dist(nominal["points"][0], _in_glb(CORNER_AT[0.0])) <= WITHIN_M


@needs_node
def test_a_value_outside_the_range_is_clamped_to_its_end(hinge_posed: dict[str, Any]) -> None:
    """Ported from the reference's AnimateLimits.test_values_outside_the_joint_limits_are_rejected
    (reference/skills/cad-viewer/tests/test_viewer.py): a slider clamps where a motion plan refused (M6.3b)."""
    high, low = hinge_posed["poses"][2:]

    assert (high["taken"], low["taken"]) == ({"j-001": 90.0}, {"j-001": -45.0})
    assert math.dist(high["points"][0], _in_glb(CORNER_AT[90.0])) <= WITHIN_M
    assert math.dist(low["points"][0], _in_glb(CORNER_AT[-45.0])) <= WITHIN_M


def _moved(pose: dict[str, Any], shown: dict[str, Any]) -> list[str]:
    """The lamp's occurrences that ``pose`` puts elsewhere than ``shown`` does."""
    return [
        occurrence
        for at, occurrence in enumerate(LAMP_OCCURRENCES)
        if any(
            math.dist(pose["points"][at * len(TRIAD) + k], shown["points"][at * len(TRIAD) + k]) > WITHIN_M
            for k in range(len(TRIAD))
        )
    ]


@needs_node
def test_a_joint_moves_its_child_and_what_is_fixed_to_it_and_nothing_else(lamp_posed: dict[str, Any]) -> None:
    """Ported from the reference's AnimateLimits.test_tracks_move_only_the_parts_beyond_the_joint: on lamp-fdm, j-003
    turns the head, and the bushing and insert fixed to it by j-008 and j-009; at nominal nothing moves."""
    shown, turned, nominal = lamp_posed["poses"][:3]

    assert lamp_posed["moving"] == ["j-003"]
    assert _moved(turned, shown) == ["head", "head-bushing", "head-insert"]
    assert _moved(nominal, shown) == []


@needs_node
def test_a_fixed_joint_moves_nothing_and_neither_does_an_unknown_joint_or_a_value_that_isn_t_a_number(
    lamp_posed: dict[str, Any],
) -> None:
    """Ported from the reference's AnimateLimits.test_fixed_unknown_and_degenerate_requests. Its degenerate case, a
    plan of one step, has no counterpart: a slider has no steps."""
    assert [each["error"] for each in lamp_posed["poses"][3:]] == [
        "joint j-007 is fixed, so it doesn't move",
        "the scene has no joint j-099",
        "joint j-003 takes a number, not not a number",
    ]


def _without_joints(document: dict[str, Any]) -> None:
    group = document["nodes"][document["scenes"][0]["nodes"][0]]
    group["children"] = group["children"][:-1]


def _joint_nodes(document: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        each
        for each in document["nodes"]
        if each.get("extras", {}).get("benchhand", {}).get("kind") == "joint"
    ]


def _turned_axis(document: dict[str, Any]) -> None:
    _joint_nodes(document)[0]["extras"]["benchhand"]["axis"] = [0.0, 1.0, 0.0]


def _twice(document: dict[str, Any]) -> None:
    joints = document["nodes"][document["nodes"][document["scenes"][0]["nodes"][0]]["children"][-1]]
    joints["children"].append(len(document["nodes"]))
    document["nodes"].append(json.loads(json.dumps(_joint_nodes(document)[0])))


def _stranger(document: dict[str, Any]) -> None:
    joints = document["nodes"][document["nodes"][document["scenes"][0]["nodes"][0]]["children"][-1]]
    joints["children"].append(len(document["nodes"]))
    stranger = json.loads(json.dumps(_joint_nodes(document)[0]))
    stranger["extras"]["benchhand"]["joint"] = "j-099"
    document["nodes"].append(stranger)


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        (_without_joints, "has no joint frame of j-001, which the scene holds"),
        (_turned_axis, "marks the joint j-001 otherwise than the scene has it"),
        (_twice, "marks the joint j-001 twice"),
        (_stranger, "marks the joint j-099, which the scene doesn't hold"),
    ],
    ids=["missing", "other-axis", "twice", "not-in-the-scene"],
)
def test_a_glb_whose_joint_frames_are_not_the_scene_s_joints_writes_no_viewer(
    tamper: Callable[[dict[str, Any]], None], message: str
) -> None:
    glb, scene = _kernel_scene("hinge-sweep")
    document, blob = glb_unpack(glb)
    tamper(document)

    with pytest.raises(ViewerError, match=re.escape(message)):
        render_viewer(pack(document, blob), scene)


def test_the_kernel_s_scene_glb_with_its_joint_frames_writes_its_viewer() -> None:
    glb, scene = _kernel_scene("lamp-fdm")

    assert render_viewer(glb, scene)


def _node_of(document: dict[str, Any], occurrence: str) -> dict[str, Any]:
    return next(
        each
        for each in document["nodes"]
        if each.get("extras", {}).get("benchhand", {}).get("occurrence") == occurrence
    )


def _unturned_fixed(document: dict[str, Any]) -> None:
    """``fixed``'s 30 deg turn dropped, its translation and every mark kept: the plate would start where it should
    and the slider would turn it about another axis (PR #1464 review r1, P0)."""
    matrix = _node_of(document, "fixed")["matrix"]
    matrix[:12] = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0]


def _moved_frame(document: dict[str, Any]) -> None:
    """The joint frame alone moved 1 mm along glTF x, its mark kept."""
    _joint_nodes(document)[0]["matrix"][12] += 0.001


def _turned_scene(document: dict[str, Any]) -> None:
    """The scene's root group turned 90 deg about glTF +Y, so every occurrence's world matrix is turned with it."""
    root = document["nodes"][document["scenes"][0]["nodes"][0]]
    root["rotation"] = [0.0, math.sin(math.pi / 4), 0.0, math.cos(math.pi / 4)]


def _frame_with_child(document: dict[str, Any]) -> None:
    _joint_nodes(document)[0]["children"] = [len(document["nodes"])]
    document["nodes"].append({"name": "below"})


def _frame_outside_its_group(document: dict[str, Any]) -> None:
    root = document["nodes"][document["scenes"][0]["nodes"][0]]
    joints = document["nodes"][root["children"][-1]]
    root["children"].append(joints["children"].pop())


def _short_matrix(document: dict[str, Any]) -> None:
    _node_of(document, "fixed")["matrix"].pop()


def _wrapped(document: dict[str, Any], occurrence: str, wrappers: list[dict[str, Any]]) -> dict[str, Any]:
    """The node of ``occurrence``, put below the unmarked ``wrappers``, the first the outermost, where it hung; the node."""
    nodes = document["nodes"]
    node = _node_of(document, occurrence)
    at = nodes.index(node)
    parent = next(each for each in nodes if at in each.get("children", []))
    first = len(nodes)
    nodes.extend({"name": f"wrapper {each}", **wrapper} for each, wrapper in enumerate(wrappers, first))
    for above, below in zip(range(first, len(nodes)), [*range(first + 1, len(nodes)), at], strict=True):
        nodes[above]["children"] = [below]
    parent["children"][parent["children"].index(at)] = first
    return node


_SHEAR = [1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
"""A glTF column-major matrix that shears x by +1 of y."""
_UNSHEAR = [1.0, 0.0, 0.0, 0.0, -1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _cancelling_shears(document: dict[str, Any]) -> None:
    """Two wrappers above ``fixed`` whose raw matrices multiply to one, and whose decomposed transforms don't (PR #1464
    delta review, P0): the page would read the joint frame in another space than the host checked."""
    _wrapped(document, "fixed", [{"matrix": _SHEAR}, {"matrix": _UNSHEAR}])


def _compensating_scales(factor: float) -> Callable[[dict[str, Any]], None]:
    """``moving``'s matrix on a wrapper, a scale of ``factor`` in y below it and one of 1 / ``factor`` on ``moving``: the
    nominal world matrix is the scene's, and the page's local matrix for a pose would hold a shear (P0)."""

    def tamper(document: dict[str, Any]) -> None:
        node = _node_of(document, "moving")
        placed = node.pop("matrix")
        _wrapped(document, "moving", [{"matrix": placed}, {"scale": [1.0, factor, 1.0]}])
        node["scale"] = [1.0, 1 / factor, 1.0]

    return tamper


def _null_matrix(document: dict[str, Any]) -> None:
    """An explicit ``matrix: null`` on the scene's root: glTF's loader reads it as a matrix and the page doesn't load."""
    document["nodes"][document["scenes"][0]["nodes"][0]]["matrix"] = None


def _skewed_quaternion(document: dict[str, Any]) -> None:
    """A rotation that isn't a unit quaternion, which scales."""
    node = _node_of(document, "fixed")
    node["translation"] = node.pop("matrix")[12:15]
    node["rotation"] = [0.0, 0.5, 0.0, 1.0]


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        (_cancelling_shears, "a transform that isn't a rigid placement"),
        (_compensating_scales(2.0), "a transform that isn't a rigid placement"),
        (_compensating_scales(0.5), "a transform that isn't a rigid placement"),
        (_skewed_quaternion, "a transform that isn't a rigid placement"),
        (_null_matrix, "a matrix that isn't the numbers glTF gives it"),
    ],
    ids=["cancelling-shears", "scale-2-and-half", "scale-half-and-2", "non-unit-quaternion", "null-matrix"],
)
def test_a_glb_with_a_node_that_is_not_a_rigid_placement_or_a_null_matrix_writes_no_viewer(
    tamper: Callable[[dict[str, Any]], None], message: str
) -> None:
    """PR #1464 delta review (P0): the kernel writes rigid placements only, so the host refuses any node whose
    transform isn't, and a product of rigid matrices is what three.js draws, and what the page's pose composes."""
    glb, scene = _kernel_scene("hinge-sweep")
    document, blob = glb_unpack(glb)
    tamper(document)

    with pytest.raises(ViewerError, match=re.escape(message)):
        render_viewer(pack(document, blob), scene)


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        (_unturned_fixed, "places the occurrence fixed (HSW-0001, make) elsewhere than the scene does"),
        (_moved_frame, "places the joint frame of j-001 elsewhere than the scene does"),
        (_turned_scene, "places the occurrence fixed (HSW-0001, make) elsewhere than the scene does"),
        (_frame_with_child, "gives the joint frame of j-001 at node"),
        (_frame_outside_its_group, "has the joint frame of j-001 at node"),
        (_short_matrix, "a matrix that isn't the numbers glTF gives it"),
    ],
    ids=[
        "fixed-unturned",
        "frame-moved",
        "scene-turned",
        "frame-with-child",
        "frame-outside-group",
        "short-matrix",
    ],
)
def test_a_glb_that_places_an_occurrence_or_a_joint_frame_elsewhere_than_the_scene_writes_no_viewer(
    tamper: Callable[[dict[str, Any]], None], message: str
) -> None:
    """PR #1464 review r1 (P0): the page turns a joint about its parent occurrence's world matrix, so the host holds
    each occurrence's and each joint frame's world matrix to the scene's placements, and each frame to a leaf of the
    hidden [Joints] group, not the marks alone."""
    glb, scene = _kernel_scene("hinge-sweep")
    document, blob = glb_unpack(glb)
    tamper(document)

    with pytest.raises(ViewerError, match=re.escape(message)):
        render_viewer(pack(document, blob), scene)


def test_a_placement_given_as_translation_and_rotation_is_the_matrix_it_composes() -> None:
    """The control: ``fixed``'s matrix written as the translation and quaternion of the same turn, 30 deg about the
    record's +Z, which is glTF's +Y, is the same placement, as three.js composes it."""
    glb, scene = _kernel_scene("hinge-sweep")
    document, blob = glb_unpack(glb)
    node = _node_of(document, "fixed")
    translation = node.pop("matrix")[12:15]
    node.update(translation=translation, rotation=[0.0, math.sin(math.pi / 12), 0.0, math.cos(math.pi / 12)])

    assert render_viewer(pack(document, blob), scene)


@pytest.fixture(scope="module")
def hinged(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """hinge-sweep's viewer page, its slider set to nominal + 30 deg, then past each end of its range.

    PR-justified: it starts Chrome (about 2 s) because M6.3b's acceptance, where the slider puts the plate, is the page
    script's behaviour, which only a browser runs."""
    root = tmp_path_factory.mktemp("a hinged build") / "hinge"
    write_viewer(root, *_kernel_scene("hinge-sweep"))
    plan = [_corner(30.0), _corner(120.0), _corner(-60.0)]
    return probe(root / INDEX_PATH, "--pose", json.dumps(plan))


@needs_browser
def test_the_slider_at_nominal_plus_30_puts_the_plate_corner_where_the_kernel_s_pinocchio_pose_does(
    hinged: dict[str, Any],
) -> None:
    assert hinged["errors"] == []
    assert hinged["joints"]["sliders"] == [["j-001", -45, 90, 0]]
    turned = hinged["joints"]["posed"][0]
    assert [each["value"] for each in turned["joints"]] == [30]
    assert math.dist(turned["points"][0], _in_glb(CORNER_AT[30.0])) <= WITHIN_M


@needs_browser
def test_a_slider_set_past_its_range_poses_the_scene_at_the_range_s_end(hinged: dict[str, Any]) -> None:
    high, low = hinged["joints"]["posed"][1:]
    assert ([each["value"] for each in high["joints"]], [each["value"] for each in low["joints"]]) == (
        [90],
        [-45],
    )
    assert math.dist(high["points"][0], _in_glb(CORNER_AT[90.0])) <= WITHIN_M
    assert math.dist(low["points"][0], _in_glb(CORNER_AT[-45.0])) <= WITHIN_M


@pytest.fixture(scope="module")
def lamp_page(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """lamp-fdm's viewer page from the kernel's scene GLB, opened.

    PR-justified: it starts Chrome (about 2 s) because "a fixed joint has no slider" (M6.3b) is the page script's
    behaviour, which only a browser runs, and the lamp is the fixture with fixed joints beside a moving one."""
    root = tmp_path_factory.mktemp("a jointed build") / "lamp"
    write_viewer(root, *_kernel_scene("lamp-fdm"))
    return probe(root / INDEX_PATH)


@needs_browser
def test_a_fixed_joint_has_no_slider(lamp_page: dict[str, Any]) -> None:
    assert lamp_page["errors"] == []
    assert lamp_page["joints"]["sliders"] == [["j-003", -45, 45, 0]]


OUTSIDE = "the nominal of joint j-001, 100, is outside its range [-45, 90]"
"""Why hinge-sweep's j-001 at 100 over [-45, 90] poses nothing: a slider over the range would start at 90 and claim
100 while the scene shows the nominal geometry (PR #1464 review r1, P0). A build's own scene refuses it first
(tests/kernel/test_scene.py); the page refuses a GLB that holds it anyway."""


@needs_node
def test_a_joint_whose_nominal_lies_outside_its_range_poses_nothing(tmp_path: Path) -> None:
    assert _pose(_kernel_scene("hinge-sweep", nominal=100.0)[0], tmp_path, []) == {"error": OUTSIDE}


@needs_browser
def test_a_joint_whose_nominal_lies_outside_its_range_has_no_slider_and_the_page_says_why(
    tmp_path: Path,
) -> None:
    root = tmp_path / "hinge"
    write_viewer(root, *_kernel_scene("hinge-sweep", nominal=100.0))

    opened = probe(root / INDEX_PATH)

    assert opened["errors"] == []
    assert opened["joints"]["sliders"] == []
    assert opened["joints"]["status"] == f"The joints can't be moved: {OUTSIDE}."
