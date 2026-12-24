# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The staged build writer of ``model.build`` (spec 016 FR-014, FR-019, FR-055, FR-069, FR-071; research R3;
security review S4): the host's verified copies and one ``PartBuildRecord`` per part, written through spec 003's
``BuildWriter`` into ``.benchhand/staging/<job-id>/`` with ``build.json`` last, all or nothing."""

from __future__ import annotations

import errno
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.kernel.staging import (
    KERNEL_ARTIFACT_UNMATCHED,
    KERNEL_DESTINATION_REFUSED,
    KERNEL_RECORD_REFUSED,
    BuildContents,
    BuiltModel,
    BuiltPart,
    ExpectedOutput,
    KernelStagingError,
    match_outputs,
    model_outputs,
    new_request_root,
    part_outputs,
    prepare_destinations,
    stage_build,
)
from benchhand_core.providers import calls
from benchhand_core.providers.artifacts import VerifiedArtifact, verify_artifacts
from benchhand_core.providers.connection import HookRequest
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.kernel_reply import KERNEL_REPLY_TOO_LARGE
from benchhand_core.storage import staging as storage_staging
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.staging import StagingError

GIB = 1 << 30
FIXED = datetime(2026, 12, 18, 9, 0, tzinfo=UTC)
INPUTS = {"design/parts/LMP-0001/part.yaml": hashlib.sha256(b"part one").hexdigest()}
PART_KEY = hashlib.sha256(b"part key").hexdigest()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def layout(tmp_path: Path) -> ProjectLayout:
    (tmp_path / "project" / "design").mkdir(parents=True)
    return ProjectLayout((tmp_path / "project").resolve())


def artifact(name: str, role: str, data: bytes) -> VerifiedArtifact:
    return VerifiedArtifact(name, "application/octet-stream", role, len(data), sha(data), data)


def record_document(pn: str, step: bytes, glb: bytes, **extra: Any) -> dict[str, Any]:
    return {
        "pn": pn,
        "kernel": {"name": "build123d", "version": "0.9.1"},
        "outputs": [
            {"path": f"parts/{pn}.step", "sha256": sha(step), "step_data_sha256": sha(b"data of " + step)},
            {"path": f"parts/{pn}.glb", "sha256": sha(glb)},
        ],
        "metrics": {
            "volume_mm3": 1200.0,
            "solids": 1,
            "faces": 6,
            "bounds_mm": {"min": [0.0, 0.0, 0.0], "max": [20.0, 10.0, 6.0]},
        },
        "readback": {"valid": True, "solids_match": True, "agreement": "agree"},
        "glb": {"faces": 6, "edges_node": 1},
        "warnings": [],
        **extra,
    }


def built_part(pn: str, part_key: str | None = PART_KEY, **extra: Any) -> BuiltPart:
    step, glb = b"ISO-10303-21; " + pn.encode(), b"glTF " + pn.encode()
    record = json.dumps(record_document(pn, step, glb, **extra)).encode()
    return BuiltPart(
        pn=pn,
        source_sha256=sha(b"model " + pn.encode()),
        artifacts={
            "step": artifact(f"parts/{pn}/part.step", "step", step),
            "glb": artifact(f"parts/{pn}/part.glb", "glb", glb),
            "part-build": artifact(f"parts/{pn}/build.json", "part-build", record),
        },
        part_key=part_key,
        rev="A",
    )


def built_model(model: str) -> BuiltModel:
    files = {
        "product-step": "product.step",
        "scene-step": "scene.step",
        "product-glb": "product.glb",
        "scene-glb": "scene.glb",
    }
    return BuiltModel(
        model,
        {
            role: artifact(f"models/{model}/{name}", role, f"{role} of {model}".encode())
            for role, name in files.items()
        },
    )


def contents(*parts: BuiltPart, models: tuple[BuiltModel, ...] = ()) -> BuildContents:
    return BuildContents(parts, models, INPUTS)


def staged_manifest(layout: ProjectLayout, job_id: str) -> dict[str, Any]:
    return json.loads(layout.staged_build_manifest(job_id).read_bytes())


# --------------------------------------------------------------------------- the staged build


def test_a_two_part_build_stages_each_parts_step_glb_and_record_with_build_json_written_last(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    written: list[str] = []
    original = storage_staging.write_atomic

    def spy(destination: Path, data: bytes) -> None:
        written.append(destination.name)
        original(destination, data)

    monkeypatch.setattr(storage_staging, "write_atomic", spy)
    one, two = built_part("LMP-0001"), built_part("LMP-0002")

    digest = stage_build(layout, "build-01", contents(one, two), completed_at=FIXED)

    folder = layout.staged_build("build-01")
    assert written == [
        "LMP-0001.step",
        "LMP-0001.glb",
        "LMP-0001.build.json",
        "LMP-0002.step",
        "LMP-0002.glb",
        "LMP-0002.build.json",
        "build.json",
    ]
    for part in (one, two):
        assert (folder / "build" / f"parts/{part.pn}.step").read_bytes() == part.artifacts["step"].data
        assert (folder / "build" / f"parts/{part.pn}.glb").read_bytes() == part.artifacts["glb"].data
    manifest = staged_manifest(layout, "build-01")
    assert sorted(manifest["outputs"]) == [
        "parts/LMP-0001.build.json",
        "parts/LMP-0001.glb",
        "parts/LMP-0001.step",
        "parts/LMP-0002.build.json",
        "parts/LMP-0002.glb",
        "parts/LMP-0002.step",
    ]
    assert manifest["outputs"]["parts/LMP-0001.step"] == sha(one.artifacts["step"].data)
    assert manifest["parts"]["LMP-0002"] == {
        "source_sha256": two.source_sha256,
        "rev": "A",
        "outputs": ["parts/LMP-0002.build.json", "parts/LMP-0002.glb", "parts/LMP-0002.step"],
    }
    assert manifest["inputs"] == INPUTS
    assert manifest["binaries"] == []
    assert storage_staging.build_digest(layout, "build-01") == digest


def test_each_staged_part_record_is_the_providers_record_with_the_hosts_part_key(
    layout: ProjectLayout,
) -> None:
    stage_build(layout, "build-01", contents(built_part("LMP-0001"), built_part("LMP-0002", part_key=None)))

    keyed = json.loads((layout.staged_build("build-01") / "build" / "parts/LMP-0001.build.json").read_bytes())
    unkeyed = json.loads(
        (layout.staged_build("build-01") / "build" / "parts/LMP-0002.build.json").read_bytes()
    )
    assert keyed["part_key"] == PART_KEY
    assert "part_key" not in unkeyed
    assert keyed["outputs"][0] == {
        "path": "parts/LMP-0001.step",
        "sha256": sha(b"ISO-10303-21; LMP-0001"),
        "step_data_sha256": sha(b"data of ISO-10303-21; LMP-0001"),
    }
    manifest = staged_manifest(layout, "build-01")
    assert manifest["outputs"]["parts/LMP-0001.build.json"] == sha(
        (layout.staged_build("build-01") / "build" / "parts/LMP-0001.build.json").read_bytes()
    )


def test_a_models_product_and_scene_files_are_staged_under_models(layout: ProjectLayout) -> None:
    stage_build(layout, "build-01", contents(built_part("LMP-0001"), models=(built_model("lamp"),)))

    manifest = staged_manifest(layout, "build-01")
    assert sorted(path for path in manifest["outputs"] if path.startswith("models/")) == [
        "models/lamp/product.glb",
        "models/lamp/product.step",
        "models/lamp/scene.glb",
        "models/lamp/scene.step",
    ]
    assert (
        layout.staged_build("build-01") / "build" / "models/lamp/scene.step"
    ).read_bytes() == b"scene-step of lamp"
    assert set(manifest["parts"]) == {"LMP-0001"}


def test_a_write_that_fails_midway_leaves_no_folder(
    layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = storage_staging.write_atomic
    calls: list[str] = []

    def failing(destination: Path, data: bytes) -> None:
        calls.append(destination.name)
        if len(calls) == 4:
            raise OSError(errno.EIO, "input/output error")
        original(destination, data)

    monkeypatch.setattr(storage_staging, "write_atomic", failing)

    with pytest.raises(OSError, match="input/output error"):
        stage_build(layout, "build-01", contents(built_part("LMP-0001"), built_part("LMP-0002")))

    assert len(calls) == 4
    assert not layout.staged_build("build-01").exists()
    assert list(layout.staging.iterdir()) == []


def test_a_disk_error_leaves_no_build_json(layout: ProjectLayout, monkeypatch: pytest.MonkeyPatch) -> None:
    original = storage_staging.write_atomic

    def full(destination: Path, data: bytes) -> None:
        if destination.name == "build.json":
            raise OSError(errno.ENOSPC, "no space left on device")
        original(destination, data)

    monkeypatch.setattr(storage_staging, "write_atomic", full)

    with pytest.raises(StagingError) as raised:
        stage_build(layout, "build-01", contents(built_part("LMP-0001")))

    assert raised.value.code == "storage.disk_full"
    assert not layout.staged_build_manifest("build-01").exists()
    assert not layout.staged_build("build-01").exists()


def test_a_refused_record_stages_nothing_and_makes_no_folder(layout: ProjectLayout) -> None:
    good = built_part("LMP-0001")
    bad = built_part("LMP-0002", warnings=["x"] * 65)

    with pytest.raises(KernelStagingError) as raised:
        stage_build(layout, "build-01", contents(good, bad))

    assert raised.value.code == KERNEL_RECORD_REFUSED
    assert not layout.staging.exists()


def test_a_record_that_doesnt_name_the_staged_outputs_is_refused(layout: ProjectLayout) -> None:
    part = built_part("LMP-0001")
    other = built_part("LMP-0001")
    swapped = BuiltPart(
        part.pn,
        part.source_sha256,
        {**part.artifacts, "glb": artifact("parts/LMP-0001/part.glb", "glb", b"another mesh")},
        part.part_key,
    )
    assert other.artifacts["glb"].sha256 != swapped.artifacts["glb"].sha256

    with pytest.raises(KernelStagingError, match="doesn't list the staged outputs") as raised:
        stage_build(layout, "build-01", contents(swapped))

    assert raised.value.code == KERNEL_RECORD_REFUSED
    assert not layout.staging.exists()


def test_a_record_for_another_part_is_refused(layout: ProjectLayout) -> None:
    part = built_part("LMP-0001")
    foreign = BuiltPart("LMP-0002", part.source_sha256, part.artifacts, part.part_key)

    with pytest.raises(KernelStagingError, match="names the part LMP-0001"):
        stage_build(layout, "build-01", contents(foreign))


def test_a_report_past_its_byte_bound_is_refused(layout: ProjectLayout) -> None:
    report = {f"note_{index:02d}": "\U0001d11e" * 1000 for index in range(30)}  # 4 bytes each, 120,000 in all

    with pytest.raises(KernelStagingError, match="report of LMP-0001 is over 102400 bytes") as raised:
        stage_build(layout, "build-01", contents(built_part("LMP-0001", report=report)))

    assert raised.value.code == KERNEL_RECORD_REFUSED


def test_a_part_with_a_record_that_breaks_its_contract_is_refused(layout: ProjectLayout) -> None:
    part = built_part("LMP-0001")
    broken = BuiltPart(
        part.pn,
        part.source_sha256,
        {
            **part.artifacts,
            "part-build": artifact("parts/LMP-0001/build.json", "part-build", b'{"pn": "LMP-0001"}'),
        },
    )

    with pytest.raises(KernelStagingError, match="breaks its contract") as raised:
        stage_build(layout, "build-01", contents(broken))

    assert raised.value.code == KERNEL_RECORD_REFUSED


IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
BOX = [0.0, 0.0, 0.0, 20.0, 10.0, 6.0]


def measured_part(**measured: Any) -> BuiltPart:
    """``LMP-0001`` with its record's ``metrics`` holding ``measured`` as well: its one solid's ``per_solid``."""
    metrics = record_document("LMP-0001", b"", b"")["metrics"] | measured
    return built_part("LMP-0001", metrics=metrics)


@pytest.mark.parametrize(
    "per_solid",
    [
        [{"bounds_mm": [0, 0, 0, True, 10, 6], "pose": IDENTITY}],
        [{"bounds_mm": BOX, "pose": [True, *IDENTITY[1:]]}],
        None,
    ],
    ids=["bool-in-box", "bool-in-pose", "explicit-null"],
)
def test_a_record_the_published_schema_refuses_is_refused_and_stages_nothing(
    layout: ProjectLayout, per_solid: Any
) -> None:
    """The generated model would read ``true`` as 1.0 and drop an explicit null; the published schema refuses
    both, so the record is refused before the model reads it, and no coordinate a provider bug wrote is staged."""
    with pytest.raises(KernelStagingError, match="breaks its contract") as raised:
        stage_build(layout, "build-01", contents(measured_part(per_solid=per_solid)))

    assert raised.value.code == KERNEL_RECORD_REFUSED
    assert not layout.staging.exists()


def test_a_record_with_each_solids_box_and_pose_or_without_them_stages(layout: ProjectLayout) -> None:
    """The schema check refuses no record it accepts: one that measures its solid stages with the measure, and one
    that leaves ``per_solid`` out, as a kernel provider before protocol 2.11.0 does, stages without it."""
    per_solid = [{"bounds_mm": BOX, "pose": IDENTITY}]
    stage_build(layout, "build-01", contents(measured_part(per_solid=per_solid)), completed_at=FIXED)
    stage_build(layout, "build-02", contents(measured_part()), completed_at=FIXED)

    staged = [
        json.loads((layout.staged_build(job) / "build" / "parts/LMP-0001.build.json").read_bytes())["metrics"]
        for job in ("build-01", "build-02")
    ]
    assert staged[0]["per_solid"] == per_solid
    assert "per_solid" not in staged[1]


def test_a_part_built_twice_or_missing_an_artifact_is_refused(layout: ProjectLayout) -> None:
    part = built_part("LMP-0001")
    short = BuiltPart(
        part.pn, part.source_sha256, {"step": part.artifacts["step"], "glb": part.artifacts["glb"]}
    )

    with pytest.raises(KernelStagingError, match="LMP-0001 is built twice"):
        stage_build(layout, "build-01", contents(part, part))
    with pytest.raises(KernelStagingError, match="not its step, glb and record"):
        stage_build(layout, "build-01", contents(short))

    assert not layout.staging.exists()


def test_models_whose_names_differ_only_in_case_are_refused_at_staging(layout: ProjectLayout) -> None:
    """At staging too: ``lmp-0001`` and ``LMP-0001`` would share ``models/<model>/`` on a case-insensitive volume,
    and ``build.json`` would vouch for files of which one set replaced the other. Nothing is staged."""
    models = (built_model("lmp-0001"), built_model("LMP-0001"))

    with pytest.raises(KernelStagingError, match="differ only in case") as raised:
        stage_build(layout, "build-01", contents(built_part("LMP-0001"), models=models))

    assert raised.value.code == "kernel.output_alias"
    assert not layout.staging.exists()


def test_a_folder_that_already_exists_is_left_as_it_is(layout: ProjectLayout) -> None:
    layout.staged_build("build-01").mkdir(parents=True)
    (layout.staged_build("build-01") / "note").write_text("someone else's")

    with pytest.raises(StagingError) as raised:
        stage_build(layout, "build-01", contents(built_part("LMP-0001")))

    assert raised.value.code == "staging.build_exists"
    assert (layout.staged_build("build-01") / "note").read_text() == "someone else's"


def test_cold_one_worker_cold_four_workers_and_warm_give_equal_part_records_and_build_maps(
    layout: ProjectLayout,
) -> None:
    """FR-019: whatever the worker count or the order the children finished in, and whether a part was built or
    stands in from storage, the part records and the build.json input and output maps are equal. The digest is
    not compared: it differs with the job id and the time."""
    parts = [built_part("LMP-0001"), built_part("LMP-0002"), built_part("LMP-0003")]
    digests = {
        "cold-1": stage_build(layout, "build-01", contents(*parts), completed_at=FIXED),
        "cold-4": stage_build(
            layout,
            "build-02",
            contents(*reversed(parts)),
            completed_at=datetime(2026, 12, 18, 10, tzinfo=UTC),
        ),
        "warm": stage_build(
            layout,
            "build-03",
            contents(parts[1], parts[2], parts[0]),
            completed_at=datetime(2026, 12, 18, 11, tzinfo=UTC),
        ),
    }

    manifests = [staged_manifest(layout, f"build-0{n}") for n in (1, 2, 3)]
    for manifest in manifests[1:]:
        assert (manifest["inputs"], manifest["outputs"], manifest["parts"]) == (
            manifests[0]["inputs"],
            manifests[0]["outputs"],
            manifests[0]["parts"],
        )
    for pn in ("LMP-0001", "LMP-0002", "LMP-0003"):
        records = {
            (layout.staged_build(f"build-0{n}") / "build" / f"parts/{pn}.build.json").read_bytes()
            for n in (1, 2, 3)
        }
        assert len(records) == 1
    assert len(set(digests.values())) == 3


# --------------------------------------------------------------------------- before dispatch


def test_a_redirected_destination_is_refused_before_dispatch(tmp_path: Path) -> None:
    out_dir = new_request_root(tmp_path)

    with pytest.raises(KernelStagingError, match="not a plain path beneath") as raised:
        prepare_destinations(out_dir, part_outputs(out_dir, "../../escape"))

    assert raised.value.code == KERNEL_DESTINATION_REFUSED
    assert os.listdir(out_dir) == []
    assert not (tmp_path / "escape").exists()
    assert os.listdir(tmp_path) == [Path(out_dir).name]


def test_a_destination_outside_the_root_is_refused(tmp_path: Path) -> None:
    out_dir = new_request_root(tmp_path)
    outside = part_outputs(out_dir, "LMP-0001")[0].__class__(
        "LMP-0001", "step", str(tmp_path / "elsewhere.step")
    )

    with pytest.raises(KernelStagingError) as raised:
        prepare_destinations(out_dir, [outside])

    assert raised.value.code == KERNEL_DESTINATION_REFUSED
    assert os.listdir(out_dir) == []


def test_a_root_that_isnt_fresh_is_refused(tmp_path: Path) -> None:
    out_dir = new_request_root(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, Path(out_dir) / "parts")

    with pytest.raises(KernelStagingError, match="not a fresh, empty folder"):
        prepare_destinations(out_dir, part_outputs(out_dir, "LMP-0001"))

    assert list(elsewhere.iterdir()) == []


def test_duplicate_step_or_glb_destinations_are_refused(tmp_path: Path) -> None:
    out_dir = new_request_root(tmp_path)
    one = part_outputs(out_dir, "LMP-0001")
    shared = [one[0], ExpectedOutput("LMP-0002", "glb", one[0].path)]

    with pytest.raises(KernelStagingError, match="share the destination parts/LMP-0001/part.step") as raised:
        prepare_destinations(out_dir, shared)

    assert raised.value.code == KERNEL_DESTINATION_REFUSED
    assert os.listdir(out_dir) == []


def test_models_whose_names_differ_only_in_case_are_refused_before_dispatch(tmp_path: Path) -> None:
    """The subassembly ``lmp-0001`` and the part ``LMP-0001`` are both valid model names, and on a case-insensitive
    volume ``models/lmp-0001/`` and ``models/LMP-0001/`` are one folder, so one model's files would replace the
    other's. The request is refused before any provider writes."""
    out_dir = new_request_root(tmp_path)

    with pytest.raises(KernelStagingError, match="differ only in case") as raised:
        prepare_destinations(
            out_dir, [*model_outputs(out_dir, "lmp-0001"), *model_outputs(out_dir, "LMP-0001")]
        )

    assert raised.value.code == "kernel.output_alias"
    assert os.listdir(out_dir) == []


