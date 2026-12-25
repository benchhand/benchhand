# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a kernel provider does with a part's ``model.py`` (spec 016, FR-008, FR-010; bead bhn-75lt9): the kernel
adapters load a model, call its ``build`` and return the kernel's shape, and a part whose kernel isn't the
provider's is refused before any model or kernel runs. `task kernel-test -- cadquery|build123d` runs it in each
kernel's environment, with the other kernel absent, so the part of the other kernel is the case a mixed record
sends to the other provider (the host splits a record by header: ``test_header.py``).

It also holds the ``parts`` stage of ``kernel/build`` (FR-002, FR-003, FR-019, FR-022, FR-029; bead bhn-v0fxe),
driven over the protocol against the real provider and the real kernel (``provider_driver.py``): the prototype's
``test_ap242_header_and_product_names_read_back``, ``test_the_hashed_manifest_holds_no_volatile_field`` and
``test_kernels_produce_identical_json`` are ported by name, and the cases of the bead's acceptance follow."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sys
import tomllib
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from _builds import build, model_source, part
from _font import write_font
from benchhand_kernel import adapters, fonts, glb, step
from benchhand_kernel.model import ModelError, ParameterMissing
from provider_driver import Result, provider
from repo_support import CHECKOUT

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
OTHER = next(kernel for kernel in adapters.KERNELS if kernel != SUITE)
MANIFEST = tomllib.loads(
    (CHECKOUT / "providers" / "kernel" / "manifests" / f"kernel-{SUITE}.toml").read_text(encoding="utf-8")
)
"""The manifest of this suite's provider: its name and the kernel its environment declares."""
DECLARED = next(
    kernel
    for kernel in adapters.KERNELS
    if any(each.split("==")[0] == kernel for each in MANIFEST["environment"]["dependencies"])
)

HEADERS = {
    "cadquery": '# /// script\n# requires-python = ">=3.12,<3.13"\n# dependencies = ["cadquery==2.8.0"]\n# ///\n',
    # What default_header() gives a part a benchhand tool scaffolds (FR-010); test_header.py pins the same text.
    "build123d": (
        "# /// script\n"
        '# requires-python = ">=3.12,<3.13"\n'
        "# dependencies = [\n"
        '#     "build123d==0.14.0",\n'
        '#     "cadquery-ocp-novtk==8.0.1.1.0",\n'
        "# ]\n"
        "# ///\n"
    ),
}
BODIES = {
    "cadquery": (
        "import cadquery as cq\n\n\n"
        "def build(params):\n    return cq.Workplane('XY').box(params['width'], 10.0, 5.0)\n"
    ),
    "build123d": (
        "from build123d import Box\n\n\ndef build(params):\n    return Box(params['width'], 10.0, 5.0)\n"
    ),
}


def _model(folder: Path, kernel: str, body: str | None = None) -> Path:
    path = folder / "model.py"
    path.write_text(HEADERS[kernel] + (body or BODIES[kernel]), encoding="utf-8")
    return path


def _adapter() -> ModuleType:
    return adapters.adapter_for(SUITE)


def _volume(shape: object) -> float:
    return float(shape.Volume() if SUITE == "cadquery" else shape.volume)  # type: ignore[attr-defined]


def test_the_environment_holds_its_own_kernel_and_not_the_other() -> None:
    assert adapters.installed_kernels() == (SUITE,)
    assert importlib.util.find_spec(OTHER) is None
    assert (adapters.own_kernel(), adapters.provider_name()) == (SUITE, MANIFEST["name"])


def test_the_adapter_loads_a_model_calls_its_build_and_returns_the_kernels_shape(tmp_path: Path) -> None:
    shape = _adapter().load_shape(_model(tmp_path, SUITE), {"width": 20.0})

    assert round(_volume(shape), 6) == 1000.0


