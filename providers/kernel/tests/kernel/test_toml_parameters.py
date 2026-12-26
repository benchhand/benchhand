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
import sys
from pathlib import Path
from typing import Any

import pygit2
import pytest
from _font import font_bytes
from benchhand_contracts.models.provider.protocol_schema import KernelName
from benchhand_core.kernel.keys import Runtime
from benchhand_core.kernel.part_cache import CachedOutput, Hit, KernelResult, Miss, PartCache, lookup, store
from benchhand_core.kernel.part_key import KeyInputs, key_document, part_key
from benchhand_core.kernel.part_plan import StagedFile, part_stages
from benchhand_core.project.store import Store, find_store
from benchhand_core.providers import HookRequest, ProviderFailure, call_hook, start_provider
from benchhand_core.providers.manifests import load_manifest
from benchhand_kernel import adapters
from provider_driver import Result, provider
from repo_support import CHECKOUT

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)

MANIFESTS = CHECKOUT / "providers" / "kernel" / "manifests"
LAMP_FDM = CHECKOUT / "tests" / "fixtures" / "lamp-fdm"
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


def _project(
    tmp_path: Path, part_toml: str, model: str, files: dict[str, bytes] | None = None, name: str = "source"
) -> Path:
    """A one-part project, ``BOX-0001``, in ``tmp_path/name``, with ``part_toml``'s fields, the model ``model`` and
    the ``files`` ``[build.inputs]`` names, each by its file name's stem."""
    source = tmp_path / name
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


def _saved(source: Path) -> dict[str, str]:
    """The sha256 of each file below ``source``, by its path, as a version's manifest lists its source."""
    return {
        path.relative_to(source).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(source.rglob("*"))
        if path.is_file()
    }


HELPED = (
    "import sys\n"
    "from pathlib import Path\n\n"
    "sys.path.insert(0, str(Path(__file__).resolve().parents[2]))\n"
    "from lib.width import WIDTH  # noqa: E402\n\n\n"
    "def build(params):\n"
    "    return {box}\n"
)


@pytest.mark.parametrize("edited", [False, True], ids=["as saved", "a helper edited after planning"])
def test_a_model_imports_its_lib_helper_from_the_verified_copy_of_the_saved_bytes(
    tmp_path: Path, *, edited: bool
) -> None:
    """Bead bhn-zr467: a request with ``sources`` is built from verified copies of the model and ``lib/``, so the
    model's import of ``lib/width.py`` through ``__file__`` gives the saved 7 mm; a helper edited after the request
    was planned fails the part with ``kernel.source_changed`` before the model runs."""
    box = {"cadquery": "cq.Workplane('XY').box(WIDTH, 10, 10)", "build123d": "bd.Box(WIDTH, 10, 10)"}[SUITE]
    source = _project(tmp_path, "", HELPED.format(box=box), {"lib/width.py": b"WIDTH = 7.0\n"})
    out = tmp_path / "run" / "out"
    stages = part_stages(source, {}, out, saved=_saved(source))
    stage = stages.stages[KernelName(SUITE)].model_dump(mode="json", by_alias=True, exclude_none=True)
    assert set(stage["parts"][0]["sources"]["files"]) == {"parts/BOX-0001/model.py", "lib/width.py"}
    if edited:
        (source / "lib" / "width.py").write_text("WIDTH = 9.0\n")

    with provider(source, tmp_path / "run") as host:
        result = host.build(out, stage["parts"])

    (part,) = result.parts
    if edited:
        assert (part["status"], part["error"]["code"]) == ("fail", "kernel.source_changed"), part
    else:
        assert part["status"] == "pass", part
        assert _record(tmp_path / "run", "BOX-0001")["metrics"]["volume_mm3"] == pytest.approx(
            700.0, abs=1e-6
        )


SIBLING = (
    "import sys\n"
    "from pathlib import Path\n\n"
    "sys.path.insert(0, str(Path(__file__).resolve().parent))\n"
    "from dimensions import WIDTH  # noqa: E402\n\n\n"
    "def build(params):\n"
    "    return {box}\n"
)