def test_each_destination_has_its_folder_under_a_fresh_root(tmp_path: Path) -> None:
    out_dir = new_request_root(tmp_path)

    prepare_destinations(
        out_dir, [*part_outputs(out_dir, "LMP-0001", manufacture=True), *model_outputs(out_dir, "lamp")]
    )

    assert sorted(os.listdir(out_dir)) == ["models", "parts"]
    assert os.listdir(f"{out_dir}/parts/LMP-0001") == []
    assert [output.role for output in part_outputs(out_dir, "LMP-0001", manufacture=True)] == [
        "step",
        "glb",
        "part-build",
        "manufacture-step",
    ]
    assert model_outputs(out_dir, "lamp")[2].path == f"{out_dir}/models/lamp/product.glb"


# --------------------------------------------------------------------------- at the reply


def write_reply(out_dir: str, files: dict[str, tuple[str, bytes]]) -> list[dict[str, Any]]:
    """Write each file under out_dir and list it as a provider's result would: path, role, size and sha256."""
    entries = []
    for name, (role, data) in files.items():
        path = Path(out_dir, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        entries.append(
            {
                "path": str(path),
                "mediaType": "application/octet-stream",
                "role": role,
                "bytes": len(data),
                "sha256": sha(data),
            }
        )
    return entries


def test_a_reply_matches_each_expected_output_to_one_verified_artifact(tmp_path: Path) -> None:
    out_dir = new_request_root(tmp_path)
    expected = part_outputs(out_dir, "LMP-0001")
    entries = write_reply(
        out_dir,
        {
            "parts/LMP-0001/part.step": ("step", b"step"),
            "parts/LMP-0001/part.glb": ("glb", b"glb"),
            "parts/LMP-0001/build.json": ("part-build", b"{}"),
        },
    )

    matched = match_outputs(out_dir, expected, verify_artifacts(out_dir, entries))

    assert {role: found.data for role, found in matched["LMP-0001"].items()} == {
        "step": b"step",
        "glb": b"glb",
        "part-build": b"{}",
    }


def test_a_provider_artifact_whose_path_is_outside_its_out_dir_is_refused(tmp_path: Path) -> None:
    out_dir = new_request_root(tmp_path)
    (tmp_path / "stray.step").write_bytes(b"step")
    (tmp_path / "stray.step").chmod(0o600)
    stray = {
        "path": str(tmp_path / "stray.step"),
        "mediaType": "model/step",
        "role": "step",
        "bytes": 4,
        "sha256": sha(b"step"),
    }
    dotdot = {**stray, "path": f"{out_dir}/../stray.step"}

    for entry in (stray, dotdot):
        with pytest.raises(ProviderFailure, match="not beneath the request's outDir|not a plain path"):
            verify_artifacts(out_dir, [entry])


def test_swapped_roles_stage_nothing(tmp_path: Path, layout: ProjectLayout) -> None:
    out_dir = new_request_root(tmp_path)
    expected = part_outputs(out_dir, "LMP-0001")
    entries = write_reply(
        out_dir,
        {
            "parts/LMP-0001/part.step": ("glb", b"step"),
            "parts/LMP-0001/part.glb": ("step", b"glb"),
            "parts/LMP-0001/build.json": ("part-build", b"{}"),
        },
    )

    with pytest.raises(KernelStagingError, match="listed under the role glb, not step") as raised:
        match_outputs(out_dir, expected, verify_artifacts(out_dir, entries))

    assert raised.value.code == KERNEL_ARTIFACT_UNMATCHED
    # Even handed over by hand, the swapped copies are no part: the record names the other file's hash.
    part = built_part("LMP-0001")
    swapped = BuiltPart(
        part.pn,
        part.source_sha256,
        {**part.artifacts, "step": part.artifacts["glb"], "glb": part.artifacts["step"]},
    )
    with pytest.raises(KernelStagingError):
        stage_build(layout, "build-01", contents(swapped))
    assert not layout.staging.exists()


PART_FILES = {
    "parts/LMP-0001/part.step": ("step", b"step"),
    "parts/LMP-0001/part.glb": ("glb", b"glb"),
    "parts/LMP-0001/build.json": ("part-build", b"{}"),
}


def test_an_expected_output_with_no_artifact_is_refused(tmp_path: Path) -> None:
    out_dir = new_request_root(tmp_path)
    files = {name: found for name, found in PART_FILES.items() if not name.endswith("part.glb")}

    with pytest.raises(KernelStagingError, match="no artifact at parts/LMP-0001/part.glb") as raised:
        match_outputs(
            out_dir, part_outputs(out_dir, "LMP-0001"), verify_artifacts(out_dir, write_reply(out_dir, files))
        )

    assert raised.value.code == KERNEL_ARTIFACT_UNMATCHED


def test_an_artifact_listed_twice_is_refused(tmp_path: Path) -> None:
    out_dir = new_request_root(tmp_path)
    entries = write_reply(out_dir, PART_FILES)

    with pytest.raises(KernelStagingError, match="lists parts/LMP-0001/part.step twice"):
        match_outputs(
            out_dir, part_outputs(out_dir, "LMP-0001"), verify_artifacts(out_dir, [*entries, entries[0]])
        )


def test_an_artifact_no_output_expects_is_refused(tmp_path: Path) -> None:
    out_dir = new_request_root(tmp_path)
    files = {**PART_FILES, "parts/LMP-0001/extra.step": ("step", b"extra")}

    with pytest.raises(KernelStagingError, match="extra.step, which no output expects"):
        match_outputs(
            out_dir, part_outputs(out_dir, "LMP-0001"), verify_artifacts(out_dir, write_reply(out_dir, files))
        )


def kernel_outcome(out_dir: str, entries: list[dict[str, Any]]) -> calls.HookOutcome:
    """The host's outcome of a kernel/build reply listing ``entries``, as the production route reaches it."""
    result = {"coverage": {"status": "pass"}, "artifacts": entries}
    return calls.outcome_of(result, HookRequest("kernel", "build", {"outDir": out_dir}))


def test_an_oversized_reply_is_refused_at_the_hosts_verification_before_copying(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-069: the host's verification boundary refuses advertised sizes past 1 GiB for a file or 4 GiB for the
    request before it copies a byte: the copy is never started."""
    out_dir = new_request_root(tmp_path)
    copied: list[int] = []
    real = calls.verify_artifacts

    def counting(root: str, found: list[dict[str, Any]]) -> tuple[VerifiedArtifact, ...]:
        copied.append(1)
        return real(root, found)

    monkeypatch.setattr(calls, "verify_artifacts", counting)
    big = {
        "path": f"{out_dir}/parts/LMP-0001/part.step",
        "mediaType": "model/step",
        "role": "step",
        "bytes": GIB + 1,
        "sha256": "0" * 64,
    }
    each = [{**big, "path": f"{out_dir}/parts/LMP-000{n}/part.step", "bytes": GIB} for n in range(5)]
    unsized = {k: v for k, v in big.items() if k != "bytes"}

    for entries, why in (([big], "over 1 GiB"), (each, "more than 4 GiB"), ([unsized], "advertises no size")):
        outcome = kernel_outcome(out_dir, entries)
        assert outcome.failure is not None
        assert (outcome.failure.code, outcome.coverage) == (KERNEL_REPLY_TOO_LARGE, "unknown")
        assert why in outcome.failure.message
    assert copied == []
    outcome = kernel_outcome(out_dir, each[:4])  # exactly 4 GiB, and 1 GiB each, passes the gate to the copy
    assert copied == [1]
    assert outcome.failure is not None and outcome.failure.code != KERNEL_REPLY_TOO_LARGE


def test_a_build_whose_replies_add_up_past_4_gib_is_staged(layout: ProjectLayout) -> None:
    """FR-069's 4 GiB is a cap per request, not per build: five parts of 1 GiB each, from requests that each
    passed the gate, stage."""
    parts = []
    for n in range(1, 6):
        part = built_part(f"LMP-000{n}")
        glb = part.artifacts["glb"]
        sized = VerifiedArtifact(glb.name, glb.media_type, glb.role, GIB, glb.sha256, glb.data)
        parts.append(BuiltPart(part.pn, part.source_sha256, {**part.artifacts, "glb": sized}, part.part_key))

    stage_build(layout, "build-01", contents(*parts))

    assert storage_staging.is_complete(layout, "build-01")


def test_copies_over_the_cap_are_refused_before_a_folder_is_made(layout: ProjectLayout) -> None:
    part = built_part("LMP-0001")
    huge = VerifiedArtifact("parts/LMP-0001/part.glb", "model/gltf-binary", "glb", GIB + 1, "0" * 64, b"")
    oversized = BuiltPart(part.pn, part.source_sha256, {**part.artifacts, "glb": huge})

    with pytest.raises(KernelStagingError, match="over 1 GiB"):
        stage_build(layout, "build-01", contents(oversized))

    assert not layout.staging.exists()
