# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A whole build's FreeCAD document (design-v8.7 §22, O26, C-45; M4.18, bead bhn-hdcaj.18).

The lamp is saved in the folder ``lamp-fdm`` of its repository, so its manifest records the project path
``lamp-fdm``. The kernel is ``test_build_job``'s stand-in, whose build records measure one solid per part, and the
``freecad`` provider is an in-process stand-in for ``cad-app/document-export``: it writes a document at
``outDir/cad/<project>.FCStd`` and answers with the tree its scene and those measures give, or with that tree changed
or a reply wrong in one named way. The run of the real hook under FreeCAD is
``tests/test_acceptance_document.py``."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.provider.protocol_schema import (
    CadAppDocumentExportInput,
    KernelBuildPartsInput,
    KernelName,
)
from benchhand_core.freecad.document_tree import expected_document_tree
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.diagnostics import host_failure
from project.save_support import World, saved, world

from kernel.test_build_job import LAMP_PARTS, FakeKernel

RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
ROLE = "cad/lamp-fdm.FCStd"
BOX = [0.0, 0.0, 0.0, 10.0, 10.0, 15.0]
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
DOCUMENT = b"PK\x03\x04 the FCStd of lamp-fdm\n"


def record_of(pn: str) -> bytes:
    """A build record of one solid, measured at ``BOX`` and the identity, as a kernel of protocol 2.11.0 writes."""
    record = {
        "pn": pn,
        "kernel": {"name": "cadquery", "version": "2.5.2"},
        "outputs": [{"path": f"parts/{pn}.glb", "sha256": "0" * 64}],
        "metrics": {
            "volume_mm3": 1500.0,
            "solids": 1,
            "faces": 6,
            "bounds_mm": {"min": BOX[:3], "max": BOX[3:]},
            "per_solid": [{"bounds_mm": BOX, "pose": IDENTITY}],
        },
        "readback": {"valid": True, "solids_match": True, "agreement": "agree"},
        "glb": {"faces": 6, "edges_node": 1},
        "warnings": [],
    }
    return json.dumps(record).encode()


@dataclass
class MeasuringKernel(FakeKernel):
    """``FakeKernel`` whose build record of each part is a valid one that measures its one solid."""

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        reply = super().build_parts(kernel, out_dir, stage)
        artifacts = []
        for each in reply.artifacts:
            if each.role == "part-build":
                pn = each.name.split("/")[1]
                data = record_of(pn)
                each = replace(each, data=data, size=len(data), sha256=hashlib.sha256(data).hexdigest())
            artifacts.append(each)
        return replace(reply, artifacts=tuple(artifacts))


def readback_of(scene: CadAppDocumentExportInput) -> dict[str, Any]:
    """The tree a faithful document of ``scene`` reads back as: its parts' one solid each at ``BOX``."""
    pns = [part.pn for part in scene.parts]
    tree = expected_document_tree(scene, dict.fromkeys(pns, 1), None, {pn: [BOX] for pn in pns})
    output = tree.model_dump(mode="json", by_alias=True, exclude_none=True)
    for each in output["objects"]:
        each.setdefault("parent", None)  # null at the root, as the readback reports it
    return output