def test_two_parts_in_one_worker_each_import_their_own_same_named_sibling_helper(tmp_path: Path) -> None:
    """Bead bhn-zr467 (PR #1387 review, P0): two parts built one after the other in one pooled worker each put their
    own folder first on ``sys.path`` and import their own ``dimensions.py``, 7 and 9 mm wide. The worker restores
    ``sys.path`` and drops the first part's project modules after it, so the second gets its own helper: 700 and
    900 mm³, not 700 twice."""
    box = {"cadquery": "cq.Workplane('XY').box(WIDTH, 10, 10)", "build123d": "bd.Box(WIDTH, 10, 10)"}[SUITE]
    source = _project(tmp_path, "", SIBLING.format(box=box))
    shutil.copytree(source / "parts" / "BOX-0001", source / "parts" / "BOX-0002")
    (source / "parts" / "BOX-0001" / "dimensions.py").write_text("WIDTH = 7.0\n")
    (source / "parts" / "BOX-0002" / "dimensions.py").write_text("WIDTH = 9.0\n")
    out = tmp_path / "run" / "out"
    stages = part_stages(source, {}, out, saved=_saved(source))
    stage = stages.stages[KernelName(SUITE)].model_dump(mode="json", by_alias=True, exclude_none=True)
    assert [part["pn"] for part in stage["parts"]] == ["BOX-0001", "BOX-0002"]

    with provider(source, tmp_path / "run") as host:
        result = host.build(out, stage["parts"], workers=1)

    assert [part["status"] for part in result.parts] == ["pass", "pass"], result.parts
    volumes = [_record(tmp_path / "run", pn)["metrics"]["volume_mm3"] for pn in ("BOX-0001", "BOX-0002")]
    assert volumes == [pytest.approx(700.0, abs=1e-6), pytest.approx(900.0, abs=1e-6)]


def test_a_model_built_from_its_verified_copy_still_names_its_own_file_and_line_when_it_raises(
    tmp_path: Path,
) -> None:
    """FR-003 under bead bhn-zr467: the model runs from its copy below the part's scratch folder, and its error still
    names the staged model file, relative to the project root, and the line that raised."""
    source = _project(tmp_path, "", "def build(params):\n    raise ValueError('no shape')\n")
    out = tmp_path / "run" / "out"
    stages = part_stages(source, {}, out, saved=_saved(source))
    stage = stages.stages[KernelName(SUITE)].model_dump(mode="json", by_alias=True, exclude_none=True)
    raising = 1 + (source / "parts/BOX-0001/model.py").read_text().splitlines().index(
        "    raise ValueError('no shape')"
    )

    with provider(source, tmp_path / "run") as host:
        result = host.build(out, stage["parts"])

    (part,) = result.parts
    assert part["status"] == "fail", part
    assert "ValueError: no shape" in part["error"]["message"]
    assert (part["error"]["file"], part["error"]["line"]) == ("parts/BOX-0001/model.py", raising), part[
        "error"
    ]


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


WIDE = {"cadquery": "cq.Workplane('XY').box(width, 10, 10)", "build123d": "bd.Box(width, 10, 10)"}[SUITE]
PROFILE_MODEL = (
    "def build(params):\n"
    "    with open(params['profile'], 'rb') as stream:\n"
    "        width = float(len(stream.read()))\n"
    f"    return {WIDE}\n"
)
"""A box whose width in mm is the byte count of its bound ``profile``."""


def _outputs(scratch: Path, pn: str) -> list[str]:
    folder = scratch / "out" / "parts" / pn
    return sorted(each.name for each in folder.iterdir()) if folder.is_dir() else []


def test_the_provider_builds_no_part_from_another_jobs_bound_input(tmp_path: Path) -> None:
    """Two jobs bind the same input name to other bytes. The provider, sent B's ref with A as its project root,
    builds no part from it, though its digest matches B's bytes; A's own ref builds A's box. The planner's own
    refusal of that ref is ``tests/project/test_job.py::test_a_part_cannot_consume_another_jobs_bound_input``."""
    binding = '\n[inputs]\nprofile = "profile"\n'
    own = _project(tmp_path, binding, PROFILE_MODEL, {"lib/profile.dat": b"x" * 7}, name="a")
    other = _project(tmp_path, binding, PROFILE_MODEL, {"lib/profile.dat": b"y" * 11}, name="b")
    mine, theirs = _staged(own, ["lib/profile.dat"]), _staged(other, ["lib/profile.dat"])

    stage = part_stages(own, mine, tmp_path / "run" / "out").stages[KernelName(SUITE)]
    (request,) = stage.model_dump(mode="json", by_alias=True, exclude_none=True)["parts"]
    assert request["inputs"]["profile"]["sha256"] == mine["profile"].sha256
    mixed = {
        **request,
        "inputs": {"profile": {"path": str(theirs["profile"].path), "sha256": theirs["profile"].sha256}},
    }
    with provider(own, tmp_path / "run") as host:
        refused = host.build(tmp_path / "run" / "out", [mixed])
        left = _outputs(tmp_path / "run", "BOX-0001")
        built = host.build(tmp_path / "run" / "out", [request])

    assert (refused.parts[0]["status"], refused.parts[0]["error"]["code"]) == (
        "fail",
        "kernel.input_outside_project",
    )
    assert left == []
    assert built.parts[0]["status"] == "pass", built.parts
    assert _record(tmp_path / "run", "BOX-0001")["metrics"]["volume_mm3"] == pytest.approx(700.0, abs=1e-6)