def test_build_gets_exactly_the_parameters_given_and_one_it_reads_but_lacks_is_parameters_missing(
    tmp_path: Path,
) -> None:
    """TOML is authoritative (design-v8.7 §2): no ``PARAMS`` default sits under the parameters, so a model that
    declares one still fails when the call leaves it out."""
    path = _model(tmp_path, SUITE, BODIES[SUITE].replace("\n\n\ndef", "\nPARAMS = {'width': 20.0}\n\n\ndef"))

    assert round(_volume(_adapter().load_shape(path, {"width": 30.0})), 6) == 1500.0
    with pytest.raises(ParameterMissing) as missing:
        _adapter().load_shape(path, {"depth": 3.0})
    assert (missing.value.code, missing.value.name) == ("parameters.missing", "width")


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("PARAMS = {}\n", "it has no build(params) function"),
        ("PARAMS = {}\nbuild = 3\n", "it has no build(params) function"),
        ("PARAMS = {}\n\n\ndef build(params):\n    return 'a box'\n", "build returned a str, not a "),
    ],
)
def test_a_model_that_breaks_the_contract_is_refused_with_its_file(
    tmp_path: Path, body: str, message: str
) -> None:
    path = _model(tmp_path, SUITE, body)

    with pytest.raises(ModelError) as refused:
        _adapter().load_shape(path)

    assert str(path) in str(refused.value)
    assert message in str(refused.value)


def test_an_exception_the_model_raises_keeps_the_models_file_and_line(tmp_path: Path) -> None:
    path = _model(
        tmp_path, SUITE, "PARAMS = {}\n\n\ndef build(params):\n    raise ZeroDivisionError('boom')\n"
    )

    with pytest.raises(ZeroDivisionError) as raised:
        _adapter().load_shape(path)

    frame = raised.traceback[-1]
    assert (str(frame.path), frame.lineno + 1) == (str(path), HEADERS[SUITE].count("\n") + 5)


def test_explicit_kernel_must_match_every_part() -> None:
    """A part is held against the provider's declared kernel, the one its manifest's environment pins, and one of
    the other kernel is refused before that kernel or its adapter is imported. The host refuses an explicit kernel
    that differs from a part's header before dispatch (``test_header.py``); this is the provider's own check of
    what reaches it."""
    adapters.refuse_foreign({"TST-0001": DECLARED})
    with pytest.raises(adapters.KernelRefused) as refused:
        adapters.refuse_foreign({"TST-0001": DECLARED, "TST-0002": OTHER, "TST-0003": OTHER})
    with pytest.raises(adapters.KernelRefused):
        adapters.adapter_for(OTHER)

    assert DECLARED == SUITE
    assert str(refused.value) == (
        f"{MANIFEST['name']} builds {DECLARED} and not TST-0002 ({OTHER}), TST-0003 ({OTHER})"
    )
    assert refused.value.code == "kernel.kernel_mismatch"
    assert OTHER not in sys.modules
    assert f"benchhand_kernel.adapters.{OTHER}" not in sys.modules


def test_mixed_default_a_new_part_with_the_default_header_builds_beside_a_part_of_the_other_kernel(
    tmp_path: Path,
) -> None:
    """A record holds a new part, which has the default header, beside an existing part of the other kernel. This
    provider builds the part that names its kernel and refuses the other, which the host sends to the other
    provider. The default is build123d, so in the CadQuery environment the new part is the one it leaves out."""
    parts = {"NEW-0001": "build123d", "OLD-0001": "cadquery"}
    own = {pn: kernel for pn, kernel in parts.items() if kernel == SUITE}
    left_out = {pn: kernel for pn, kernel in parts.items() if kernel != SUITE}
    folder = tmp_path / next(iter(own))
    folder.mkdir()
    path = _model(folder, SUITE)

    adapters.refuse_foreign(own)
    with pytest.raises(adapters.KernelRefused) as refused:
        adapters.refuse_foreign(parts)

    assert round(_volume(_adapter().load_shape(path, {"width": 20.0})), 6) == 1000.0
    assert str(refused.value) == f"{MANIFEST['name']} builds {SUITE} and not {next(iter(left_out))} ({OTHER})"


def test_a_parts_result_says_it_is_nondeterministic_because_it_reports_seconds(tmp_path: Path) -> None:
    """The conformance kit's ``call`` case compares a hook's two results unless one says ``nondeterministic``
    (protocol section 4): each part's ``seconds`` is time the request doesn't carry."""
    _, built, _ = build(tmp_path, {"LMP-0001": model_source()})
    assert built.result["nondeterministic"] is True
    assert [(part["pn"], part["status"]) for part in built.parts] == [("LMP-0001", "pass")]
    assert built.parts[0]["seconds"] > 0


# ---- the parts stage of kernel/build (bead bhn-v0fxe) ---------------------------------------------------------

