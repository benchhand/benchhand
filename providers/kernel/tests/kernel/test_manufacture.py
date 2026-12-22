# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's manufacturing state and the pinned font in every hook (spec 016, FR-026, FR-027, FR-070; bead
bhn-q5op3), driven over the protocol against the real provider and the real kernel.

Ported, as behaviour, from the prototype's ``test_cad_model.py``: ``test_a_hook_needs_its_declaration_and_a_declaration_its_callable_hook``,
``test_a_different_state_without_a_tolerance_is_refused_before_the_kernels`` and
``test_volume_drift_solid_count_and_an_invalid_state_block_the_version``. The part is a 10 by 20 by 30 mm block,
6,000 mm3, and its different state is a 60 by 20 by 5 mm plate of the same volume, as a strap is printed flat and
installed bent. The tests that follow are the analyze step's (security review S5 and S6): the font the kernel reads is
the verified copy, beneath the project root, and a hook gets it as ``build`` does and draws with no other."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

import pytest
from _builds import part
from _font import write_font
from benchhand_kernel import adapters, step
from provider_driver import Result, provider

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)

HEAD = {"cadquery": "import cadquery as cq\n", "build123d": "import build123d as bd\n"}[SUITE]
BLOCK = {"cadquery": "cq.Workplane('XY').box(10, 20, 30)", "build123d": "bd.Box(10, 20, 30)"}[SUITE]
PLATE = {"cadquery": "cq.Workplane('XY').box(60, 20, 5)", "build123d": "bd.Box(60, 20, 5)"}[SUITE]
TWO_BLOCKS = {
    "cadquery": "cq.Compound.makeCompound([cq.Workplane('XY').box(30, 20, 5).val(), "
    "cq.Workplane('XY').box(30, 20, 5).translate((100, 0, 0)).val()])",
    "build123d": "bd.Compound([bd.Box(30, 20, 5), bd.Pos(100, 0, 0) * bd.Box(30, 20, 5)])",
}[SUITE]
TEXT_BLOCK = {
    "cadquery": (
        "cq.Workplane('XY').box(60, 20, 5).cut(cq.Workplane('XY').workplane(offset=2.5)"
        ".text('LMP', 8, -0.6, combine=False, fontPath=params['font_path']))"
    ),
    "build123d": (
        "bd.Box(60, 20, 5) - bd.extrude(bd.Pos(0, 0, 2.5) * bd.Text('LMP', 8, font_path=params['font_path']), amount=-0.6)"
    ),
}[SUITE]
STATE = {"state": "flat", "tolerance": {"rel": 1e-6}}
BOW_TIE = "[(0, 0), (60, 20), (60, 0), (0, 10)]"
"""A polygon whose sides cross: its two lobes wind opposite ways, so its signed area is 300 mm2."""
SELF_CROSSING = {
    "cadquery": f"cq.Workplane('XY').polyline({BOW_TIE}).close().extrude(5)",
    "build123d": f"bd.extrude(bd.Face(bd.Wire.make_polygon({BOW_TIE}, close=True)), 5)",
}[SUITE]
"""A real invalid solid, the bow tie extruded 5 mm: OCCT's ``BRepCheck_Analyzer`` refuses it as the kernel builds it,
and passes it once it has been through STEP, with one solid and the volume of its signed area, 1,500 mm3."""
SAME_VOLUME_BLOCK = {"cadquery": "cq.Workplane('XY').box(10, 15, 10)", "build123d": "bd.Box(10, 15, 10)"}[
    SUITE
]
A_FACE = {"cadquery": "cq.Face.makePlane(60, 20)", "build123d": "bd.Face.make_rect(60, 20)"}[SUITE]


def source(hook: str | None, build: str = BLOCK, extra: str = "") -> str:
    """A ``model.py`` whose ``build`` returns ``build`` and whose ``build_manufacture`` returns the ``hook``
    expression, when there is one. ``extra`` goes before ``build``."""
    found = f"{HEAD}\nPARAMS = {{}}\n{extra}\n\ndef build(params):\n    return {build}\n"
    if hook is not None:
        found += f"\n\ndef build_manufacture(params):\n    return {hook}\n"
    return found


def declared(request: dict[str, Any], state: dict[str, Any] | None = STATE) -> dict[str, Any]:
    """``request`` with the record's different state, and the file the host made for it."""
    if state is not None:
        request["manufacture"] = state
        request["outputs"]["manufactureStep"] = str(
            Path(request["outputs"]["step"]).with_name("manufacture.step")
        )
    return request


def project_of(tmp_path: Path) -> Path:
    """The project root of ``run(tmp_path, ...)``."""
    return tmp_path / "run" / "project"