def test_a_missing_parameter_read_through_get_fails_the_part(tmp_path: Path) -> None:
    """``params.get(name, default)`` of a name TOML lacks is a read of a missing parameter: the model never supplies
    its own default."""
    model = f"def build(params):\n    width = params.get('width', 10)\n    return {WIDE}\n"
    missing = _project(tmp_path, "", model, name="missing")
    given = _project(tmp_path, "\n[parameters]\nwidth = 12.0\n", model, name="given")

    (failed,) = _build(missing, tmp_path / "missing-run")
    (passed,) = _build(given, tmp_path / "given-run")

    (part,) = failed.parts
    assert (part["status"], part["error"]["code"]) == ("fail", "parameters.missing")
    assert "'width'" in part["error"]["message"]
    assert _outputs(tmp_path / "missing-run", "BOX-0001") == []
    assert passed.parts[0]["status"] == "pass", passed.parts
    assert _record(tmp_path / "given-run", "BOX-0001")["metrics"]["volume_mm3"] == pytest.approx(
        1200.0, abs=1e-6
    )


def test_an_integer_parameter_reaches_the_model_as_an_int(tmp_path: Path) -> None:
    """A TOML integer is an ``int`` in ``params``, so a model can count with it, as lamp-fdm's LMP-0004 counts its
    ``grip_flutes = 20`` with ``range()`` (bead bhn-ni4ib.43): as ``20.0`` the part failed with
    ``kernel.model_failed``."""
    model = (
        "def build(params):\n"
        "    assert type(params['flutes']) is int, repr(params['flutes'])\n"
        "    width = float(len(range(params['flutes'])))\n"
        f"    return {WIDE}\n"
    )
    source = _project(tmp_path, "\n[parameters]\nflutes = 20\n", model)

    (result,) = _build(source, tmp_path / "run")

    assert result.parts[0]["status"] == "pass", result.parts
    assert _record(tmp_path / "run", "BOX-0001")["metrics"]["volume_mm3"] == pytest.approx(2000.0, abs=1e-6)


def test_a_float_parameter_with_no_fraction_reaches_the_model_as_a_float(tmp_path: Path) -> None:
    """``width = 12.0`` is a TOML float, and stays one in ``params``: only an integer becomes an ``int``."""
    model = (
        "def build(params):\n"
        "    width = params['width']\n"
        "    assert type(width) is float, repr(width)\n"
        f"    return {WIDE}\n"
    )
    source = _project(tmp_path, "\n[parameters]\nwidth = 12.0\n", model)

    (result,) = _build(source, tmp_path / "run")

    assert result.parts[0]["status"] == "pass", result.parts
    assert _record(tmp_path / "run", "BOX-0001")["metrics"]["volume_mm3"] == pytest.approx(1200.0, abs=1e-6)