BOXES = {
    "cadquery": "import cadquery as cq\n\nPARAMS = {{}}\n\n\ndef build(params):\n    return cq.Workplane('XY').box({x}, {y}, {z})\n",
    "build123d": "from build123d import Box\n\nPARAMS = {{}}\n\n\ndef build(params):\n    return Box({x}, {y}, {z})\n",
}
FILLETS = {
    "cadquery": (
        "import cadquery as cq\n\nPARAMS = {}\n\n\ndef build(params):\n    box = cq.Workplane('XY').box(10, 20, 30)\n"
        "    return box.edges().fillet(100.0)\n"
    ),
    "build123d": (
        "from build123d import Box, fillet\n\nPARAMS = {}\n\n\ndef build(params):\n    box = Box(10, 20, 30)\n"
        "    return fillet(box.edges(), radius=100.0)\n"
    ),
}
FILLET_LINE = 8
"""The line of ``FILLETS``' fillet call in either kernel's source."""


def _box(x: float = 10.0, y: float = 20.0, z: float = 30.0) -> str:
    return BOXES[SUITE].format(x=x, y=y, z=z)


def _part(project: Path, out: Path, pn: str, source: str, **fields: Any) -> dict[str, Any]:
    """``_builds.part`` with ``fields``, such as a ``name`` or another ``kernel``, set on the request."""
    return part(project, out, pn, source) | {key: value for key, value in fields.items() if value is not None}


def _build(
    tmp_path: Path,
    sources: dict[str, str],
    *,
    names: dict[str, str] | None = None,
    workers: int = 1,
    label: str = "run",
) -> tuple[Path, Result]:
    """Build ``sources`` (part number to model source) in one provider, into a fresh ``tmp_path/label/out``."""
    base = tmp_path / label
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    with provider(project, scratch) as host:
        parts = [_part(project, out, pn, text, name=(names or {}).get(pn)) for pn, text in sources.items()]
        return out, host.build(out, parts, workers)


def _record(out: Path, pn: str) -> dict[str, Any]:
    return json.loads((out / "parts" / pn / "build.json").read_text(encoding="utf-8"))


def test_ap242_header_and_product_names_read_back(tmp_path: Path) -> None:
    names = {"TST-0001": "TST-0001 Base block", "TST-0002": "TST-0002 Swing arm"}
    out, built = _build(tmp_path, {"TST-0001": _box(), "TST-0002": _box(5, 6, 7)}, names=names)

    assert [(each["pn"], each["status"]) for each in built.parts] == [
        ("TST-0001", "pass"),
        ("TST-0002", "pass"),
    ]
    for pn, name in names.items():
        text = (out / "parts" / pn / "part.step").read_text(encoding="utf-8")
        assert re.search(r"FILE_SCHEMA\(\(\s*'AP242_MANAGED_MODEL_BASED_3D_ENGINEERING", text)
        assert f"PRODUCT('{name}','{name}'" in text
        assert step.read_step(out / "parts" / pn / "part.step").name == name
    header = (out / "parts" / "TST-0001" / "part.step").read_text(encoding="utf-8").split("ENDSEC;")[0]
    assert re.search(
        r"FILE_NAME\('part\.step','1980-01-01T00:00:00',\(''\),\(''\),\s*'benchhand 0\.0\.0',", header
    )
    assert "'benchhand 0.0.0','')" in header.replace("\n  ", "")


def test_the_hashed_manifest_holds_no_volatile_field(tmp_path: Path) -> None:
    """A part's record, which the host hashes, holds no time, host, user or process field, and its STEP header none
    either, so equal inputs give equal bytes in two runs at different times in different folders."""
    first, _ = _build(tmp_path, {"TST-0001": _box()}, label="first")
    second, _ = _build(tmp_path, {"TST-0001": _box()}, label="second")

    record = _record(first, "TST-0001")
    assert sorted(record) == ["glb", "kernel", "metrics", "outputs", "pn", "readback", "warnings"]
    assert (first / "parts/TST-0001/build.json").read_bytes() == (
        second / "parts/TST-0001/build.json"
    ).read_bytes()
    assert (first / "parts/TST-0001/part.glb").read_bytes() == (
        second / "parts/TST-0001/part.glb"
    ).read_bytes()
    assert (first / "parts/TST-0001/part.step").read_bytes() == (
        second / "parts/TST-0001/part.step"
    ).read_bytes()
    text = (first / "parts/TST-0001/part.step").read_text(encoding="utf-8")
    assert re.findall(r"\d{4}-\d\d-\d\dT", text) == ["1980-01-01T"]
    assert "Open CASCADE STEP translator" not in text
    for volatile in (str(tmp_path), os.uname().nodename, os.environ.get("USER", "-user-")):
        assert volatile not in text
        assert volatile not in (first / "parts/TST-0001/build.json").read_text(encoding="utf-8")


