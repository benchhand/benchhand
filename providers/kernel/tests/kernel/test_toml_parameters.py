# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part built from its TOML alone (design-v8.7 §2 Parameters, Input bindings and Manufactured state; M3.1, bead
bhn-ni4ib.1, K-8, C-22), driven over the protocol against the real provider and the real kernel.

The requests are the core's own (``benchhand_core.kernel.part_plan.part_stages``) over a copy of the source as a
job stages it, so what the kernel gets is exactly what a build of that version sends: the part's ``[parameters]``, its
``[inputs]`` bindings with their sha256, and its declared manufacturing state. The lamp's engraved base is a CadQuery
model, so its tests run in the CadQuery suite.

Each lamp test builds the engraved base, a few seconds each in the CadQuery suite, which CI's provider-conformance
job runs and a pull request's fast tier never does."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.provider.protocol_schema import KernelName
from benchhand_core.kernel.part_plan import StagedFile, part_stages
from benchhand_kernel import adapters
from provider_driver import Result, provider

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)

LAMP_FDM = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "lamp-fdm"
FONT = "assets/fonts/base-engraving.ttf"
BASE = "LMP-0001"
HEAD = {"cadquery": "import cadquery as cq\n", "build123d": "import build123d as bd\n"}[SUITE]
BLOCK = {"cadquery": "cq.Workplane('XY').box(10, 20, 30)", "build123d": "bd.Box(10, 20, 30)"}[SUITE]
PLATE = {"cadquery": "cq.Workplane('XY').box(60, 20, 5)", "build123d": "bd.Box(60, 20, 5)"}[SUITE]
FLAT = (
    'manufacture = { relationship = "different", state = "flat", reason = "elastic_bending", '
    "volume_rel_tolerance = 0.000001 }\n"
)
lamp_only = pytest.mark.skipif(SUITE != "cadquery", reason="the lamp's engraved base is a CadQuery model")


def _build(source: Path, scratch: Path, parts: set[str] | None = None) -> list[Result]:
    """Each stage of ``source``'s parts (or of ``parts``), built in one provider with ``source`` as its project
    root, as a job's dispatch roots it."""
    font = source / FONT
    inputs = (
        {"font": StagedFile(font, hashlib.sha256(font.read_bytes()).hexdigest())} if font.is_file() else {}
    )
    out = scratch / "out"
    stages = part_stages(source, inputs, out, parts=parts)
    assert stages.findings == (), stages.findings
    scratch.mkdir(parents=True, exist_ok=True)
    found: list[Result] = []
    with provider(source, scratch) as host:
        for kernel, stage in stages.stages.items():
            assert kernel == KernelName(SUITE)
            value = stage.model_dump(mode="json", by_alias=True, exclude_none=True)
            found.append(host.build(out, value["parts"], value["workers"], value.get("font")))
    return found


def _lamp(tmp_path: Path, name: str, old: str = "", new: str = "") -> Path:
    source = tmp_path / name
    shutil.copytree(LAMP_FDM, source)
    path = source / "parts" / BASE / "part.toml"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")
    return source


def _record(scratch: Path, pn: str) -> dict[str, Any]:
    return json.loads((scratch / "out" / "parts" / pn / "build.json").read_bytes())


@lamp_only
def test_the_engraved_base_builds_from_toml_alone_and_its_engraving_changes_its_geometry(
    tmp_path: Path,
) -> None:
    """The base's model reads ``params`` directly, with no ``PARAMS`` under them, so it builds only from what its
    part.toml holds; the font is its bound ``[inputs]`` entry."""
    built = [
        _build(_lamp(tmp_path, name, *change), tmp_path / f"{name}-run", {BASE})[0]
        for name, change in (("saved", ()), ("changed", ('engraving = "LMP"', 'engraving = "LMPX"')))
    ]

    assert [result.parts[0]["status"] for result in built] == ["pass", "pass"], [r.parts for r in built]
    saved, changed = (_record(tmp_path / f"{name}-run", BASE) for name in ("saved", "changed"))
    assert saved["outputs"][0]["sha256"] != changed["outputs"][0]["sha256"]
    assert changed["metrics"]["volume_mm3"] < saved["metrics"]["volume_mm3"]
    assert not [each for each in saved["warnings"] if each.startswith("parameters.unused")]


@lamp_only
def test_the_engraved_base_without_text_size_fails_with_parameters_missing(tmp_path: Path) -> None:
    """``parameters.missing`` shows that the fixture's hooks read ``params`` directly: a ``PARAMS`` default
    under them would have hidden the gap [K-8]."""
    source = _lamp(tmp_path, "source", "text_size = 8.0\n", "")

    (result,) = _build(source, tmp_path / "run", {BASE})

    (part,) = result.parts
    assert (part["status"], part["error"]["code"], part["error"]["file"]) == (
        "fail",
        "parameters.missing",
        "parts/LMP-0001/model.py",
    )
    assert "'text_size'" in part["error"]["message"]


def _strap(tmp_path: Path, declaration: str) -> Path:
    """A one-part project whose model builds a 10 by 20 by 30 mm block, and a 60 by 20 by 5 mm plate of the same
    volume through ``build_manufacture``, with ``declaration`` in its part.toml."""
    source = tmp_path / "source"
    folder = source / "parts" / "STR-0001"
    folder.mkdir(parents=True)
    (source / "benchhand.toml").write_text(f'[project]\ntitle = "Strap"\n\n[build]\nkernel = "{SUITE}"\n')
    (folder / "part.toml").write_text(
        f'title = "Strap"\nsupply = "make"\nprocess = "fdm"\nmodel = "model.py"\n{declaration}',
        encoding="utf-8",
    )
    (folder / "model.py").write_text(
        f"{HEAD}\n\ndef build(params):\n    return {BLOCK}\n\n\ndef build_manufacture(params):\n    return {PLATE}\n",
        encoding="utf-8",
    )
    return source