def run(
    tmp_path: Path,
    text: str,
    state: dict[str, Any] | None = STATE,
    font: dict[str, str] | None = None,
) -> tuple[Path, Result]:
    base = tmp_path / "run"
    project, out, scratch = project_of(tmp_path), base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True, exist_ok=True)
    with provider(project, scratch) as host:
        result = host.build(out, [declared(part(project, out, "TST-0001", text), state)], font=font)
    return out, result


def font_ref(path: Path, sha256: str | None = None) -> dict[str, str]:
    """The pinned font at ``path`` as a request names it, with its sha256 or the one given."""
    return {"path": str(path), "sha256": sha256 or hashlib.sha256(path.read_bytes()).hexdigest()}


def font_in(folder: Path, name: str = "font.ttf") -> Path:
    """The test font of ``_font.py``, written as ``folder/name``."""
    folder.mkdir(parents=True, exist_ok=True)
    return write_font(folder / name)


@pytest.fixture
def font(tmp_path: Path) -> Path:
    """The test font of ``_font.py``, written beneath the project root of ``run(tmp_path, ...)``."""
    return font_in(project_of(tmp_path) / "fonts")


def record_of(out: Path) -> dict[str, Any]:
    return json.loads((out / "parts/TST-0001/build.json").read_text(encoding="utf-8"))


def test_a_part_with_a_different_state_builds_it_from_its_hook_and_lists_the_files(tmp_path: Path) -> None:
    out, built = run(tmp_path, source(PLATE))

    assert [(each["pn"], each["status"]) for each in built.parts] == [("TST-0001", "pass")]
    record = record_of(out)
    manufactured = (out / "parts/TST-0001/manufacture.step").read_bytes()
    assert [each["path"] for each in record["outputs"]] == [
        "parts/TST-0001.step",
        "parts/TST-0001.glb",
        "parts/TST-0001.manufacture.step",
    ]
    assert record["outputs"][2]["sha256"] == hashlib.sha256(manufactured).hexdigest()
    assert record["metrics"]["volume_mm3"] == pytest.approx(6000.0, abs=1e-6)
    assert [(each["role"]) for each in built.result["artifacts"]] == [
        "step",
        "glb",
        "manufacture-step",
        "part-build",
    ]
    assert b"AP242" in manufactured


def test_a_part_with_no_different_state_writes_no_manufacturing_file(tmp_path: Path) -> None:
    out, built = run(tmp_path, source(None), state=None)

    assert built.parts[0]["status"] == "pass"
    assert not (out / "parts/TST-0001/manufacture.step").exists()
    assert [each["role"] for each in built.result["artifacts"]] == ["step", "glb", "part-build"]


REFUSED = [
    (
        source(PLATE),
        None,
        "defines build_manufacture, but the record declares no different manufacturing state",
    ),
    (source(None), STATE, "defines no build_manufacture, which the record's 'flat' state needs"),
    (source(None, extra="build_manufacture = 3\n"), STATE, "build_manufacture is not callable"),
]


@pytest.mark.parametrize(("text", "state", "message"), REFUSED)
def test_a_hook_needs_its_declaration_and_a_declaration_its_callable_hook(
    tmp_path: Path, text: str, state: dict[str, Any] | None, message: str
) -> None:
    """The refusal comes before ``build`` runs: this model's ``build`` would raise ``RuntimeError`` if it did."""
    raising = text.replace("    return " + BLOCK, "    raise RuntimeError('build ran')", 1)

    out, built = run(tmp_path, raising, state)

    failed = built.parts[0]
    assert failed["status"] == "fail"
    assert failed["error"]["code"] == "kernel.manufacture_refused"
    assert message in failed["error"]["message"]
    assert failed["error"]["file"] == "parts/TST-0001/model.py"
    assert sorted(path.name for path in (out / "parts" / "TST-0001").iterdir()) == []


@pytest.mark.parametrize("tolerance", [None, {}])
def test_a_different_state_without_a_tolerance_is_refused_before_the_kernels(
    tmp_path: Path, tolerance: Any
) -> None:
    state: dict[str, Any] = {"state": "flat"}
    if tolerance is not None:
        state["tolerance"] = tolerance

    out, built = run(tmp_path, source(PLATE), state)

    error = built.reply["error"]
    assert error["data"]["code"] == "invalid-params"
    assert error["data"]["detail"]["pointer"].startswith("/input/parts/0/manufacture")
    assert not (out / "scratch").exists()  # no worker started
    assert not (out / "parts" / "TST-0001" / "build.json").exists()