def test_kernels_produce_identical_json(tmp_path: Path) -> None:
    """Each kernel's suite builds the same box and holds the same record, apart from the kernel's own name and
    version: the expected record below is literal and the same in both suites (run through
    ``task kernel-test -- cadquery`` and ``build123d``)."""
    out, built = _build(tmp_path, {"TST-0001": _box()}, names={"TST-0001": "Base block"})

    record = _record(out, "TST-0001")
    step_bytes = (out / "parts/TST-0001/part.step").read_bytes()
    glb_bytes = (out / "parts/TST-0001/part.glb").read_bytes()
    kernel = record.pop("kernel")
    assert kernel["name"] == SUITE
    assert record == {
        "pn": "TST-0001",
        "outputs": [
            {
                "path": "parts/TST-0001.step",
                "sha256": hashlib.sha256(step_bytes).hexdigest(),
                "step_data_sha256": step.data_section_sha256(step_bytes),
            },
            {"path": "parts/TST-0001.glb", "sha256": hashlib.sha256(glb_bytes).hexdigest()},
        ],
        "metrics": {
            "volume_mm3": pytest.approx(6000.0, rel=1e-9),
            "solids": 1,
            "faces": 6,
            "bounds_mm": {
                "min": pytest.approx([-5.0, -10.0, -15.0], abs=1e-6),
                "max": pytest.approx([5.0, 10.0, 15.0], abs=1e-6),
            },
            "per_solid": [
                {
                    "bounds_mm": pytest.approx([-5.0, -10.0, -15.0, 5.0, 10.0, 15.0], abs=1e-6),
                    "pose": [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
                }
            ],
        },
        "readback": {"valid": True, "solids_match": True, "agreement": "agree"},
        "glb": {"faces": 6, "edges_node": 1},
        "warnings": [],
    }
    assert built.parts[0]["record"] == "parts/TST-0001/build.json"


def test_the_data_section_hash_in_the_record_hashes_the_lines_between_data_and_endsec(tmp_path: Path) -> None:
    out, _ = _build(tmp_path, {"TST-0001": _box()})

    lines = (out / "parts/TST-0001/part.step").read_bytes().split(b"\n")
    opened = lines.index(b"DATA;")
    closed = lines.index(b"ENDSEC;", opened)
    expected = hashlib.sha256(b"\n".join(lines[opened + 1 : closed]) + b"\n").hexdigest()
    assert _record(out, "TST-0001")["outputs"][0]["step_data_sha256"] == expected


def test_a_cold_build_with_one_worker_and_one_with_four_give_byte_identical_step_glb_files_and_records(
    tmp_path: Path,
) -> None:
    sources = {f"TST-000{index}": _box(10 + index, 20, 30) for index in range(1, 6)}
    one, _ = _build(tmp_path, sources, workers=1, label="one")
    four, built = _build(tmp_path, sources, workers=4, label="four")

    assert [each["pn"] for each in built.parts] == list(sources)
    for pn in sources:
        for name in ("part.step", "part.glb", "build.json"):
            assert (one / "parts" / pn / name).read_bytes() == (four / "parts" / pn / name).read_bytes(), (
                pn,
                name,
            )


def test_the_glb_holds_one_primitive_per_face_and_an_edge_layer_and_no_node_without_a_mesh(
    tmp_path: Path,
) -> None:
    """FR-023, IR-158: the face mesh has one primitive per B-rep face, in the order of the STEP read-back's faces,
    the edge layer has one LINES primitive per B-rep edge, and every node names a mesh that exists."""
    out, built = _build(tmp_path, {"TST-0001": _box()})

    document, binary = glb.unpack((out / "parts/TST-0001/part.glb").read_bytes())

    glb.check_nodes(document, len(binary))
    assert [(node["name"], "mesh" in node) for node in document["nodes"]] == [
        ("faces", True),
        ("edges", True),
    ]
    faces, edges = (document["meshes"][node["mesh"]] for node in document["nodes"])
    assert len(faces["primitives"]) == 6
    assert {primitive["mode"] for primitive in faces["primitives"]} == {4}
    assert len(edges["primitives"]) == 12
    assert {primitive["mode"] for primitive in edges["primitives"]} == {1}
    record = _record(out, "TST-0001")
    assert record["glb"] == {"faces": 6, "edges_node": 1}
    assert record["metrics"]["faces"] == len(faces["primitives"])
    assert built.parts[0]["status"] == "pass"


def test_a_curved_part_has_one_primitive_per_face_too(tmp_path: Path) -> None:
    cylinder = {
        "cadquery": "import cadquery as cq\n\nPARAMS = {}\n\n\ndef build(params):\n    return cq.Workplane('XY').cylinder(20, 8)\n",
        "build123d": "from build123d import Cylinder\n\nPARAMS = {}\n\n\ndef build(params):\n    return Cylinder(8, 20)\n",
    }[SUITE]

    out, _ = _build(tmp_path, {"TST-0001": cylinder})

    document, binary = glb.unpack((out / "parts/TST-0001/part.glb").read_bytes())
    glb.check_nodes(document, len(binary))
    assert [len(mesh["primitives"]) for mesh in document["meshes"]] == [3, 3]
    assert _record(out, "TST-0001")["glb"] == {"faces": 3, "edges_node": 1}


TEXT_PARTS = {
    "cadquery": (
        "import cadquery as cq\n\n\ndef build(params):\n"
        "    body = cq.Workplane('XY').box(20, 30, 3, centered=(True, True, False))\n"
        "    text = cq.Workplane('XY').workplane(offset=3).text(\n"
        "        params['text'], 8, -0.6, combine=False, fontPath=params['font_path']\n    )\n"
        "    return body.cut(text)\n"
    ),
    "build123d": (
        "from build123d import Align, Box, Pos, Text, extrude\n\n\ndef build(params):\n"
        "    body = Box(20, 30, 3, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "    text = Text(params['text'], 8, font_path=params['font_path'])\n"
        "    return body - extrude(Pos(0, 0, 3) * text, amount=-0.6)\n"
    ),
}
TEXT_VOLUME_MM3 = 1775.52
"""The volume of the text fixture's block after its lettering is cut: 1,800 mm3 less the 40.8 mm2 of the test font's
``LMP`` at 8 mm, 0.6 mm deep. Both kernels give it, to a millionth, and only from the test font: a system font's
lettering cuts another volume."""


def _text_run(
    tmp_path: Path, sources: str | dict[str, str], label: str, workers: int = 1
) -> tuple[Path, Result]:
    """Build the text part ``TXT-0001`` of ``sources``, or each part of it, with the parameter ``text`` and the
    test font pinned beneath the project root."""
    parts = {"TXT-0001": sources} if isinstance(sources, str) else sources
    base = tmp_path / label
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project / "fonts", scratch):
        folder.mkdir(parents=True)
    font = write_font(project / "fonts" / "font.ttf")
    pinned = {"path": str(font), "sha256": hashlib.sha256(font.read_bytes()).hexdigest()}
    with provider(project, scratch) as host:
        requests = [
            {**_part(project, out, pn, text), "parameters": {"text": "LMP"}} for pn, text in parts.items()
        ]
        built = host.build(out, requests, workers=workers, font=pinned)
    return out, built


