# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The staged build writer of ``model.build`` (spec 016 FR-014, FR-019, FR-055, FR-069, FR-071; research R3;
security review S4): the host's verified copies and one ``PartBuildRecord`` per part, written through spec 003's
``BuildWriter`` into ``.benchhand/staging/<job-id>/`` with ``build.json`` last, all or nothing."""

from __future__ import annotations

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
    BuiltPart,
    ExpectedOutput,
    KernelStagingError,
    match_outputs,
    model_outputs,
    new_request_root,
    part_outputs,
    prepare_destinations,
)
from benchhand_core.providers import calls
from benchhand_core.providers.artifacts import VerifiedArtifact, verify_artifacts
from benchhand_core.providers.connection import HookRequest
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.kernel_reply import KERNEL_REPLY_TOO_LARGE
from benchhand_core.storage.layout import ProjectLayout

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


def staged_manifest(layout: ProjectLayout, job_id: str) -> dict[str, Any]:
    return json.loads(layout.staged_build_manifest(job_id).read_bytes())


# --------------------------------------------------------------------------- the staged build


IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
BOX = [0.0, 0.0, 0.0, 20.0, 10.0, 6.0]


def measured_part(**measured: Any) -> BuiltPart:
    """``LMP-0001`` with its record's ``metrics`` holding ``measured`` as well: its one solid's ``per_solid``."""
    metrics = record_document("LMP-0001", b"", b"")["metrics"] | measured
    return built_part("LMP-0001", metrics=metrics)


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