@dataclass
class FakeFreeCAD:
    """Answers ``cad-app/document-export`` with ``DOCUMENT`` at ``outDir/cad/<project>.FCStd`` and the read-back tree
    of the scene it was sent, changed by ``change``; ``answer`` replaces the whole answer."""

    change: Callable[[dict[str, Any]], None] | None = None
    answer: Callable[[Path], HookOutcome | ProviderFailure] | None = None
    asked: list[tuple[Path, CadAppDocumentExportInput]] = field(default_factory=list)

    def export_document(
        self, out_dir: Path, scene: CadAppDocumentExportInput
    ) -> HookOutcome | ProviderFailure:
        self.asked.append((out_dir, scene))
        if self.answer is not None:
            return self.answer(out_dir)
        name = f"cad/{scene.project}.FCStd"
        (out_dir / "cad").mkdir()
        (out_dir / name).write_bytes(DOCUMENT)
        output = readback_of(scene)
        if self.change is not None:
            self.change(output)
        copy = VerifiedArtifact(
            name, "application/zip", "document", len(DOCUMENT), hashlib.sha256(DOCUMENT).hexdigest(), DOCUMENT
        )
        return HookOutcome("pass", result={"output": output}, artifacts=(copy,))


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    found = world(tmp_path_factory.mktemp("lamp"), subfolder="lamp-fdm", lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


def built(project: World | Opened, version: str, freecad: FakeFreeCAD) -> BuildDone:
    opened = project if isinstance(project, Opened) else project.open()
    done = build_version(opened, MeasuringKernel(), BuildCall(version, new_ulid()), freecad)
    assert isinstance(done, BuildDone), done
    return done


def missing(done: BuildDone) -> list[str]:
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return next(each for each in checks if each["check"] == "outputs_present")["report"]["missing"]


def receipt_roles(done: BuildDone) -> dict[str, str]:
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    assert violations(RECEIPT, receipt) == []
    return {row["role"]: row["producer"] for row in receipt["outputs"]}


def test_a_whole_build_sends_the_versions_scene_and_publishes_the_document_whose_tree_is_expected(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, commit = lamp
    freecad = FakeFreeCAD()

    done = built(project, version, freecad)

    ((out_dir, scene),) = freecad.asked
    assert out_dir == done.job.folder / "document"
    assert (scene.project, scene.version.name, scene.version.commit) == ("lamp-fdm", version, str(commit))
    steps = {part.pn: part.step for part in scene.parts}
    assert sorted(steps) == LAMP_PARTS
    assert steps["LMP-0001"] == str(done.job.folder / "step" / "LMP-0001.step")
    assert steps["LMP-0003"] == str(
        done.job.folder / "kernel" / "cadquery" / "parts" / "LMP-0003" / "part.step"
    )
    assert (done.job.folder / ROLE).read_bytes() == DOCUMENT
    assert receipt_roles(done)[ROLE] == "freecad"
    assert ROLE not in missing(done)
    assert [finding.code for finding in done.findings] == ["output.missing"]


def test_a_document_whose_tree_differs_from_the_expected_one_is_not_published_and_is_missing(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp

    def shifted(output: dict[str, Any]) -> None:
        link = next(each for each in output["objects"] if each["label"] == "head")
        link["properties"]["Placement"][3] += 1e-6

    done = built(project, version, FakeFreeCAD(change=shifted))

    mismatch = [finding for finding in done.findings if finding.code == "build.document_mismatch"]
    assert [(each.severity.value, each.path) for each in mismatch] == [("error", ROLE)]
    assert "head differ" in mismatch[0].message
    assert not (done.job.folder / ROLE).exists()
    assert ROLE in missing(done)
    assert ROLE not in receipt_roles(done)


def test_a_read_back_tree_within_the_tolerances_is_the_expected_one(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp

    def nudged(output: dict[str, Any]) -> None:
        for each in output["objects"]:
            if each["label"] == "head":
                each["properties"]["Placement"][3] += 5e-10
            if each["label"] == "LMP-0001 solid":
                each["properties"]["BoundBox"][0] += 1e-7

    done = built(project, version, FakeFreeCAD(change=nudged))

    assert (done.job.folder / ROLE).read_bytes() == DOCUMENT
    assert ROLE not in missing(done)


def _wrong_role(out_dir: Path) -> HookOutcome:
    (out_dir / "other.FCStd").write_bytes(DOCUMENT)
    copy = VerifiedArtifact("other.FCStd", "application/zip", "document", len(DOCUMENT), "0" * 64, DOCUMENT)
    return HookOutcome("pass", result={"output": {"label": "lamp-fdm", "objects": []}}, artifacts=(copy,))


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (lambda _out: host_failure("unselected", "no freecad provider is installed"), "the call failed"),
        (lambda _out: HookOutcome("unknown", "FreeCAD 1.1.4 isn't installed"), "coverage is unknown"),
        (
            lambda _out: HookOutcome("pass", result={"output": {"objects": []}}),
            "no output its contract accepts",
        ),
        (_wrong_role, "isn't a document with bytes at cad/lamp-fdm.FCStd"),
    ],
    ids=["call-failed", "unknown", "output-invalid", "wrong-role"],
)
def test_a_reply_that_isnt_a_credited_document_leaves_the_role_missing_and_the_receipt_due(
    lamp: tuple[World, str, pygit2.Oid], answer: Callable[[Path], HookOutcome | ProviderFailure], why: str
) -> None:
    project, version, _ = lamp

    done = built(project, version, FakeFreeCAD(answer=answer))

    (failed,) = [finding for finding in done.findings if finding.code == "build.document_failed"]
    assert why in failed.message
    assert not done.failed
    assert not (done.job.folder / ROLE).exists()
    assert ROLE in missing(done)
    assert ROLE not in receipt_roles(done)


def test_the_same_version_in_a_checkout_of_another_folder_name_plans_the_same_document_and_label(
    lamp: tuple[World, str, pygit2.Oid], tmp_path: Path
) -> None:
    """C-45: the name is the manifest's saved project path, never the folder the build runs in."""
    project, version, _ = lamp
    elsewhere = tmp_path / "another-checkout"
    pygit2.clone_repository(str(project.root), str(elsewhere))
    shutil.move(elsewhere / "lamp-fdm", elsewhere / "renamed")
    moved = open_project(elsewhere / "renamed", adopt_repository=True)
    assert isinstance(moved, Opened), moved
    freecad = FakeFreeCAD()

    done = built(moved, version, freecad)

    assert [scene.project for _, scene in freecad.asked] == ["lamp-fdm"]
    assert (done.job.folder / ROLE).read_bytes() == DOCUMENT


def test_a_project_saved_at_the_root_of_its_repository_plans_no_document_and_says_so(tmp_path: Path) -> None:
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    freecad = FakeFreeCAD()

    done = built(project, version, freecad)

    assert freecad.asked == []
    assert [finding.code for finding in done.findings] == ["build.document_refused", "output.missing"]
    assert not any(role.startswith("cad/") for role in missing(done))


def test_a_build_of_some_parts_sends_no_document(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, version, _ = lamp
    freecad = FakeFreeCAD()

    done = build_version(
        project.open(), MeasuringKernel(), BuildCall(version, new_ulid(), ["LMP-0001"]), freecad
    )

    assert isinstance(done, BuildDone)
    assert freecad.asked == []
    assert ROLE not in missing(done)


def test_a_part_whose_record_measures_no_solid_gives_no_document_request(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A kernel before protocol 2.11.0 writes no ``per_solid``: no tree checks the geometry, so nothing is sent."""
    project, version, _ = lamp
    freecad = FakeFreeCAD()

    done = build_version(project.open(), FakeKernel(), BuildCall(version, new_ulid()), freecad)

    assert isinstance(done, BuildDone)
    assert freecad.asked == []
    (refused,) = [finding for finding in done.findings if finding.code == "build.document_refused"]
    assert "breaks its contract" in refused.message
    assert ROLE in missing(done)