def test_text_fixtures_build_identically_in_both_kernels(tmp_path: Path) -> None:
    """The block with lettering cut into its top builds from the pinned font in each kernel to the same volume, and
    builds again to the same STEP and GLB bytes, in another folder with another worker count."""
    first, built = _text_run(tmp_path, TEXT_PARTS[SUITE], "first")
    second, _ = _text_run(tmp_path, TEXT_PARTS[SUITE], "second", workers=2)

    assert built.parts[0]["status"] == "pass", built.parts[0]
    record = _record(first, "TXT-0001")
    assert record["metrics"]["volume_mm3"] == pytest.approx(TEXT_VOLUME_MM3, abs=1e-6)
    assert record["metrics"]["solids"] == 1
    assert record["readback"] == {"valid": True, "solids_match": True, "agreement": "agree"}
    for name in ("part.step", "part.glb", "build.json"):
        assert (first / "parts/TXT-0001" / name).read_bytes() == (
            second / "parts/TXT-0001" / name
        ).read_bytes()


def test_a_font_bearing_build_with_one_worker_and_one_with_four_give_byte_identical_records(
    tmp_path: Path,
) -> None:
    """Each part reports the font path its ``params`` hold, which the record keeps: the path is relative to the part's
    scratch folder, so two fresh output roots and two worker counts give the same bytes."""
    reporting = TEXT_PARTS[SUITE].replace(
        "def build(params):\n", "def build(params):\n    report(font=params['font_path'])\n", 1
    )
    reporting = "from benchhand_sdk.report import report\n" + reporting
    sources = {f"TXT-000{index}": reporting for index in range(1, 5)}

    one, _ = _text_run(tmp_path, sources, "one", workers=1)
    four, built = _text_run(tmp_path, sources, "four", workers=4)

    assert [each["status"] for each in built.parts] == ["pass"] * 4, built.parts
    for pn in sources:
        record = (one / "parts" / pn / "build.json").read_bytes()
        assert json.loads(record)["report"] == {"font": "../request/font.ttf"}
        for name in ("part.step", "part.glb", "build.json"):
            assert (one / "parts" / pn / name).read_bytes() == (four / "parts" / pn / name).read_bytes(), (
                pn,
                name,
            )


