# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The part key over a job's staged bytes (design-v8.7 §9 Part cache, §14 M3.9; bead bhn-ni4ib.39).

A saved ``lamp-fdm`` is materialised into a job directory by the real ``open_job``, each part's request comes from
``part_stages`` over that staged source, and the key reads the same staged bytes: the part's folder, ``lib/``, the
bound font, ``materials.toml`` and the version's machine snapshot. The kernel runtime is a ``Runtime`` as
``keys.runtime`` gives it from spec 010's accessor; ``test_keys.py`` covers that rule."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import shutil
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import KernelPartRequest
from benchhand_core.kernel.keys import Runtime
from benchhand_core.kernel.part_key import KeyInputs, key_document, part_key
from benchhand_core.kernel.part_plan import StagedFile, part_stages
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.project.job import Job, open_job
from benchhand_core.project.load import load_part
from project.save_support import World, saved, world

PART_KEY = "https://benchhand.dev/contracts/store/part-key.schema.json"
LAMP_PARTS = ("LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010")
RUNTIME = Runtime("kernel-cadquery", "c" * 64)
BENCHHAND = "0.9.0"
FONT = "assets/fonts/base-engraving.ttf"
SNAPSHOT = ".benchhand/version/machines/fdm.json"


@pytest.fixture(scope="module")
def staged(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The staged source of one saved lamp-fdm, as its job directory holds it."""
    lamp = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    version = saved(lamp.save("the lamp", version="0.1.0"))
    job = open_job(lamp.open(), version.version)
    assert isinstance(job, Job), job
    return job.source


def _inputs(source: Path) -> dict[str, StagedFile]:
    """The lamp's one ``[build.inputs]`` file as a job stages it: its path below ``source`` and its sha256."""
    font = source / FONT
    return {"font": StagedFile(font, hashlib.sha256(font.read_bytes()).hexdigest())}


def _request(source: Path, pn: str, inputs: Mapping[str, StagedFile] | None = None) -> KernelPartRequest:
    found = part_stages(
        source,
        _inputs(source) if inputs is None else inputs,
        source.parent / "out",
        parts=[pn],
        make_folders=False,
    )
    assert not found.findings, found.findings
    (stage,) = found.stages.values()
    (request,) = stage.parts
    return request


GIVEN = KeyInputs(RUNTIME, BENCHHAND, FdmPlugin())
"""The key's inputs besides the staged source; the FDM plugin goes only to an FDM part."""


def _key(
    source: Path,
    pn: str = "LMP-0001",
    given: KeyInputs = GIVEN,
    inputs: Mapping[str, StagedFile] | None = None,
) -> str:
    part = load_part(source, pn).model
    assert part is not None
    if part.process != "fdm":
        given = dataclasses.replace(given, plugin=None)
    document = key_document(source, _request(source, pn, inputs), given)
    assert document is not None
    return part_key(document)


def _copy(staged: Path, into: Path) -> Path:
    source = into / "source"
    shutil.copytree(staged, source)
    return source


def _edit(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new, 1))


def _machine_field(source: Path) -> None:
    path = source / SNAPSHOT
    snapshot = json.loads(path.read_bytes())
    snapshot["machine"]["build_volume_mm"][0] += 1
    path.write_bytes(canonical_json(snapshot))


PART_TOML = "parts/LMP-0001/part.toml"
SOURCE_CHANGES: dict[str, Callable[[Path], object]] = {
    "a byte of model.py": lambda s: (s / "parts/LMP-0001/model.py").write_bytes(
        (s / "parts/LMP-0001/model.py").read_bytes() + b"#"
    ),
    "a byte of a lib/ helper": lambda s: (s / "lib/lamp_shapes.py").write_bytes(b"BOSS_SIDES = 7\n"),
    "a consumed field of part.toml": lambda s: _edit(
        s / PART_TOML, 'model = "model.py"', 'model = "model.py"\nkernel = "build123d"'
    ),
    "a parameter": lambda s: _edit(s / PART_TOML, "radius = 80.0", "radius = 81.0"),
    "a [hints.fdm] value": lambda s: _edit(
        s / PART_TOML, 'orientation = "as-modelled"', 'orientation = "as-modelled"\nsupports = "auto"'
    ),
    "the bound font's bytes": lambda s: (s / FONT).write_bytes((s / FONT).read_bytes() + b"\0"),
    "the material's FDM sub-table": lambda s: _edit(
        s / "materials.toml", "bed_c = [70, 90]", "bed_c = [70, 95]"
    ),
    "one field of the machine snapshot": _machine_field,
}