INVALID_READBACK = (
    "import dataclasses\n"
    "from benchhand_kernel import step\n"
    "read = step.read_step\n"
    "step.read_step = lambda path: dataclasses.replace(read(path), valid=False) if 'manufacture' in path.name else read(path)\n"
)
"""Statements, run at the model's import, that make this worker's read-back of the manufactured state say it is
invalid while the hook's own shape is valid. No geometry found does that, since OCCT's reader heals rather than
breaks, so this case alone stands in for the read-back check; ``SELF_CROSSING`` is the hook's real invalid shape."""

BLOCKS = [
    (
        source(f"{PLATE.replace('5)', '5.5)')}"),
        "identity: volume_within_tolerance: the 'flat' state's volume differs from the installed state's by 600 mm3, "
        "over the 0.006 mm3 allowed",
    ),
    (
        source(TWO_BLOCKS),
        "identity: same_solids: the 'flat' state has 2 solids, the installed state has 1",
    ),
    (
        source(SELF_CROSSING, build=SAME_VOLUME_BLOCK),
        "identity: the 'flat' state's own shape is invalid (BRepCheck), before its STEP export",
    ),
    (
        source(PLATE, extra=INVALID_READBACK),
        "identity: the 'flat' state reads back as an invalid shape (BRepCheck)",
    ),
    (source(A_FACE), "identity: the 'flat' state holds no solid"),
]


@pytest.mark.parametrize(("text", "message"), BLOCKS)
def test_volume_drift_solid_count_and_an_invalid_state_block_the_version(
    tmp_path: Path, text: str, message: str
) -> None:
    out, built = run(tmp_path, text)

    failed = built.parts[0]
    assert failed["status"] == "fail"
    assert failed["error"]["code"] == "kernel.manufacture_failed"
    assert failed["error"]["message"] == f"ManufactureFailed: {message}"
    assert "record" not in failed
    assert built.result["artifacts"] == []
    assert sorted(path.name for path in (out / "parts" / "TST-0001").iterdir()) == []


def test_the_absolute_floor_allows_a_drift_the_relative_tolerance_does_not(tmp_path: Path) -> None:
    drifted = source(PLATE.replace("5)", "5.005)"))

    _, strict = run(tmp_path / "strict", drifted, {"state": "flat", "tolerance": {"rel": 1e-6}})
    _, floored = run(
        tmp_path / "floored", drifted, {"state": "flat", "tolerance": {"rel": 1e-6, "absMm3": 10.0}}
    )

    assert strict.parts[0]["error"]["code"] == "kernel.manufacture_failed"
    assert floored.parts[0]["status"] == "pass"


# ---- the pinned font in a manufacturing-state hook (FR-027, FR-070) -------------------------------------------

TEXT_STATE = {"state": "flat", "tolerance": {"absMm3": 100.0}}


def test_the_pinned_font_reaches_the_manufacturing_state_hook(tmp_path: Path, font: Path) -> None:
    out, built = run(tmp_path, source(TEXT_BLOCK), TEXT_STATE, font_ref(font))

    assert built.parts[0]["status"] == "pass", built.parts[0]
    assert (out / "parts/TST-0001/manufacture.step").stat().st_size > 0


def _bow_tie() -> Any:
    """``SELF_CROSSING``, built here."""
    points = [(0, 0), (60, 20), (60, 0), (0, 10)]
    if SUITE == "cadquery":
        import cadquery as cq  # noqa: PLC0415

        return cq.Workplane("XY").polyline(points).close().extrude(5).val()
    import build123d as bd  # noqa: PLC0415

    return bd.extrude(bd.Face(bd.Wire.make_polygon(points, close=True)), 5)


def test_the_self_crossing_state_reads_back_as_a_valid_solid_of_the_installed_volume(tmp_path: Path) -> None:
    """Why the hook's own shape is checked: the bow tie is invalid as the kernel builds it, and its STEP read-back is
    a valid solid with the installed block's volume, so a check of the read-back alone passes it."""
    shape = _bow_tie()
    written = tmp_path / "bow-tie.step"
    step.write_step(shape, "bow tie", written)
    read = step.read_step(written)

    assert not step.is_valid(shape)
    assert (read.valid, read.solids) == (True, 1)
    assert read.volume_mm3 == pytest.approx(1500.0, abs=1e-6)


def test_the_kernel_reads_the_verified_font_copy(tmp_path: Path, font: Path) -> None:
    """The model gets the request's one copy, by a path relative to its own scratch folder, and the hook the same
    copy: never the path the request names, which an editor could save again meanwhile. The path is the same text
    whatever the output root, so a record that reports it holds nothing volatile."""
    reporting = "from benchhand_sdk.report import report\n"
    text = source(PLATE, extra=reporting).replace(
        "    return " + BLOCK, "    report(font=params['font_path'])\n    return " + BLOCK, 1
    )

    out, built = run(tmp_path, text, STATE, font_ref(font))

    assert built.parts[0]["status"] == "pass", built.parts[0]
    copy = record_of(out)["report"]["font"]
    assert copy == "../request/font.ttf"
    assert str(out) not in json.dumps(record_of(out))
    assert not (out / "scratch").exists()