def test_a_declared_different_state_builds_both_states(tmp_path: Path) -> None:
    (result,) = _build(_strap(tmp_path, FLAT), tmp_path / "run")

    assert result.parts[0]["status"] == "pass", result.parts
    record = _record(tmp_path / "run", "STR-0001")
    assert [each["path"] for each in record["outputs"]] == [
        "parts/STR-0001.step",
        "parts/STR-0001.glb",
        "parts/STR-0001.manufacture.step",
    ]
    assert "manufacture-step" in [each["role"] for each in result.result["artifacts"]]


def test_a_build_manufacture_hook_without_a_declaration_is_manufacture_refused(tmp_path: Path) -> None:
    (result,) = _build(_strap(tmp_path, ""), tmp_path / "run")

    (part,) = result.parts
    assert (part["status"], part["error"]["code"]) == ("fail", "kernel.manufacture_refused")


def _project(tmp_path: Path, part_toml: str, model: str, files: dict[str, bytes] | None = None) -> Path:
    """A one-part project, ``BOX-0001``, with ``part_toml``'s fields, the model ``model`` and the ``files``
    ``[build.inputs]`` names, each by its file name's stem."""
    source = tmp_path / "source"
    folder = source / "parts" / "BOX-0001"
    folder.mkdir(parents=True)
    inputs = "".join(f'{Path(name).stem} = "{name}"\n' for name in files or {})
    (source / "benchhand.toml").write_text(
        f'[project]\ntitle = "Box"\n\n[build]\nkernel = "{SUITE}"\n\n[build.inputs]\n{inputs}',
        encoding="utf-8",
    )
    for name, data in (files or {}).items():
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_bytes(data)
    (folder / "part.toml").write_text(
        f'title = "Box"\nsupply = "make"\nprocess = "fdm"\nmodel = "model.py"\n{part_toml}', encoding="utf-8"
    )
    (folder / "model.py").write_text(f"{HEAD}\n\n{model}", encoding="utf-8")
    return source


def _staged(source: Path, names: list[str]) -> dict[str, StagedFile]:
    return {
        Path(name).stem: StagedFile(source / name, hashlib.sha256((source / name).read_bytes()).hexdigest())
        for name in names
    }


def test_a_bound_input_reaches_the_model_as_a_verified_copy_of_the_staged_bytes(tmp_path: Path) -> None:
    box = {"cadquery": "cq.Workplane('XY').box(width, 10, 10)", "build123d": "bd.Box(width, 10, 10)"}[SUITE]
    model = (
        "def build(params):\n"
        "    with open(params['profile'], 'rb') as stream:\n"
        "        width = float(len(stream.read()))\n"
        f"    assert params['profile'] != {str(tmp_path / 'source' / 'lib' / 'profile.dat')!r}\n"
        f"    return {box}\n"
    )
    source = _project(tmp_path, '\n[inputs]\nprofile = "profile"\n', model, {"lib/profile.dat": b"x" * 7})
    out = tmp_path / "run" / "out"
    stages = part_stages(source, _staged(source, ["lib/profile.dat"]), out)
    stage = stages.stages[KernelName(SUITE)].model_dump(mode="json", by_alias=True, exclude_none=True)

    with provider(source, tmp_path / "run") as host:
        result = host.build(out, stage["parts"])

    assert result.parts[0]["status"] == "pass", result.parts
    assert _record(tmp_path / "run", "BOX-0001")["metrics"]["volume_mm3"] == pytest.approx(700.0, abs=1e-6)


def test_a_parameter_no_hook_reads_is_a_parameters_unused_warning(tmp_path: Path) -> None:
    source = _project(
        tmp_path,
        "\n[parameters]\nwidth = 10.0\nleftover = 3.0\n",
        f"def build(params):\n    return {BLOCK.replace('10, 20', 'params["width"], 20')}\n",
    )

    (result,) = _build(source, tmp_path / "run")

    assert result.parts[0]["status"] == "pass", result.parts
    assert "parameters.unused: no hook read leftover" in _record(tmp_path / "run", "BOX-0001")["warnings"]


def test_a_part_that_binds_another_font_than_the_stage_pins_is_font_unusable(tmp_path: Path) -> None:
    source = _project(
        tmp_path, "", f"def build(params):\n    return {BLOCK}\n", {"fonts/a.ttf": b"a", "fonts/b.ttf": b"b"}
    )
    out = tmp_path / "run" / "out"
    staged = _staged(source, ["fonts/a.ttf", "fonts/b.ttf"])
    stage = (
        part_stages(source, {}, out)
        .stages[KernelName(SUITE)]
        .model_dump(mode="json", by_alias=True, exclude_none=True)
    )
    (part,) = stage["parts"]
    part["inputs"] = {"font_path": {"path": str(staged["b"].path), "sha256": staged["b"].sha256}}

    with provider(source, tmp_path / "run") as host:
        result = host.build(out, [part], font={"path": str(staged["a"].path), "sha256": staged["a"].sha256})

    (built,) = result.parts
    assert (built["status"], built["error"]["code"]) == ("fail", "kernel.font_unusable")
