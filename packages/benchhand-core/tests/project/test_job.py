# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's job directory and its part requests (design-v8.7 §§2, 5 Build; M3.1, bead bhn-ni4ib.1): a saved
lamp-fdm version materialised from its commit, the receipt's hashes, and the requests each part's TOML gives.

One lamp version is saved per module, since a save of the lamp takes about a second; each test opens its own job of
it. The request tests read a copy of the fixture as a job's staged source, which is all :func:`part_stages` reads."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tomllib
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts.models.provider.protocol_schema import KernelName
from benchhand_contracts.models.store.job_owner_schema import JobOwnerRecord
from benchhand_core.kernel.part_plan import PartStages, StagedFile, part_stages
from benchhand_core.project.job import Job, open_job, write_receipt
from benchhand_core.project.versions import read_manifest
from git_support import LAMP_FDM

from .save_support import H2D_TOML, World, saved, world

BASE = "parts/LMP-0001"
FONT = "assets/fonts/base-engraving.ttf"
MACHINE = ".benchhand/version/machines/fdm.json"


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    """The lamp, saved once: its world, the version's name and its commit."""
    found = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


@pytest.fixture(scope="module")
def bracket(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """A one-part project, saved once, for the refusals."""
    found = world(tmp_path_factory.mktemp("bracket"))
    return found, saved(found.save("the bracket")).version


def _job(project: World, version: str) -> Job:
    job = open_job(project.open(), version)
    assert isinstance(job, Job), job
    return job


def _blob(project: World, commit: pygit2.Oid, path: str) -> bytes:
    repo = pygit2.Repository(str(project.root))
    return repo[commit].peel(pygit2.Tree)[path].peel(pygit2.Blob).data


def _source(tmp_path: Path, part: str | None = None, old: str = "", new: str = "") -> Path:
    """A copy of the lamp as a job stages it, with ``old`` replaced by ``new`` in ``part``'s part.toml."""
    source = tmp_path / "source"
    shutil.copytree(LAMP_FDM, source)
    if part is not None:
        path = source / "parts" / part / "part.toml"
        text = path.read_text()
        assert old in text
        path.write_text(text.replace(old, new))
    return source


def _inputs(source: Path) -> dict[str, StagedFile]:
    font = source / FONT
    return {"font": StagedFile(font, hashlib.sha256(font.read_bytes()).hexdigest())}


def _request(stages: PartStages, pn: str) -> dict[str, Any]:
    for stage in stages.stages.values():
        for part in stage.parts:
            if part.pn == pn:
                return part.model_dump(mode="json", by_alias=True, exclude_none=True)
    raise AssertionError(f"no request for {pn}: {stages.findings}")


def test_after_the_save_the_working_file_the_font_and_the_live_machine_change_and_the_job_stages_the_saved_bytes(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, commit = lamp
    base = project.folder / BASE / "part.toml"
    base.write_text(base.read_text().replace('engraving = "LMP"', 'engraving = "XYZ"'))
    (project.folder / FONT).write_bytes(b"not the saved font")
    (project.library / "machines.toml").write_bytes(
        H2D_TOML.replace(b"nozzle_mm = [0.4]", b"nozzle_mm = [0.6]")
    )

    job = _job(project, version)

    for path in (f"{BASE}/part.toml", FONT, MACHINE):
        assert (job.source / path).read_bytes() == _blob(project, commit, path), path
    assert b'engraving = "LMP"' in (job.source / BASE / "part.toml").read_bytes()
    assert (project.folder / FONT).read_bytes() != (job.source / FONT).read_bytes()
    assert b'"nozzle_mm":[0.4]' in (job.source / MACHINE).read_bytes()
    assert (job.version, job.version_commit, job.folder.parent) == (version, commit, project.folder / "tmp")


def test_the_receipt_s_hashes_are_the_version_tree_s(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, version, commit = lamp
    job = _job(project, version)

    receipt = json.loads(write_receipt(job).read_bytes())

    tree_sha = hashlib.sha256(_blob(project, commit, FONT)).hexdigest()
    manifest = read_manifest(pygit2.Repository(str(project.root)), commit, ".")
    assert manifest is not None
    assert receipt == {"recipe": {"version_commit": str(commit), "inputs": {"font": tree_sha}}}
    assert manifest.inputs["font"].sha256 == tree_sha


def test_the_job_directory_names_its_owner_process(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, version, _ = lamp
    job = _job(project, version)

    owner = JobOwnerRecord.model_validate_json((job.folder / "owner.json").read_bytes())

    assert (owner.format, owner.pid, job.folder.name) == (
        "benchhand.job-owner/1",
        os.getpid(),
        f"job-{job.job_id}",
    )


def test_the_engraved_base_s_request_holds_its_saved_toml_parameters_and_its_staged_font_alone(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp
    job = _job(project, version)
    inputs = {name: StagedFile(each.path, each.sha256) for name, each in job.inputs.items()}

    stages = part_stages(job.source, inputs, job.folder / "out")
    request = _request(stages, "LMP-0001")

    toml = tomllib.loads((job.source / BASE / "part.toml").read_text())["parameters"]
    font = {"path": str(job.source / FONT), "sha256": job.inputs["font"].sha256}
    assert (request["parameters"], request["inputs"], request["kernel"]) == (
        toml,
        {"font_path": font},
        "cadquery",
    )
    assert request["model"] == str(job.source / BASE / "model.py")
    pinned = stages.stages[KernelName.cadquery].font
    assert pinned is not None
    assert pinned.model_dump(mode="json") == font
    assert "inputs" not in _request(stages, "LMP-0004")


@pytest.mark.parametrize("name", ["v0.1.0", "0.1.0"])
def test_a_version_is_named_by_its_name_or_its_tag(lamp: tuple[World, str, pygit2.Oid], name: str) -> None:
    project, version, commit = lamp
    assert version == "0.1.0"

    assert _job(project, name).version_commit == commit


def test_a_version_the_project_never_saved_is_version_unknown_and_makes_no_job(
    bracket: tuple[World, str],
) -> None:
    project, _ = bracket

    refused = open_job(project.open(), "9.9.9")

    assert not isinstance(refused, Job)
    assert (refused.code, refused.subject) == ("build.version_unknown", "9.9.9")
    assert list((project.folder / "tmp").glob("job-*")) == []


def test_a_tmp_folder_that_is_a_link_is_refused_and_nothing_is_written_through_it(
    bracket: tuple[World, str], tmp_path: Path
) -> None:
    project, version = bracket
    (project.folder / "tmp").symlink_to(tmp_path)
    try:
        refused = open_job(project.open(), version)
    finally:
        (project.folder / "tmp").unlink()

    assert not isinstance(refused, Job)
    assert refused.code == "build.path_refused"
    assert list(tmp_path.iterdir()) == []


def test_a_part_without_text_size_is_requested_without_it(tmp_path: Path) -> None:
    source = _source(tmp_path, "LMP-0001", "text_size = 8.0\n", "")

    parameters = _request(part_stages(source, _inputs(source), tmp_path / "out"), "LMP-0001")["parameters"]

    assert "text_size" not in parameters
    assert parameters["engraving"] == "LMP"


def test_a_different_manufactured_state_is_requested_with_its_tolerance_and_its_file(tmp_path: Path) -> None:
    declared = (
        'model = "model.py"\nmanufacture = { relationship = "different", state = "flat", reason = "elastic_bending", '
        "volume_rel_tolerance = 0.005 }\n"
    )
    source = _source(tmp_path, "LMP-0004", 'model = "model.py"\n', declared)
    out = tmp_path / "out"

    stages = part_stages(source, _inputs(source), out)

    request = _request(stages, "LMP-0004")
    assert request["manufacture"] == {"state": "flat", "tolerance": {"rel": 0.005}}
    assert request["outputs"]["manufactureStep"] == str(out / "parts" / "LMP-0004" / "manufacture.step")
    assert (out / "parts" / "LMP-0004").is_dir()
    assert "manufacture" not in _request(stages, "LMP-0001")


def test_each_part_is_dispatched_on_its_own_kernel(tmp_path: Path) -> None:
    source = _source(
        tmp_path, "LMP-0008", 'model = "model.py"\n', 'model = "model.py"\nkernel = "build123d"\n'
    )

    stages = part_stages(source, _inputs(source), tmp_path / "out").stages

    assert [part.pn for part in stages[KernelName.build123d].parts] == ["LMP-0008"]
    assert [part.pn for part in stages[KernelName.cadquery].parts] == [
        "LMP-0001",
        "LMP-0003",
        "LMP-0004",
        "LMP-0009",
        "LMP-0010",
    ]
    assert stages[KernelName.build123d].font is None


def test_a_part_on_a_kernel_no_provider_builds_is_refused_alone(tmp_path: Path) -> None:
    source = _source(
        tmp_path, "LMP-0008", 'model = "model.py"\n', 'model = "model.py"\nkernel = "opencascade"\n'
    )

    stages = part_stages(source, _inputs(source), tmp_path / "out")

    assert [(each.code, each.subject) for each in stages.findings] == [("build.kernel_unknown", "LMP-0008")]
    assert "LMP-0008" not in [part.pn for stage in stages.stages.values() for part in stage.parts]


def test_a_binding_to_an_input_the_job_didn_t_stage_is_refused(tmp_path: Path) -> None:
    source = _source(tmp_path)

    stages = part_stages(source, {}, tmp_path / "out")

    assert [(each.code, each.subject) for each in stages.findings] == [("build.input_unbound", "LMP-0001")]


def test_a_part_past_the_protocol_s_bound_of_parameters_is_refused_alone(tmp_path: Path) -> None:
    many = "".join(f"p{index} = 1.0\n" for index in range(1001))
    source = _source(tmp_path, "LMP-0008", "[parameters]\n", f"[parameters]\n{many}")

    stages = part_stages(source, _inputs(source), tmp_path / "out")

    assert [(each.code, each.subject) for each in stages.findings] == [("build.request_invalid", "LMP-0008")]
    assert "LMP-0001" in [part.pn for stage in stages.stages.values() for part in stage.parts]