def test_a_hook_whose_text_names_another_valid_font_is_refused(tmp_path: Path, font: Path) -> None:
    """The request pins and verifies ``font``; the hook's text call names another file, a valid font too. The build
    fails closed rather than draw with a font no one verified."""
    other = font_in(project_of(tmp_path) / "fonts", "other.ttf")
    hook = TEXT_BLOCK.replace("params['font_path']", repr(str(other)))

    out, built = run(tmp_path, source(hook), TEXT_STATE, font_ref(font))

    failed = built.parts[0]
    assert (failed["status"], failed["error"]["code"]) == ("fail", "kernel.font_unusable"), failed
    call = {"cadquery": "Compound.makeText", "build123d": "Text"}[SUITE]
    assert failed["error"]["message"].startswith(f"FontError: {call} uses the font file ")
    assert failed["error"]["message"].endswith(
        "not params['font_path'], the verified copy of the pinned font"
    )
    assert failed["error"]["line"] == source(hook).splitlines().index(f"    return {hook}") + 1
    assert sorted(path.name for path in (out / "parts" / "TST-0001").iterdir()) == []


def test_a_pinned_font_outside_the_project_root_is_refused(tmp_path: Path) -> None:
    outside = font_in(tmp_path / "elsewhere")

    out, built = run(tmp_path, source(TEXT_BLOCK), TEXT_STATE, font_ref(outside))

    failed = built.parts[0]
    assert (failed["status"], failed["error"]["code"]) == ("fail", "kernel.font_outside_project")
    assert failed["error"]["message"] == "FontError: the pinned font isn't beneath the project root"
    assert sorted(path.name for path in (out / "parts" / "TST-0001").iterdir()) == []
    assert not (out / "scratch").exists()


def test_a_font_whose_bytes_differ_from_its_hash_is_refused_in_a_manufacturing_state_hook(
    tmp_path: Path, font: Path
) -> None:
    out, built = run(tmp_path, source(TEXT_BLOCK), TEXT_STATE, font_ref(font, "0" * 64))

    failed = built.parts[0]
    assert failed["status"] == "fail"
    assert failed["error"]["code"] == "kernel.font_unusable"
    assert failed["error"]["message"].startswith("FontError: the pinned font hashes to ")
    assert failed["error"]["message"].endswith("(kernel.geometry_mismatch)")
    assert sorted(path.name for path in (out / "parts" / "TST-0001").iterdir()) == []


def test_an_unloadable_font_is_refused(tmp_path: Path) -> None:
    broken = project_of(tmp_path) / "broken.ttf"
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"this is not a font")

    _, built = run(tmp_path, source(TEXT_BLOCK), TEXT_STATE, font_ref(broken))

    failed = built.parts[0]
    assert (failed["status"], failed["error"]["code"]) == ("fail", "kernel.font_unusable")
    assert failed["error"]["message"] == "FontError: the pinned font doesn't load in the kernel"


def test_a_font_with_no_family_name_is_unusable(tmp_path: Path) -> None:
    """FreeType loads the font without its ``name`` table, and OCCT's font manager, which both kernels ask before
    they draw, refuses it: each kernel would then draw with a system font."""
    project_of(tmp_path).mkdir(parents=True)
    nameless = write_font(project_of(tmp_path) / "nameless.ttf", named=False)

    _, built = run(tmp_path, source(TEXT_BLOCK), TEXT_STATE, font_ref(nameless))

    failed = built.parts[0]
    assert (failed["status"], failed["error"]["code"]) == ("fail", "kernel.font_unusable")
    assert failed["error"]["message"] == "FontError: the pinned font doesn't load in the kernel"


def test_a_missing_font_is_unusable_and_text_without_a_pinned_font_is_refused(tmp_path: Path) -> None:
    gone = project_of(tmp_path / "missing") / "gone.ttf"
    _, missing = run(tmp_path / "missing", source(TEXT_BLOCK), TEXT_STATE, font_ref(gone, "0" * 64))
    _, unpinned = run(tmp_path / "unpinned", source(TEXT_BLOCK), TEXT_STATE)

    assert missing.parts[0]["error"]["code"] == "kernel.font_unusable"
    assert missing.parts[0]["error"]["message"].endswith("(kernel.input_missing)")
    assert unpinned.parts[0]["error"]["code"] == "kernel.font_refused"
    assert "draws text and the request pins no font" in unpinned.parts[0]["error"]["message"]