TEXT_WITHOUT_A_FONT_PATH = {
    "cadquery": "cq.Workplane('XY').workplane(offset=3).text('LMP', 8, -0.6)",
    "build123d": "Text('LMP', 8)",
}


def test_runner_refuses_text_without_font_path(tmp_path: Path) -> None:
    source = (
        TEXT_PARTS[SUITE]
        .replace("    return", f"    unused = {TEXT_WITHOUT_A_FONT_PATH[SUITE]}\n    return", 1)
        .replace("params['font_path']", "'font.ttf'")
    )

    out, built = _text_run(tmp_path, source, "refused")

    failed = built.parts[0]
    assert failed["status"] == "fail"
    assert failed["error"]["code"] == "kernel.font_refused"
    line = next(number for number, text in enumerate(source.splitlines(), start=1) if "unused = " in text)
    assert (
        failed["error"]["message"]
        == f"FontError: model.py:{line}: text() must pass an explicit font file path"
    )
    assert failed["error"]["file"] == "parts/TXT-0001/model.py"
    assert sorted(path.name for path in (out / "parts" / "TXT-0001").iterdir()) == []


@pytest.mark.skipif(
    SUITE != "cadquery",
    reason="build123d's check runs on the file it resolved, which a change of directory can't make equal",
)
def test_a_cadquery_hook_that_changes_directory_never_draws_with_the_system_font(tmp_path: Path) -> None:
    """``params['font_path']`` is relative to the part's scratch folder. A hook that enters a subfolder and passes it
    unchanged names a file that isn't there, and CadQuery would draw with a system font: the check compares against
    the copy as it resolved before the hook ran, so the part fails or draws with the verified copy."""
    moving = TEXT_PARTS[SUITE].replace(
        "def build(params):\n",
        "def build(params):\n    os.makedirs('sub', exist_ok=True)\n    os.chdir('sub')\n",
        1,
    )

    out, built = _text_run(tmp_path, "import os\n" + moving, "moving")

    result = built.parts[0]
    if result["status"] == "pass":
        assert _record(out, "TXT-0001")["metrics"]["volume_mm3"] == pytest.approx(TEXT_VOLUME_MM3, abs=1e-6)
    else:
        assert (result["status"], result["error"]["code"]) == ("fail", "kernel.font_unusable"), result
        assert result["error"]["message"].startswith("FontError: Compound.makeText uses the font file '../")


@pytest.mark.skipif(
    SUITE != "cadquery",
    reason="build123d's check runs on the file it resolved, which a change of directory can't make equal",
)
def test_a_cadquery_hook_that_rebases_the_font_path_through_a_missing_folder_is_font_unusable(
    tmp_path: Path,
) -> None:
    """After a change of directory, ``../missing/../<font_path>`` collapses to the copy in a non-strict ``realpath``
    but names no file CadQuery can open, so it would draw with a system font: the path is resolved strictly and
    the part fails with the latched ``kernel.font_unusable``."""
    moving = (
        TEXT_PARTS[SUITE]
        .replace(
            "def build(params):\n",
            "def build(params):\n    os.makedirs('sub', exist_ok=True)\n    os.chdir('sub')\n",
            1,
        )
        .replace("fontPath=params['font_path']", "fontPath='../missing/../' + params['font_path']")
    )

    out, built = _text_run(tmp_path, "import os\n" + moving, "rebased")

    result = built.parts[0]
    assert (result["status"], result["error"]["code"]) == ("fail", "kernel.font_unusable"), result
    assert result["error"]["message"].startswith(
        "FontError: Compound.makeText uses the font file '../missing/../"
    )
    assert sorted(path.name for path in (out / "parts" / "TXT-0001").iterdir()) == []