def test_the_real_host_sends_an_integer_parameter_to_the_shipped_provider_which_builds_with_an_int(
    tmp_path: Path,
) -> None:
    """The real host starts the provider from its shipped manifest. The provider lists ``integer-parameters``, so
    the host sends ``n = 20`` as an integer, and the model builds its 20 mm box; a provider that read ``20.0``
    would build a 10 mm one, and a host that found no such feature would send nothing (bead bhn-ni4ib.43)."""
    model = f"def build(params):\n    width = 20.0 if type(params['n']) is int else 10.0\n    return {WIDE}\n"
    source = _project(tmp_path, "\n[parameters]\nn = 20\n", model)
    out = tmp_path / "run" / "out"
    (stage,) = part_stages(source, {}, out).stages.values()
    manifest = load_manifest(MANIFESTS / f"kernel-{SUITE}.toml")
    connection = start_provider(manifest, [sys.executable, "-m", "benchhand_kernel"], project_root=source)
    assert not isinstance(connection, ProviderFailure), connection
    try:
        assert "integer-parameters" in connection.negotiated.features
        value = stage.model_dump(mode="json", by_alias=True, exclude_none=True)
        params = {"projectRoot": str(source), "outDir": str(out), "input": value}
        outcome = call_hook([connection], HookRequest("kernel", "build", params)).result(timeout=300)
    finally:
        connection.close()

    assert outcome.failure is None, outcome.failure
    assert outcome.result is not None
    assert [part["status"] for part in outcome.result["output"]["parts"]] == ["pass"], outcome.result
    assert _record(tmp_path / "run", "BOX-0001")["metrics"]["volume_mm3"] == pytest.approx(2000.0, abs=1e-6)


FACE_HOOK = (
    "\n\ndef drawing_features(params, shape):\n"
    "    face = {'support_type': 'plane', 'point_mm': (-5, 0, 0), 'normal': [-1, 0, 0]}\n"
    "    return {'left_end': {'kind': 'plane_face', 'frame': 'assembly_zero', 'patches': [face]}}\n"
)
BAD_HOOK = "\n\ndef drawing_features(params, shape):\n    return {'left_end': {'kind': 'no_such_kind'}}\n"


def test_a_planned_part_runs_and_validates_its_drawing_features_hook(tmp_path: Path) -> None:
    """The planner's request names the part's features file, so the kernel runs the model's hook: a good one
    writes the ``features`` artifact, and a bad one fails the part with ``kernel.features_invalid``."""
    block = f"def build(params):\n    return {BLOCK}\n"
    good = _project(tmp_path, "", block + FACE_HOOK, name="good")
    bad = _project(tmp_path, "", block + BAD_HOOK, name="bad")

    (written,) = _build(good, tmp_path / "good-run")
    (refused,) = _build(bad, tmp_path / "bad-run")

    assert written.parts[0]["status"] == "pass", written.parts
    assert "features" in [each["role"] for each in written.result["artifacts"]]
    features = json.loads(
        (tmp_path / "good-run" / "out" / "parts" / "BOX-0001" / "features.json").read_bytes()
    )
    assert list(features["parts"]["BOX-0001"]["features"]) == ["left_end"]
    (part,) = refused.parts
    assert (part["status"], part["error"]["code"]) == ("fail", "kernel.features_invalid")
    assert _outputs(tmp_path / "bad-run", "BOX-0001") == []


def test_enabling_drawing_features_cannot_hit_a_features_disabled_entry(tmp_path: Path) -> None:
    """A part whose ``drawing_features`` hook is invalid builds when its request names no features file, and that
    result is stored. The planner's request, which names it, misses that entry, and its fresh build fails the part
    with ``kernel.features_invalid``: the stored result never stands in for a check it skipped."""
    source = _project(tmp_path, "", f"def build(params):\n    return {BLOCK}\n" + BAD_HOOK)
    out = tmp_path / "run" / "out"
    (stage,) = part_stages(source, {}, out).stages.values()
    (on,) = stage.parts
    off = on.model_copy(update={"outputs": on.outputs.model_copy(update={"features": None})})
    given = KeyInputs(
        runtime=Runtime(f"kernel-{SUITE}", "c" * 64),
        benchhand_version="0.9.0",
        plugin=None,
        planned=(),
        solver=None,
        sheet=None,
        exporter=None,
    )
    stored = key_document(source, off, given)
    wanted = key_document(source, on, given)
    assert stored is not None
    assert wanted is not None
    pygit2.init_repository(str(tmp_path / "repo"))
    found = find_store(tmp_path / "repo")
    assert isinstance(found, Store)
    cache = PartCache.of(found, "01JH0000000000000000000000")

    with provider(source, tmp_path / "scratch") as host:
        built = host.build(out, [off.model_dump(mode="json", by_alias=True, exclude_none=True)])
        assert built.parts[0]["status"] == "pass", built.parts
        outputs = [
            CachedOutput(role, Path(path).name, Path(path).read_bytes())
            for role, path in (("step", off.outputs.step), ("glb", off.outputs.glb))
        ]
        store(
            cache,
            KernelResult(
                stored,
                outputs,
                b"{}",
                True,
                True,
                "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
                "01JH0000000000000000000001",
            ),
        )
        assert isinstance(lookup(cache, stored), Hit)
        assert lookup(cache, wanted) == Miss()
        fresh = host.build(tmp_path / "again" / "out", [_moved(on, out, tmp_path / "again" / "out")])

    (part,) = fresh.parts
    assert (part["status"], part["error"]["code"]) == ("fail", "kernel.features_invalid")


