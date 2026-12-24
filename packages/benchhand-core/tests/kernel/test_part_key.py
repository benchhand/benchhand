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
from project.save_support import saved, world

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


def _staged(path: Path) -> StagedFile:
    return StagedFile(path, hashlib.sha256(path.read_bytes()).hexdigest())


def _with_profile(staged: Path, into: Path, name: str) -> tuple[Path, dict[str, StagedFile]]:
    """A copy of ``staged`` whose LMP-0001 binds ``profile_path`` to the staged ``assets/<name>``, a ``[build.inputs]``
    file the model gets a copy of by its own name, and the job's inputs."""
    source = _copy(staged, into)
    (source / "assets" / name).write_bytes(b"x,y\n0,0\n")
    _edit(source / "benchhand.toml", f'font = "{FONT}"', f'font = "{FONT}"\nprofile = "assets/{name}"')
    _edit(source / PART_TOML, 'font_path = "font"', 'font_path = "font"\nprofile_path = "profile"')
    return source, {**_inputs(source), "profile": _staged(source / "assets" / name)}


def test_renaming_a_bound_input_changes_the_key_when_the_model_sees_the_name(
    staged: Path, tmp_path: Path
) -> None:
    csv, csv_inputs = _with_profile(staged, tmp_path / "csv", "profile.csv")
    txt, txt_inputs = _with_profile(staged, tmp_path / "txt", "profile.txt")

    document = key_document(txt, _request(txt, "LMP-0001", txt_inputs), GIVEN)
    assert document is not None
    assert (document.inputs["profile_path"].name, document.inputs["profile_path"].sha256) == (
        "profile.txt",
        txt_inputs["profile"].sha256,
    )
    assert _key(txt, inputs=txt_inputs) != _key(csv, inputs=csv_inputs)


def test_a_staged_font_changed_after_planning_cannot_hit(staged: Path, tmp_path: Path) -> None:
    source = _copy(staged, tmp_path)
    request = _request(source, "LMP-0001")
    assert key_document(source, request, GIVEN) is not None

    (source / FONT).write_bytes((source / FONT).read_bytes() + b"\0")

    assert key_document(source, request, GIVEN) is None


def test_reordered_parameters_keep_the_key_and_the_model_iteration_order(
    staged: Path, tmp_path: Path
) -> None:
    base = _copy(staged, tmp_path / "base")
    reordered = _copy(staged, tmp_path / "reordered")
    _edit(reordered / PART_TOML, "radius = 80.0\nheight = 16.0", "height = 16.0\nradius = 80.0")

    sent = [
        list(_request(source, "LMP-0001").model_dump(mode="json", exclude_none=True)["parameters"])
        for source in (base, reordered)
    ]

    assert sent[0] == sent[1] == sorted(sent[0])
    assert _key(reordered) == _key(base)


def test_a_signed_zero_parameter_changes_the_key(staged: Path, tmp_path: Path) -> None:
    positive = _copy(staged, tmp_path / "positive")
    negative = _copy(staged, tmp_path / "negative")
    _edit(negative / PART_TOML, "text_at = [0.0, -44.0]", "text_at = [-0.0, -44.0]")

    assert _key(negative) != _key(positive)


def test_the_part_key_never_reads_the_version_name(staged: Path, tmp_path: Path) -> None:
    """The version name, its message and its time live only in the staged manifest: another version of the same
    bytes, materialised into another job directory, gives every part the same key."""
    first = _copy(staged, tmp_path / "job-a")
    second = _copy(staged, tmp_path / "jobs/job-b")
    manifest = second / ".benchhand/version/manifest.json"
    value = json.loads(manifest.read_bytes())
    value.update(version="0.3.0", message="back to the first cap", created_at="2027-01-01T00:00:00Z")
    manifest.write_bytes(json.dumps(value).encode())

    assert {pn: _key(second, pn) for pn in LAMP_PARTS} == {pn: _key(first, pn) for pn in LAMP_PARTS}