CAUGHT_TEXT = {
    "cadquery": (
        "import cadquery as cq\n\nPARAMS = {}\n\n\ndef build(params):\n"
        "    try:\n"
        "        cq.Workplane('XY').text('LMP', 8, -0.6, fontPath='other.ttf')\n"
        "    except Exception:\n"
        "        pass\n"
        "    return cq.Workplane('XY').box(20, 30, 3)\n"
    ),
    "build123d": (
        "from build123d import Box, Text\n\nPARAMS = {}\n\n\ndef build(params):\n"
        "    try:\n"
        "        Text('LMP', 8, font_path='other.ttf')\n"
        "    except Exception:\n"
        "        pass\n"
        "    return Box(20, 30, 3)\n"
    ),
}


def test_a_hook_that_catches_the_font_refusal_and_returns_a_plain_solid_still_fails(tmp_path: Path) -> None:
    """Naming another font fails the build: the first refusal is kept and fails the part when the hook returns,
    with the line of the text call, even though the hook caught it and gave a valid solid."""
    source = CAUGHT_TEXT[SUITE]

    out, built = _text_run(tmp_path, source, "caught")

    failed = built.parts[0]
    assert (failed["status"], failed["error"]["code"]) == ("fail", "kernel.font_unusable"), failed
    assert failed["error"]["message"].endswith(
        "not params['font_path'], the verified copy of the pinned font"
    )
    assert failed["error"]["line"] == source.splitlines().index("    try:") + 2
    assert sorted(path.name for path in (out / "parts" / "TXT-0001").iterdir()) == []


@pytest.mark.parametrize("kernel", adapters.KERNELS)
def test_runner_accepts_explicit_cadquery_and_build123d_font_paths(tmp_path: Path, kernel: str) -> None:
    calls = {
        "cadquery": 'cq.Workplane("XY").text("LMP", 8, -0.6, fontPath="font.ttf")',
        "build123d": 'bd.Text("LMP", 8, font_path="font.ttf")',
    }
    model = tmp_path / "model.py"
    model.write_text(f"PARAMS = {{}}\nSHAPE = {calls[kernel]}\n", encoding="utf-8")

    fonts.refuse_without_font_path(model, pinned=True)


def test_a_deliberate_fillet_failure_fails_that_part_alone_and_names_the_part_file_and_line(
    tmp_path: Path,
) -> None:
    out, built = _build(tmp_path, {"TST-0001": _box(), "TST-0002": FILLETS[SUITE], "TST-0003": _box(4, 5, 6)})

    assert [(each["pn"], each["status"]) for each in built.parts] == [
        ("TST-0001", "pass"),
        ("TST-0002", "fail"),
        ("TST-0003", "pass"),
    ]
    failed = built.parts[1]
    assert (failed["error"]["file"], failed["error"]["line"]) == ("parts/TST-0002/model.py", FILLET_LINE)
    assert failed["error"]["code"] == "kernel.model_failed"
    assert failed["error"]["message"]
    assert "record" not in failed
    assert built.result["coverage"] == {"status": "fail", "reason": "1 of 3 parts failed: TST-0002"}
    assert sorted(path.name for path in (out / "parts" / "TST-0002").iterdir()) == []


@pytest.mark.parametrize("name", ["It's a 'part'; ok", "Bracket; \\ back", "Bracket é 日本"])
def test_a_part_name_with_quotes_and_semicolons_reads_back_unchanged_from_the_step(
    name: str, tmp_path: Path
) -> None:
    out, built = _build(tmp_path, {"TST-0001": _box()}, names={"TST-0001": name})

    assert built.parts[0]["status"] == "pass"
    assert step.read_step(out / "parts/TST-0001/part.step").name == name
    if "'" in name:
        assert "PRODUCT('It''s a ''part''; ok'" in (out / "parts/TST-0001/part.step").read_text(
            encoding="utf-8"
        )