def test_the_same_part_with_80_and_80_point_0_has_two_keys_and_neither_hits_the_others_entry(
    tmp_path: Path,
) -> None:
    """``n = 80`` and ``n = 80.0`` are two parts to a model: ``range(n)`` takes the first and refuses the second.
    The request keeps the integer an integer, so the key tells them apart, and an entry stored for one is a miss
    for the other (bead bhn-ni4ib.45)."""
    model = f"def build(params):\n    return {BLOCK}\n"
    given = KeyInputs(
        runtime=Runtime(f"kernel-{SUITE}", "c" * 64),
        benchhand_version="0.9.0",
        plugin=None,
        planned=(),
        solver=None,
        sheet=None,
        exporter=None,
    )
    documents = {}
    for label, text in (("integer", "80"), ("float", "80.0")):
        source = _project(tmp_path, f"\n[parameters]\nn = {text}\n", model, name=label)
        (stage,) = part_stages(source, {}, tmp_path / label / "out").stages.values()
        (request,) = stage.parts
        documents[label] = key_document(source, request, given)
    integer, floating = documents["integer"], documents["float"]
    assert integer is not None
    assert floating is not None
    assert part_key(integer) != part_key(floating)

    for index, (stored, other) in enumerate(((integer, floating), (floating, integer))):
        pygit2.init_repository(str(tmp_path / f"repo{index}"))
        found = find_store(tmp_path / f"repo{index}")
        assert isinstance(found, Store)
        cache = PartCache.of(found, "01JH0000000000000000000000")
        result = KernelResult(
            stored,
            [CachedOutput(role, f"part.{role}", b"x") for role in stored.outputs],
            b"{}",
            True,
            True,
            "4b825dc642cb6eb9a060e54bf8d69288fbee4904",
            f"01JH000000000000000000000{index}",
        )
        store(cache, result)
        assert isinstance(lookup(cache, stored), Hit)
        assert lookup(cache, other) == Miss()


def _moved(request: Any, old: Path, new: Path) -> dict[str, Any]:
    """``request``'s value with its outputs moved from ``old`` to ``new``, each folder made."""
    value = request.model_dump(mode="json", by_alias=True, exclude_none=True)
    value["outputs"] = {
        name: str(new / Path(path).relative_to(old)) for name, path in value["outputs"].items()
    }
    for path in value["outputs"].values():
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    return value


def test_the_unused_parameter_warning_keeps_its_room_past_the_warning_bound(tmp_path: Path) -> None:
    """A model that records as many warnings as a record holds still gets its ``parameters.unused``."""
    model = (
        "from benchhand_sdk import warnings\n\n\n"
        "def build(params):\n"
        "    warnings.record([f'the model warns {index}' for index in range(64)])\n"
        f"    return {BLOCK}\n"
    )
    source = _project(tmp_path, "\n[parameters]\nleftover = 3.0\n", model)

    (result,) = _build(source, tmp_path / "run")

    assert result.parts[0]["status"] == "pass", result.parts
    warned = _record(tmp_path / "run", "BOX-0001")["warnings"]
    assert len(warned) == 64
    assert warned[-1] == "parameters.unused: no hook read leftover"


SIZED_BY_TEXT = {
    "cadquery": (
        "def build(params):\n"
        "    text = cq.Compound.makeText('LMP', 8.0, 1.0, fontPath=params['font_path'])\n"
        "    return cq.Workplane('XY').box(text.BoundingBox().xlen, 10, 10)\n"
    ),
    "build123d": (
        "def build(params):\n"
        "    text = bd.Compound.make_text('LMP', 8.0, font_path=params['font_path'])\n"
        "    return bd.Box(text.bounding_box().size.X, 10, 10)\n"
    ),
}[SUITE]
"""A box sized by the bounds of text drawn with the kernel's own text call, which the source scan for ``text`` and
``Text`` doesn't see, so only the runtime binding of ``benchhand_kernel.fonts.bound`` checks its font."""