def test_the_part_key_changes_with_every_input_the_part_consumes(staged: Path, tmp_path: Path) -> None:
    base_source = _copy(staged, tmp_path / "base")
    (base_source / "lib").mkdir()
    (base_source / "lib/lamp_shapes.py").write_bytes(b"BOSS_SIDES = 6\n")
    base = _key(base_source)
    document = key_document(base_source, _request(base_source, "LMP-0001"), GIVEN)
    assert document is not None
    assert violations(PART_KEY, document.model_dump(mode="json", by_alias=True, exclude_none=True)) == []

    changed: dict[str, str] = {}
    for name, change in SOURCE_CHANGES.items():
        source = _copy(base_source, tmp_path / name.replace("/", "-"))
        change(source)
        changed[name] = _key(source)
    rekeyed = dataclasses.replace(GIVEN, runtime=Runtime("kernel-cadquery", "d" * 64))
    changed["the environment key"] = _key(base_source, given=rekeyed)
    bumped = dataclasses.replace(GIVEN, plugin=dataclasses.replace(FdmPlugin(), version="0.1.1"))
    changed["the FDM plugin's version"] = _key(base_source, given=bumped)
    changed["the benchhand version"] = _key(
        base_source, given=dataclasses.replace(GIVEN, benchhand_version="0.9.1")
    )

    assert {name: key for name, key in changed.items() if key == base} == {}
    assert len(set(changed.values())) == len(changed)


def test_the_part_key_never_reads_a_field_no_kernel_result_reads(staged: Path, tmp_path: Path) -> None:
    source = _copy(staged, tmp_path)
    base = {pn: _key(source, pn) for pn in LAMP_PARTS}

    _edit(source / PART_TOML, 'title = "Base plate and pivot boss"', 'title = "Base plate"')
    _edit(source / PART_TOML, 'finish = "Deburr; no sharp edges"', 'finish = "Bead blasted"')
    _edit(source / PART_TOML, "mass_target_g = 313", "mass_target_g = 320")
    (source / "spec.md").write_text("Another spec.\n")
    (source / "parts/LMP-0004/model.py").write_bytes(b"# another part's model\n")

    assert _key(source, "LMP-0001") == base["LMP-0001"]
    assert _key(source, "LMP-0004") != base["LMP-0004"]


def test_a_part_whose_runtime_has_no_key_has_no_key_document(staged: Path) -> None:
    request = _request(staged, "LMP-0001")
    assert (
        key_document(staged, request, KeyInputs(Runtime("kernel-cadquery", None), BENCHHAND, FdmPlugin()))
        is None
    )


def test_a_link_in_the_parts_staged_folder_gives_it_no_key(staged: Path, tmp_path: Path) -> None:
    source = _copy(staged, tmp_path)
    request = _request(source, "LMP-0001")
    os.symlink(source / "parts/LMP-0004/model.py", source / "parts/LMP-0001/helper.py")

    assert key_document(source, request, GIVEN) is None


def test_a_machine_snapshot_that_doesnt_validate_gives_the_part_no_key(staged: Path, tmp_path: Path) -> None:
    source = _copy(staged, tmp_path)
    request = _request(source, "LMP-0001")
    (source / SNAPSHOT).write_bytes(b'{"format": "benchhand.machine.fdm/1"}')

    assert key_document(source, request, GIVEN) is None


# ---- the version name, across saves --------------------------------------------------------------------------


def _version_keys(lamp: World, version: str) -> dict[str, str]:
    """Each lamp part's key, from a job directory of its own that ``version`` is materialised into."""
    job = open_job(lamp.open(), version)
    assert isinstance(job, Job), job
    inputs = {name: StagedFile(each.path, each.sha256) for name, each in job.inputs.items()}
    return {pn: _key(job.source, pn, inputs=inputs) for pn in LAMP_PARTS}


def test_the_part_key_never_reads_the_version_name(tmp_path: Path) -> None:
    lamp = world(tmp_path, lamp=True)
    head = lamp.folder / "parts/LMP-0004/part.toml"
    saved(lamp.save("the lamp", version="0.1.0"))
    first = _version_keys(lamp, "0.1.0")
    _edit(head, "cap_wall = 3.0", "cap_wall = 3.2")
    saved(lamp.save("a thicker cap", version="0.2.0"))
    _edit(head, "cap_wall = 3.2", "cap_wall = 3.0")
    saved(lamp.save("back to the first cap, under another message", version="0.3.0"))

    assert _version_keys(lamp, "0.2.0")["LMP-0004"] != first["LMP-0004"]
    assert _version_keys(lamp, "0.3.0") == first

    (lamp.folder / "spec.md").write_text((lamp.folder / "spec.md").read_text() + "\nAnother line.\n")
    (lamp.folder / "flow.toml").write_text((lamp.folder / "flow.toml").read_text() + "\n# another comment\n")
    _edit(lamp.folder / "assembly.toml", 'pn = "LMP-0008"', 'pn = "LMP-0008"\nat = [1.0, 0.0, 0.0]')
    _edit(lamp.folder / PART_TOML, 'title = "Base plate and pivot boss"', 'title = "Base plate"')
    _edit(lamp.folder / PART_TOML, 'finish = "Deburr; no sharp edges"', 'finish = "Bead blasted"')
    saved(lamp.save("unconsumed edits", version="0.4.0"))

    assert _version_keys(lamp, "0.4.0") == first