def test_a_name_whose_step_escape_would_change_it_fails_the_part_instead_of_passing(tmp_path: Path) -> None:
    """OCCT's reader reads ``\\X2\\0041\\X0\\`` in a name as the letter A, so such a name can't reach a STEP
    unchanged: the part fails and says what it read back, rather than pass with another product name (FR-029)."""
    out, built = _build(tmp_path, {"TST-0001": _box()}, names={"TST-0001": "a\\X2\\0041\\X0\\b"})

    assert built.parts[0]["status"] == "fail"
    assert built.parts[0]["error"]["message"].endswith(
        "the product name reads back as 'aAb', not 'a\\\\X2\\\\0041\\\\X0\\\\b'"
    )
    assert not (out / "parts/TST-0001/part.step").exists()
    assert not (out / "parts/TST-0001/build.json").exists()


INVALID_READBACK = (
    "    import dataclasses\n"
    "    from benchhand_kernel import step\n"
    "    read = step.read_step\n"
    "    step.read_step = lambda path: dataclasses.replace(read(path), valid=False)\n"
)
"""Statements that make this worker's read-back say the shape is invalid: OCCT's reader heals each invalid solid
the kernels let a model build, so an invalid read-back can't be made from geometry. The worker is this build's
own, so no other test sees it."""


def _assert_step_invalid(out: Path, built: Result, message: str) -> None:
    failed = built.parts[0]
    assert failed["status"] == "fail"
    assert failed["error"]["code"] == "kernel.step_invalid"
    assert failed["error"]["file"] == "parts/TST-0001/model.py"
    assert failed["error"]["message"] == f"StepInvalid: {message}"
    assert "record" not in failed
    assert built.result["artifacts"] == []
    assert sorted(path.name for path in (out / "parts" / "TST-0001").iterdir()) == []


def test_an_invalid_made_part_blocks_the_version(
    tmp_path: Path,
) -> None:
    source = _box().replace("    return", INVALID_READBACK + "    return")

    out, built = _build(tmp_path, {"TST-0001": source})

    _assert_step_invalid(out, built, "the STEP file reads back as an invalid shape (BRepCheck)")


def test_a_part_whose_step_reads_back_with_other_solids_than_expected_fails_and_leaves_no_output(
    tmp_path: Path,
) -> None:
    base = tmp_path / "run"
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    with provider(project, scratch) as host:
        built = host.build(out, [_part(project, out, "TST-0001", _box(), expectedSolids=2)])

    _assert_step_invalid(out, built, "the STEP file reads back with 1 solid, not the 2 the request expects")


def test_no_file_appears_outside_out_dir_and_no_scratch_is_left(tmp_path: Path) -> None:
    writes = _box().replace("    return", "    open('stray.txt', 'w').write('x')\n    return")
    base = tmp_path / "run"
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    with provider(project, scratch) as host:
        parts = [_part(project, out, "TST-0001", writes)]
        before = {path for path in base.rglob("*") if scratch not in path.parents}
        built = host.build(out, parts)
        after = {path for path in base.rglob("*") if scratch not in path.parents}

    assert built.parts[0]["status"] == "pass"
    created = sorted(path.relative_to(base).as_posix() for path in after - before)
    assert created == [
        "out/parts/TST-0001/build.json",
        "out/parts/TST-0001/part.glb",
        "out/parts/TST-0001/part.step",
    ]
    assert [each["role"] for each in built.result["artifacts"]] == ["step", "glb", "part-build"]
    assert [Path(each["path"]).relative_to(out).as_posix() for each in built.result["artifacts"]] == [
        "parts/TST-0001/part.step",
        "parts/TST-0001/part.glb",
        "parts/TST-0001/build.json",
    ]


def test_a_part_of_the_other_kernel_fails_alone_and_none_of_it_runs(tmp_path: Path) -> None:
    base = tmp_path / "run"
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    with provider(project, scratch) as host:
        parts = [
            _part(project, out, "TST-0001", _box()),
            _part(project, out, "TST-0002", "raise SystemExit('it ran')\n", kernel=OTHER),
        ]
        built = host.build(out, parts)

    assert [(each["pn"], each["status"]) for each in built.parts] == [
        ("TST-0001", "pass"),
        ("TST-0002", "fail"),
    ]
    assert built.parts[1]["error"] == {
        "code": "kernel.kernel_mismatch",
        "message": f"{MANIFEST['name']} builds {SUITE} and not TST-0002 ({OTHER})",
    }