def _stage_of(source: Path, staged: dict[str, StagedFile], out: Path) -> dict[str, Any]:
    stages = part_stages(source, staged, out)
    assert stages.findings == (), stages.findings
    return stages.stages[KernelName(SUITE)].model_dump(mode="json", by_alias=True, exclude_none=True)


def test_make_text_cannot_use_font_path_from_parameters(tmp_path: Path) -> None:
    """A font path in ``[parameters]`` is never a pinned font, even for a text call the source scan misses: the
    part fails with ``kernel.font_refused``, coverage fails and nothing is listed or left. The same model with the
    font bound in ``[inputs]`` builds."""
    font = {"fonts/engraving.ttf": font_bytes()}
    path = tmp_path / "unpinned" / "fonts" / "engraving.ttf"
    unpinned = _project(
        tmp_path, f'\n[parameters]\nfont_path = "{path}"\n', SIZED_BY_TEXT, font, name="unpinned"
    )
    pinned = _project(tmp_path, '\n[inputs]\nfont_path = "engraving"\n', SIZED_BY_TEXT, font, name="pinned")
    assert path.is_file()
    results = {}
    for name, source, staged in (("unpinned", unpinned, {}), ("pinned", pinned, _staged(pinned, [*font]))):
        out = tmp_path / f"{name}-run" / "out"
        stage = _stage_of(source, staged, out)
        with provider(source, tmp_path / f"{name}-run") as host:
            results[name] = host.build(out, stage["parts"], font=stage.get("font"))

    refused, built = results["unpinned"], results["pinned"]
    (part,) = refused.parts
    assert (part["status"], part.get("error", {}).get("code")) == ("fail", "kernel.font_refused"), part
    assert refused.result["coverage"]["status"] == "fail"
    assert refused.result["artifacts"] == []
    assert _outputs(tmp_path / "unpinned-run", "BOX-0001") == []
    assert built.parts[0]["status"] == "pass", built.parts
    assert _record(tmp_path / "pinned-run", "BOX-0001")["metrics"]["volume_mm3"] > 0


def test_case_distinct_bindings_are_refused_before_either_is_copied(tmp_path: Path) -> None:
    """``Profile`` and ``profile`` bind two different ``profile.dat`` files: their verified copies would share one
    scratch folder on a case-insensitive file system, so both reads would see the second file's bytes. The part is
    refused with ``kernel.input_alias_conflict``, naming both, on every file system, and nothing is listed or left."""
    box = {
        "cadquery": "cq.Workplane('XY').box(sizes[0], sizes[1], 10)",
        "build123d": "bd.Box(sizes[0], sizes[1], 10)",
    }
    model = (
        "def build(params):\n"
        "    sizes = []\n"
        "    for name in ('Profile', 'profile'):\n"
        "        with open(params[name], 'rb') as stream:\n"
        "            sizes.append(float(len(stream.read())))\n"
        f"    return {box[SUITE]}\n"
    )
    source = _project(tmp_path, '\n[inputs]\nProfile = "short"\nprofile = "long"\n', model)
    files = {"short": ("short/profile.dat", b"x" * 7), "long": ("long/profile.dat", b"y" * 11)}
    for path, data in files.values():
        (source / path).parent.mkdir(parents=True)
        (source / path).write_bytes(data)
    settings = source / "benchhand.toml"
    named = "".join(f'{name} = "{path}"\n' for name, (path, _) in files.items())
    settings.write_text(settings.read_text(encoding="utf-8") + named, encoding="utf-8")
    staged = {
        name: StagedFile(source / path, hashlib.sha256(data).hexdigest())
        for name, (path, data) in files.items()
    }
    out = tmp_path / "run" / "out"
    stage = _stage_of(source, staged, out)
    assert sorted(stage["parts"][0]["inputs"]) == ["Profile", "profile"]

    with provider(source, tmp_path / "run") as host:
        result = host.build(out, stage["parts"])

    (part,) = result.parts
    assert (part["status"], part.get("error", {}).get("code")) == ("fail", "kernel.input_alias_conflict"), (
        part
    )
    assert "'Profile'" in part["error"]["message"] and "'profile'" in part["error"]["message"]
    assert result.result["coverage"]["status"] == "fail"
    assert result.result["artifacts"] == []
    assert _outputs(tmp_path / "run", "BOX-0001") == []
