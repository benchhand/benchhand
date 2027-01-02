# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A whole build's FreeCAD document (design-v8.7 §22, O26, C-45; M4.18, bead bhn-hdcaj.18).

The lamp is saved in the folder ``lamp-fdm`` of its repository, so its manifest records the project path
``lamp-fdm``. The kernel is ``test_build_job``'s stand-in, whose build records measure one solid per part and name the
part's STEP by its canonical entry, ``parts/<pn>.step``, with the STEP's sha256. The ``freecad`` provider is an
in-process stand-in for ``cad-app/document-export``: it writes a document at ``outDir/cad/<project>.FCStd`` and answers
with the tree of the scene it was sent and those measures, the document's sha256 as the bytes its readback read, or
with that tree changed or a reply wrong in one named way. The run of the real hook under FreeCAD is
``tests/test_acceptance_document.py``; the build through ``model.build``, the job service and a provider host is
``tests/api/test_build_tools.py``."""

from __future__ import annotations

import hashlib
import json
import math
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
    KernelBuildAssembleInput,
    KernelBuildPartsInput,
    KernelName,
)
from benchhand_contracts.models.report.report_schema import BuildReport
from benchhand_core.freecad.document_joints import frame_matrix
from benchhand_core.freecad.document_tree import expected_document_tree
from benchhand_core.kernel import build_documents, build_job
from benchhand_core.kernel.assemble_stage import HostKernel, KernelAssembly
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import ProviderFailure, calls
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.providers.connection import HookRequest
from benchhand_core.providers.diagnostics import host_failure
from benchhand_core.record.finding import Finding, error
from benchhand_core.report import INDEX_PATH, JSON_PATH, PDF_PATH, render_report
from benchhand_core.viewer import INDEX_PATH as VIEWER_PATH
from freecad.test_freecad_document_joints import moved_parent, turned
from git_support import LAMP_FDM
from project.save_support import H2D_TOML, World, saved, saving_failed_checks, world

from kernel.test_build_job import LAMP_PARTS, FakeKernel, step_of

RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
ROLE = "cad/lamp-fdm.FCStd"
BOX = [0.0, 0.0, 0.0, 10.0, 10.0, 15.0]
STALE_BOX = [0.0, 0.0, 0.0, 20.0, 20.0, 30.0]
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
DOCUMENT = b"PK\x03\x04 the FCStd of lamp-fdm\n"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def record_of(pn: str, step: str | None = None, box: list[float] = BOX, glb: str | None = None) -> bytes:
    """A build record of one solid, measured at ``box`` and the identity, as a kernel of protocol 2.11.0 writes, that
    names the STEP of sha256 ``step`` (by default the part's own, ``step_of(pn)``) at its canonical entry; ``"none"``
    lists no STEP. It names the GLB of sha256 ``glb``, by default the one ``FakeKernel`` writes."""
    outputs = [{"path": f"parts/{pn}.glb", "sha256": glb or sha256(f"glb of {pn}".encode())}]
    if step != "none":
        entry = {
            "path": f"parts/{pn}.step",
            "sha256": step or sha256(step_of(pn)),
            "step_data_sha256": "1" * 64,
        }
        outputs.insert(0, entry)
    record = {
        "pn": pn,
        "kernel": {"name": "cadquery", "version": "2.5.2"},
        "outputs": outputs,
        "metrics": {
            "volume_mm3": 1500.0,
            "solids": 1,
            "faces": 6,
            "bounds_mm": {"min": box[:3], "max": box[3:]},
            "per_solid": [{"bounds_mm": box, "pose": IDENTITY}],
        },
        "readback": {"valid": True, "solids_match": True, "agreement": "agree"},
        "glb": {"faces": 6, "edges_node": 1},
        "warnings": [],
    }
    return json.dumps(record).encode()


@dataclass
class MeasuringKernel(FakeKernel):
    """``FakeKernel`` whose build record of each part is a valid one that measures its one solid and names its STEP,
    but the records ``records`` replaces, by part number. ``edit`` runs on the staged source just before the
    ``assemble`` reply returns: an edit made after the build read its record."""

    records: dict[str, bytes] = field(default_factory=dict)
    edit: Callable[[Path], None] | None = None

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        reply = super().build_parts(kernel, out_dir, stage)
        artifacts = []
        for each in reply.artifacts:
            if each.role == "part-build":
                pn = each.name.split("/")[1]
                data = self.records.get(pn) or record_of(pn)
                each = replace(each, data=data, size=len(data), sha256=sha256(data))
            artifacts.append(each)
        return replace(reply, artifacts=tuple(artifacts))

    def build_assemble(
        self, kernel: KernelName, out_dir: Path, stage: KernelBuildAssembleInput
    ) -> KernelAssembly:
        reply = super().build_assemble(kernel, out_dir, stage)
        if self.edit is not None:
            self.edit(out_dir.parent / "source")
        return reply


def readback_of(scene: CadAppDocumentExportInput, box: list[float] = BOX) -> dict[str, Any]:
    """The tree a faithful document of ``scene`` reads back as, an echo of the scene it was sent: its parts' one
    solid each at ``box``."""
    pns = [part.pn for part in scene.parts]
    tree = expected_document_tree(scene, dict.fromkeys(pns, 1), None, {pn: [box] for pn in pns})
    output = tree.model_dump(mode="json", by_alias=True, exclude_none=True)
    for each in output["objects"]:
        each.setdefault("parent", None)  # null at the root, as the readback reports it
    return output


@dataclass
class FakeFreeCAD:
    """Answers ``cad-app/document-export`` with ``DOCUMENT`` at ``outDir/cad/<project>.FCStd``, the read-back tree of
    the scene it was sent, changed by ``change``, and ``DOCUMENT``'s sha256 as the bytes its readback read;
    ``answer`` replaces the whole answer. ``missing`` is why no supported FreeCAD serves the hook, None when one
    does."""

    change: Callable[[dict[str, Any]], None] | None = None
    answer: Callable[[Path], HookOutcome | ProviderFailure] | None = None
    box: list[float] = field(default_factory=lambda: list(BOX))
    asked: list[tuple[Path, CadAppDocumentExportInput]] = field(default_factory=list)
    missing: str | None = None

    def unserved(self) -> str | None:
        return self.missing

    def export_document(
        self, out_dir: Path, scene: CadAppDocumentExportInput
    ) -> HookOutcome | ProviderFailure:
        self.asked.append((out_dir, scene))
        if self.answer is not None:
            return self.answer(out_dir)
        name = f"cad/{scene.project}.FCStd"
        (out_dir / "cad").mkdir()
        (out_dir / name).write_bytes(DOCUMENT)
        output = readback_of(scene, self.box) | {"sha256": sha256(DOCUMENT)}
        if self.change is not None:
            self.change(output)
        copy = VerifiedArtifact(
            name, "application/zip", "document", len(DOCUMENT), sha256(DOCUMENT), DOCUMENT
        )
        return HookOutcome("pass", result={"output": output}, artifacts=(copy,))


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    found = world(tmp_path_factory.mktemp("lamp"), subfolder="lamp-fdm", lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


def built(
    project: World | Opened, version: str, freecad: FakeFreeCAD, kernel: MeasuringKernel | None = None
) -> BuildDone:
    opened = project if isinstance(project, Opened) else project.open()
    done = build_version(
        opened, kernel or MeasuringKernel(), BuildCall(version, new_ulid(), document=freecad)
    )
    assert isinstance(done, BuildDone), done
    return done


def missing(done: BuildDone) -> list[str]:
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    return next(each for each in checks if each["check"] == "outputs_present")["report"]["missing"]


def document_check(done: BuildDone) -> dict[str, Any]:
    """The one ``cad.document`` result of the build's ``checks.json`` (M4.21)."""
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    (found,) = [each for each in checks if each["check"] == "cad.document"]
    assert found["subject"] == "project"
    return found


SCOPE = (
    "FreeCAD both writes and reads the document, so its readback checks the document's structure, not its solids "
    "against the STEP files, and the document holds no TechDraw page"
)


def receipt_roles(done: BuildDone) -> dict[str, str]:
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    assert violations(RECEIPT, receipt) == []
    return {row["role"]: row["producer"] for row in receipt["outputs"]}


def codes(done: BuildDone) -> list[str]:
    """The build's codes, but ``kernel.reuse_unkeyed``: these builds are given no environment keys."""
    found = (*done.errors, *done.findings)
    return [finding.code for finding in found if finding.code != "kernel.reuse_unkeyed"]


def head_link(output: dict[str, Any]) -> dict[str, Any]:
    return next(each for each in output["objects"] if each["label"] == "head")


def assert_failed_with_no_document(done: BuildDone, code: str) -> None:
    """A dispatched export that isn't credited: the build fails with ``code`` and no receipt, and its parts and
    assembly keep their results."""
    assert done.failed
    assert code in [finding.code for finding in done.errors]
    assert not (done.job.folder / ROLE).exists()
    assert not (done.job.folder / "receipt.json").exists()
    assert ROLE in missing(done)
    assert {row["state"] for row in done.rows} == {"built"}
    assert done.assembly == "built"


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
    receipt = json.loads((done.job.folder / "receipt.json").read_bytes())
    (row,) = [row for row in receipt["outputs"] if row["role"] == ROLE]
    assert (row["sha256"], row["size"], row["producer"]) == (sha256(DOCUMENT), len(DOCUMENT), "freecad")
    assert ROLE not in missing(done)
    assert not done.failed
    assert codes(done) == ["output.missing"]
    check = document_check(done)
    assert (check["status"], check.get("reason")) == ("pass", None)
    assert check["message"] == f"{ROLE} reads back as the tree of its scene. {SCOPE}"


def test_a_host_with_no_supported_freecad_plans_no_document_and_cad_document_is_unknown_with_freecad_missing(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """Design-v8.7 §22, No FreeCAD: the locator finds none, so the build plans no document and sends nothing; the
    role is neither missing nor in the receipt, the build is whole, and ``cad.document`` is ``unknown`` with
    ``fcstd.freecad_missing``, which says why."""
    project, version, _ = lamp
    freecad = FakeFreeCAD(missing="FreeCAD can't be located: a host without FreeCAD")

    done = built(project, version, freecad)

    assert freecad.asked == []
    assert not done.failed
    assert ROLE not in missing(done)
    assert ROLE not in done.planned
    assert ROLE not in receipt_roles(done)
    assert not (done.job.folder / "document").exists()
    check = document_check(done)
    assert (check["status"], check["reason"]) == ("unknown", "fcstd.freecad_missing")
    assert check["message"] == (
        "the build plans no FreeCAD document: no supported FreeCAD serves cad-app/document-export on this host: "
        f"FreeCAD can't be located: a host without FreeCAD. {SCOPE}"
    )
    (gap,) = [finding for finding in done.findings if finding.code == "fcstd.freecad_missing"]
    assert gap.severity.value == "warning"


@pytest.mark.parametrize(
    ("edit", "saved_value"),
    [
        (
            lambda source: (source / "assembly.toml").write_text(
                (source / "assembly.toml")
                .read_text()
                .replace(
                    'pn = "LMP-0004"\nparent = "arm_sub"',
                    'pn = "LMP-0004"\nparent = "arm_sub"\nat = [5, 0, 0]',
                )
            ),
            lambda scene: next(each.at for each in scene.occurrences if each.id == "head") == [0.0, 0.0, 0.0],
        ),
        (
            lambda source: (source / "parts" / "LMP-0001" / "part.toml").write_text(
                (source / "parts" / "LMP-0001" / "part.toml")
                .read_text()
                .replace('title = "Base plate and pivot boss"', 'title = "Edited since"')
            ),
            lambda scene: scene.parts[0].title == "Base plate and pivot boss",
        ),
        (
            lambda source: (source / "materials.toml").write_text(
                (source / "materials.toml").read_text().replace("1.27", "2.5")
            ),
            lambda scene: (
                scene.parts[0].material is not None and scene.parts[0].material.density_g_cm3 == 1.27
            ),
        ),
    ],
    ids=["placement", "title", "material"],
)
def test_an_edit_of_the_staged_source_after_the_record_was_read_changes_neither_the_scene_nor_its_tree(
    lamp: tuple[World, str, pygit2.Oid],
    edit: Callable[[Path], None],
    saved_value: Callable[[CadAppDocumentExportInput], bool],
) -> None:
    """PR #1211 review r1 (P1): the document's input and its expected tree come from the one record the build read
    before any part ran. The staged source is edited after the assembly stage was sent, and the stand-in echoes the
    scene it got: the document holds the saved values, and is credited against the same tree."""
    project, version, _ = lamp
    freecad = FakeFreeCAD()

    done = built(project, version, freecad, MeasuringKernel(edit=edit))

    ((_, scene),) = freecad.asked
    assert saved_value(scene)
    assert not done.failed, done.errors
    assert (done.job.folder / ROLE).read_bytes() == DOCUMENT


@pytest.mark.parametrize("step", ["stale", "none"], ids=["stale-step", "no-step"])
def test_a_record_that_doesnt_name_this_builds_step_sends_no_document_request(
    lamp: tuple[World, str, pygit2.Oid], step: str
) -> None:
    """PR #1211 review r1 (P1): a schema-valid record of LMP-0001 from a differently sized STEP, or one that lists no
    STEP at all, measures no file of this build, so the stand-in, which would answer with the stale solid's box, is
    never asked, and the role is missing with no CAD row in the receipt."""
    project, version, _ = lamp
    stale = record_of(
        "LMP-0001", sha256(b"ISO-10303-21; a larger LMP-0001\n") if step == "stale" else "none", STALE_BOX
    )
    freecad = FakeFreeCAD(box=STALE_BOX)

    done = built(project, version, freecad, MeasuringKernel(records={"LMP-0001": stale}))

    assert freecad.asked == []
    (refused,) = [finding for finding in done.findings if finding.code == "build.document_refused"]
    assert "LMP-0001" in refused.message
    assert not any(role.startswith("cad/") for role in receipt_roles(done))
    assert ROLE in missing(done)


def test_a_document_whose_bytes_arent_the_ones_its_tree_was_read_from_fails_the_build(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1211 review r1 (P1): the read-back tree names the sha256 of the bytes it was read from, and the artifact
    the host copied is another file: no document is credited and the build gets no receipt."""
    project, version, _ = lamp

    def replaced(output: dict[str, Any]) -> None:
        output["sha256"] = sha256(b"PK\x03\x04 the document the readback read, replaced before its publish\n")

    done = built(project, version, FakeFreeCAD(change=replaced))

    assert_failed_with_no_document(done, "build.document_failed")
    (failed,) = [finding for finding in done.errors if finding.code == "build.document_failed"]
    assert "isn't the file its read-back tree was read from" in failed.message


def rotated(radians: float) -> list[float]:
    """The placement of a rotation by ``radians`` about [1, 1, 1], at the origin (Rodrigues)."""
    x = y = z = 1 / math.sqrt(3)
    cos, sin = math.cos(radians), math.sin(radians)
    more = 1 - cos
    return [
        cos + x * x * more, x * y * more - z * sin, x * z * more + y * sin, 0.0,
        y * x * more + z * sin, cos + y * y * more, y * z * more - x * sin, 0.0,
        z * x * more - y * sin, z * y * more + x * sin, cos + z * z * more, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]  # fmt: skip


def test_a_rotation_past_1e_9_rad_is_a_mismatch_though_no_matrix_entry_moves_1e_9(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1211 review r1 (P1): 1.4e-9 rad about [1, 1, 1] moves no entry of the identity by as much as 1e-9, and
    it is past M4.18's 1e-9 rad."""
    project, version, _ = lamp
    turned = rotated(1.4e-9)
    assert max(abs(a - b) for a, b in zip(turned, IDENTITY, strict=True)) < 1e-9

    done = built(
        project,
        version,
        FakeFreeCAD(change=lambda output: head_link(output)["properties"].update(Placement=turned)),
    )

    assert_failed_with_no_document(done, "build.document_mismatch")
    (mismatch,) = [finding for finding in done.errors if finding.code == "build.document_mismatch"]
    assert (mismatch.severity.value, mismatch.path) == ("error", ROLE)
    assert "head differ" in mismatch.message


def test_a_rotation_within_1e_9_rad_is_the_expected_one(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, version, _ = lamp

    done = built(
        project,
        version,
        FakeFreeCAD(change=lambda output: head_link(output)["properties"].update(Placement=rotated(0.9e-9))),
    )

    assert not done.failed, done.errors
    assert (done.job.folder / ROLE).read_bytes() == DOCUMENT


def test_a_document_whose_tree_differs_from_the_expected_one_fails_the_build_with_no_receipt(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp

    def shifted(output: dict[str, Any]) -> None:
        head_link(output)["properties"]["Placement"][3] += 1e-6

    done = built(project, version, FakeFreeCAD(change=shifted))

    assert_failed_with_no_document(done, "build.document_mismatch")


def test_a_stub_export_that_changes_one_label_fails_cad_document_with_tree_mismatch_naming_the_object(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """M4.21: the readback's ``head`` link is Labelled ``head moved``, so neither tree holds the other's object:
    ``cad.document`` fails with ``fcstd.tree_mismatch`` naming both Labels, and the document isn't published."""
    project, version, _ = lamp

    def relabelled(output: dict[str, Any]) -> None:
        head_link(output)["label"] = "head moved"

    done = built(project, version, FakeFreeCAD(change=relabelled))

    assert_failed_with_no_document(done, "build.document_mismatch")
    check = document_check(done)
    assert (check["status"], check["reason"]) == ("fail", "fcstd.tree_mismatch")
    assert check["message"] == (
        f"{ROLE} reads back as another tree than its scene's: head, head moved differ. {SCOPE}"
    )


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
    copy = VerifiedArtifact(
        "other.FCStd", "application/zip", "document", len(DOCUMENT), sha256(DOCUMENT), DOCUMENT
    )
    output = {"label": "lamp-fdm", "objects": [], "sha256": sha256(DOCUMENT)}
    return HookOutcome("pass", result={"output": output}, artifacts=(copy,))


def test_a_request_the_host_couldnt_send_leaves_the_role_missing_and_the_receipt_due(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """No ``freecad`` provider to lease: nothing was dispatched, so the build is whole and its document missing."""
    project, version, _ = lamp
    unsent = FakeFreeCAD(answer=lambda _out: host_failure("unselected", "no freecad provider is installed"))

    done = built(project, version, unsent)

    (failed,) = [finding for finding in done.findings if finding.code == "build.document_failed"]
    assert failed.severity.value == "warning"
    assert "wasn't sent" in failed.message
    assert not done.failed
    assert not (done.job.folder / ROLE).exists()
    assert ROLE in missing(done)
    assert ROLE not in receipt_roles(done)


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (lambda _out: HookOutcome("unknown", "FreeCAD 1.1.4 isn't installed"), "has the coverage unknown"),
        (
            lambda _out: HookOutcome("pass", result={"output": {"objects": []}}),
            "no output its contract accepts",
        ),
        (_wrong_role, "isn't a document with bytes at cad/lamp-fdm.FCStd"),
    ],
    ids=["unknown", "output-invalid", "wrong-role"],
)
def test_a_reply_to_a_sent_request_that_isnt_a_credited_document_fails_the_build(
    lamp: tuple[World, str, pygit2.Oid], answer: Callable[[Path], HookOutcome | ProviderFailure], why: str
) -> None:
    """Design §22, Refusal: an export refused after dispatch leaves its planned role empty, so the build fails."""
    project, version, _ = lamp

    done = built(project, version, FakeFreeCAD(answer=answer))

    assert_failed_with_no_document(done, "build.document_failed")
    (failed,) = [finding for finding in done.errors if finding.code == "build.document_failed"]
    assert why in failed.message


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


def test_a_fresh_init_at_the_root_of_its_repository_names_its_document_after_its_project_id(
    tmp_path: Path,
) -> None:
    """Lead ruling D12 (bead bhn-mwgjv): an init in a folder with no repository makes the repository there, so the
    project is at its root and its manifest records ``.``. Its document takes the ``[project] id`` that init wrote,
    as its role ``cad/<id>.FCStd`` and its Label, and never the folder's name."""
    folder = tmp_path / "fresh"
    shutil.copytree(LAMP_FDM, folder, ignore=shutil.ignore_patterns("__pycache__"))
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened
    assert opened.project_path == "."
    library = tmp_path / "config" / "benchhand"
    library.mkdir(parents=True)
    (library / "machines.toml").write_bytes(H2D_TOML)
    project = World(folder, folder, library)
    version = saved(project.save("the lamp")).version
    freecad = FakeFreeCAD()

    done = built(project, version, freecad)

    assert [scene.project for _, scene in freecad.asked] == [opened.project_id]
    role = f"cad/{opened.project_id}.FCStd"
    assert (done.job.folder / role).read_bytes() == DOCUMENT
    assert "build.document_refused" not in codes(done)
    assert not any(each.startswith("cad/") for each in missing(done))
    assert document_check(done)["status"] == "pass"


def _named_folder(tmp_path: Path, name: str) -> tuple[World, str]:
    project = world(tmp_path, subfolder=name, lamp=True)
    return project, saved(project.save("the lamp")).version


@pytest.mark.parametrize(
    "name",
    ["q" * 128, "\U0001d538" * 56 + "aaa"],
    ids=["128-characters", "227-bytes"],
)
def test_a_project_folder_name_at_the_limits_names_the_document_and_is_sent(
    tmp_path: Path, name: str
) -> None:
    assert (len(name), len(name.encode())) in ((128, 128), (59, 227))
    project, version = _named_folder(tmp_path, name)
    freecad = FakeFreeCAD()

    done = built(project, version, freecad)

    assert [scene.project for _, scene in freecad.asked] == [name]
    assert (done.job.folder / f"cad/{name}.FCStd").read_bytes() == DOCUMENT
    assert "build.document_refused" not in codes(done)


@pytest.mark.parametrize(
    ("name", "measure"),
    [
        ("q" * 129, "129 characters, past the 128"),
        ("\U0001d538" * 56 + "aaaa", "228 bytes, past the 227"),
    ],
    ids=["129-characters", "228-bytes"],
)
def test_a_project_folder_name_past_a_limit_has_no_document_and_the_finding_names_its_length(
    tmp_path: Path, name: str, measure: str
) -> None:
    project, version = _named_folder(tmp_path, name)
    freecad = FakeFreeCAD()

    done = built(project, version, freecad)

    (refused,) = [each for each in done.findings if each.code == "build.document_refused"]
    assert measure in refused.message
    assert freecad.asked == []
    assert not any(each.startswith("cad/") for each in receipt_roles(done))


def test_a_part_whose_material_isnt_in_materials_toml_sends_no_request_and_keeps_the_receipt(
    tmp_path: Path,
) -> None:
    """A process plugin's built-in material: the record has no name and density for it, so the scene isn't sent
    (before dispatch), the role is missing and the build keeps its receipt."""
    project = world(tmp_path, subfolder="lamp-fdm", lamp=True)
    part = project.folder / "parts" / "LMP-0001" / "part.toml"
    part.write_text(part.read_text().replace('material = "petg"', 'material = "pla"'))
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        version = saved(project.save("a built-in material")).version
    freecad = FakeFreeCAD()

    done = built(project, version, freecad)

    assert freecad.asked == []
    (refused,) = [finding for finding in done.findings if finding.code == "build.document_refused"]
    assert "pla" in refused.message
    assert not done.failed
    assert ROLE in missing(done)
    assert ROLE not in receipt_roles(done)


def test_a_build_of_some_parts_sends_no_document(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, version, _ = lamp
    freecad = FakeFreeCAD()

    done = build_version(
        project.open(), MeasuringKernel(), BuildCall(version, new_ulid(), ["LMP-0001"], document=freecad)
    )

    assert isinstance(done, BuildDone)
    assert freecad.asked == []
    assert ROLE not in missing(done)
    check = document_check(done)
    assert (check["status"], check["reason"]) == ("unknown", "check.not_run")


def test_a_part_titled_so_that_its_app_part_has_its_solids_label_is_a_label_collision_and_sends_no_request(
    tmp_path: Path,
) -> None:
    """C-46: ``LMP-0004`` titled ``solid`` makes its App::Part's Label ``LMP-0004 solid``, its one solid's too. The
    build sends no request, says so with ``fcstd.label_collision`` naming both objects, and keeps its receipt."""
    project = world(tmp_path, subfolder="lamp-fdm", lamp=True)
    part = project.folder / "parts" / "LMP-0004" / "part.toml"
    part.write_text(part.read_text().replace('title = "Lamp head housing"', 'title = "solid"'))
    version = saved(project.save("a part titled solid")).version
    freecad = FakeFreeCAD()

    done = built(project, version, freecad)

    assert freecad.asked == []
    assert codes(done) == ["fcstd.label_collision", "output.missing"]
    (collision,) = [finding for finding in done.findings if finding.code == "fcstd.label_collision"]
    assert (collision.severity.value, collision.message) == (
        "warning",
        "the build has no FreeCAD document: the App::Part in 'Make' and the Part::Feature in 'LMP-0004 solid' "
        "both have the Label 'LMP-0004 solid', which FreeCAD would give one of them with a suffix",
    )
    assert not done.failed
    assert not (done.job.folder / "document").exists()
    assert not (done.job.folder / ROLE).exists()
    assert ROLE in missing(done)
    assert ROLE not in receipt_roles(done)
    assert {row["state"] for row in done.rows} == {"built"}
    check = document_check(done)
    assert (check["status"], check["reason"]) == ("fail", "fcstd.label_collision")
    assert check["message"] == f"{collision.message}. {SCOPE}"


def test_a_part_whose_record_measures_no_solid_gives_no_document_request(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A kernel before protocol 2.11.0 writes no ``per_solid``: no tree checks the geometry, so nothing is sent."""
    project, version, _ = lamp
    freecad = FakeFreeCAD()

    done = build_version(project.open(), FakeKernel(), BuildCall(version, new_ulid(), document=freecad))

    assert isinstance(done, BuildDone)
    assert freecad.asked == []
    (refused,) = [finding for finding in done.findings if finding.code == "build.document_refused"]
    assert "breaks its contract" in refused.message
    assert ROLE in missing(done)


def _after_checks(monkeypatch: pytest.MonkeyPatch, change: Callable[[Path], None]) -> None:
    """Run ``change`` on the job's folder just after the build publishes ``checks.json``: the seam is
    ``test_build_core_checks``'s, the last point before the receipt recheck."""
    publish = build_job.publish_in_job

    def then_change(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            change(job.folder)
        return published

    monkeypatch.setattr(build_job, "publish_in_job", then_change)


def _removed(folder: Path) -> None:
    (folder / ROLE).unlink()


def _read(folder: Path) -> None:
    (folder / ROLE).read_bytes()


def _replaced(folder: Path) -> None:
    (folder / ROLE).unlink()
    (folder / ROLE).write_bytes(b"PK\x03\x04 another writer's save\n")


def _unreadable_page(measured: Callable[..., Any]) -> Callable[[Any, Any], Any]:
    """The measurement that finds the report's page replaced first, so the build is due no receipt."""

    def replacing(job: Any, plan: Any) -> Any:
        page = job.folder / "report" / "index.html"
        if page.exists():
            page.write_bytes(b"<html>another writer's page</html>")
        return measured(job, plan)

    return replacing


@pytest.mark.parametrize("change", [_removed, _replaced], ids=["removed", "replaced"])
@pytest.mark.parametrize("receipt_due", [True, False], ids=["receipt-due", "no-receipt-due"])
def test_a_document_removed_or_replaced_after_checks_json_withdraws_the_cad_document_pass(
    lamp: tuple[World, str, pygit2.Oid],
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[Path], None],
    receipt_due: bool,
) -> None:
    """PR #1470 review r1 (P0): the FCStd is measured and credited, then another writer removes or replaces it after
    ``checks.json`` is written. The build's recheck finds it, so no receipt names it, and neither ``checks.json`` nor
    the build's own checks hold the ``cad.document`` pass: each reads unknown with ``build.output_changed``. A build
    due no receipt (its report's page is replaced first) is rechecked for the document too."""
    project, version, _ = lamp
    if not receipt_due:
        monkeypatch.setattr(build_job, "_measured", _unreadable_page(build_job._measured))  # noqa: SLF001
    _after_checks(monkeypatch, change)

    done = built(project, version, FakeFreeCAD())

    assert done.failed
    assert not (done.job.folder / "receipt.json").exists()
    assert ROLE in missing(done)
    written = document_check(done)
    [returned] = [each for each in done.checks if each.check == "cad.document"]
    assert (written["status"], written.get("reason")) == ("unknown", "build.output_changed")
    assert (returned.status.value, returned.reason) == ("unknown", "build.output_changed")
    assert "measured" not in written
    assert ROLE in written["message"]
    assert {each.check: each.status.value for each in done.checks}["outputs_present"] == "fail"


def test_a_document_still_the_published_bytes_after_checks_json_keeps_the_cad_document_pass(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The withdrawal is for a document the recheck found changed: one it finds as published keeps its pass."""
    project, version, _ = lamp
    _after_checks(monkeypatch, _read)

    done = built(project, version, FakeFreeCAD())

    assert not done.failed
    assert document_check(done)["status"] == "pass"
    assert (done.job.folder / "receipt.json").exists()


@pytest.mark.parametrize("change", [_removed, _replaced], ids=["removed", "replaced"])
def test_a_document_lost_after_checks_json_with_a_receipt_due_leaves_no_pass_of_it_in_the_report(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch, change: Callable[[Path], None]
) -> None:
    """Bead bhn-vuawl: the FCStd is removed or replaced just after ``checks.json``, with a receipt due. The late
    recheck withdraws the ``cad.document`` pass, and the report the build published before is rendered again from
    the corrected results: ``report.json`` reads the document unknown with ``build.output_changed``, and its page
    and its PDF are that report's render, never the first one's pass."""
    project, version, _ = lamp
    _after_checks(monkeypatch, change)

    done = built(project, version, FakeFreeCAD())

    assert not (done.job.folder / "receipt.json").exists()
    files = {role: (done.job.folder / role).read_bytes() for role in (JSON_PATH, INDEX_PATH, PDF_PATH)}
    report = BuildReport.model_validate_json(files[JSON_PATH])
    assert report.document is not None
    assert (report.document.status.value, report.document.reason) == ("unknown", "build.output_changed")
    rendered = render_report(report)
    assert {role: rendered[role] == data for role, data in files.items()} == dict.fromkeys(files, True)


def _foreign_pages(measured: Callable[..., Any]) -> Callable[[Any, Any], Any]:
    """The measurement that finds the viewer's page and the report's replaced first, so the build is due no receipt."""

    def replacing(job: Any, plan: Any) -> Any:
        for role in (VIEWER_PATH, INDEX_PATH):
            (job.folder / role).write_bytes(f"<html>another writer's {role}</html>".encode())
        return measured(job, plan)

    return replacing


def test_a_report_rendered_again_after_a_late_loss_leaves_each_file_another_writer_replaced_as_it_is(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1489 review r1 (P0): another writer replaces the viewer's page and the report's before the measurement,
    then the FCStd is removed after ``checks.json``. The report is rendered again from the corrected results, but
    only into the files this build still holds: both pages the measurement found changed stay byte for byte, and
    ``report.json`` reads the document unknown with ``build.output_changed``."""
    project, version, _ = lamp
    monkeypatch.setattr(build_job, "_measured", _foreign_pages(build_job._measured))  # noqa: SLF001
    _after_checks(monkeypatch, _removed)

    done = built(project, version, FakeFreeCAD())

    assert {role: (done.job.folder / role).read_bytes() for role in (VIEWER_PATH, INDEX_PATH)} == {
        role: f"<html>another writer's {role}</html>".encode() for role in (VIEWER_PATH, INDEX_PATH)
    }
    report = BuildReport.model_validate_json((done.job.folder / JSON_PATH).read_bytes())
    assert report.document is not None
    assert (report.document.status.value, report.document.reason) == ("unknown", "build.output_changed")


def test_a_report_whose_pdf_cant_be_put_again_after_a_late_loss_leaves_no_file_of_the_old_report(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1489 review r1 (P0): the FCStd is removed after ``checks.json``, and the report rendered again from the
    corrected results can't be put at ``report/report.pdf``. The build gives the refusal, and no file of the first
    report stays to show the ``cad.document`` pass it withdrew: the PDF is gone, and each file put before it is the
    corrected render."""
    project, version, _ = lamp
    _after_checks(monkeypatch, _removed)
    publish_file = build_documents.publish_in_job
    jobs: list[Any] = []
    put: list[str] = []

    def refusing(job: Any, relative: str, data: bytes) -> Any:  # the first PDF is put, the second refused
        jobs.append(job)
        if relative == PDF_PATH and relative in put:
            return error("build.path_refused", relative, f"{relative} can't be put")
        put.append(relative)
        return publish_file(job, relative, data)

    monkeypatch.setattr(build_documents, "publish_in_job", refusing)

    done = build_version(
        project.open(), MeasuringKernel(), BuildCall(version, new_ulid(), document=FakeFreeCAD())
    )

    assert isinstance(done, Finding)
    assert (done.code, done.path) == ("build.path_refused", PDF_PATH)
    folder = jobs[0].folder
    assert not (folder / PDF_PATH).exists()
    report = BuildReport.model_validate_json((folder / JSON_PATH).read_bytes())
    assert report.document is not None
    assert (report.document.status.value, report.document.reason) == ("unknown", "build.output_changed")
    assert (folder / INDEX_PATH).read_bytes() == render_report(report)[INDEX_PATH]
    assert not (folder / "receipt.json").exists()


def test_a_kill_while_the_report_is_rendered_again_leaves_no_report_showing_the_withdrawn_document_pass(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1489 delta review, P0: the FCStd is removed after ``checks.json``, and the build is killed while the
    report is rendered again. The first report is retired before that render starts, so no file of it stays at
    ``report.json``, ``report/index.html`` or ``report.pdf`` to show the ``cad.document`` pass the build withdrew:
    at worst the build has no report."""
    project, version, _ = lamp
    _after_checks(monkeypatch, _removed)
    render = build_documents._rendered  # noqa: SLF001
    jobs: list[Any] = []

    def killed(job: Any, inputs: Any) -> Any:
        jobs.append(job)
        if len(jobs) == 3:  # the first render, the one the measurement leaves, then the late recheck's
            raise KeyboardInterrupt
        return render(job, inputs)

    monkeypatch.setattr(build_documents, "_rendered", killed)

    with pytest.raises(KeyboardInterrupt):
        build_version(
            project.open(), MeasuringKernel(), BuildCall(version, new_ulid(), document=FakeFreeCAD())
        )

    assert len(jobs) == 3
    assert [role for role in (JSON_PATH, INDEX_PATH, PDF_PATH) if (jobs[0].folder / role).exists()] == []
    assert not (jobs[0].folder / "receipt.json").exists()


def test_a_document_changed_after_it_was_published_fails_the_build_and_stays_as_it_is(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The FCStd is measured against the very bytes the build published: one another writer replaced before the
    measurement gets no credit and no receipt, and the build leaves that file as it found it, never unlinked."""
    project, version, _ = lamp
    other = b"PK\x03\x04 another writer's save\n"
    measured = build_job._measured  # noqa: SLF001 - the one measurement, just after the FCStd is published

    def replacing(job: Any, plan: Any) -> Any:
        target = job.folder / ROLE
        if target.exists():
            target.unlink()
            target.write_bytes(other)
        return measured(job, plan)

    monkeypatch.setattr(build_job, "_measured", replacing)

    done = built(project, version, FakeFreeCAD())

    assert done.failed
    (changed,) = [finding for finding in done.errors if finding.code == "build.output_changed"]
    assert changed.path == ROLE
    assert not (done.job.folder / "receipt.json").exists()
    assert (done.job.folder / ROLE).read_bytes() == other
    assert ROLE in missing(done)


def test_a_document_reply_past_1_gib_is_refused_before_the_host_copies_a_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1211 review r1 (P2): the host caps a ``cad-app/document-export`` reply at the bound of its one document,
    1 GiB in all, whatever the provider declares, before it copies any of it; 1 GiB exactly passes to the copy."""
    copied: list[int] = []
    real = calls.verify_artifacts

    def counting(root: str, found: list[dict[str, Any]]) -> tuple[VerifiedArtifact, ...]:
        copied.append(1)
        return real(root, found)

    monkeypatch.setattr(calls, "verify_artifacts", counting)
    out_dir = str(tmp_path)
    document = {
        "path": f"{out_dir}/cad/lamp-fdm.FCStd",
        "mediaType": "application/zip",
        "role": "document",
        "bytes": (1 << 30) + 1,
        "sha256": "0" * 64,
    }
    halves = [
        {**document, "bytes": 1 << 29},
        {**document, "path": f"{out_dir}/other", "bytes": (1 << 29) + 1},
    ]
    unsized = {key: value for key, value in document.items() if key != "bytes"}
    request = HookRequest("cad-app", "document-export", {"outDir": out_dir})

    for entries in ([document], halves, [unsized]):
        outcome = calls.outcome_of({"coverage": {"status": "pass"}, "artifacts": entries}, request)
        assert outcome.failure is not None
        assert (outcome.failure.code, outcome.coverage) == ("freecad.document_too_large", "unknown")
    assert copied == []
    calls.outcome_of({"coverage": {"status": "pass"}, "artifacts": [{**document, "bytes": 1 << 30}]}, request)
    assert copied == [1]


# ---- The joints (design-v8.7 §22; M4.19, bead bhn-hdcaj.19) ------------------------------------------------------

REVOLUTE = "j-003 revolute"


def revolute(output: dict[str, Any]) -> dict[str, Any]:
    return next(each for each in output["objects"] if each["label"] == REVOLUTE)["properties"]


def assert_mismatch_in_the_revolute_joint(done: BuildDone) -> None:
    assert_failed_with_no_document(done, "build.document_mismatch")
    (mismatch,) = [finding for finding in done.errors if finding.code == "build.document_mismatch"]
    assert f"{REVOLUTE} differ" in mismatch.message


@pytest.fixture(scope="module")
def moved_lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str]:
    """The lamp with ``upper-link``, ``j-003``'s parent, at [10, 20, 30] turned +90° about +Z, saved."""
    source = moved_parent(tmp_path_factory.mktemp("moved-source"))
    found = world(tmp_path_factory.mktemp("moved"), subfolder="lamp-fdm", source=source)
    return found, saved(found.save("the moved lamp")).version


def test_a_document_whose_joint_frames_ignore_their_parents_placement_fails_the_build_with_no_receipt(
    moved_lamp: tuple[World, str],
) -> None:
    """PR #1263 review r1 (P0): a readback of ``j-003``'s frames at the record's [360, 0, 40] about [0, 1, 0], as if
    they were world coordinates, though its parent ``upper-link`` is moved and turned, is no document. The frames at
    [10, 380, 70] about [-1, 0, 0] are: the control."""
    project, version = moved_lamp
    raw = frame_matrix([360, 0, 40], [0, 1, 0], "j-003")

    def at_raw_values(output: dict[str, Any]) -> None:
        revolute(output).update(Frame1=raw, Frame2=list(raw))

    seen: list[dict[str, Any]] = []
    faithful = built(project, version, FakeFreeCAD(change=lambda output: seen.append(revolute(output))))

    assert not faithful.failed, faithful.errors
    assert [round(seen[0]["Frame2"][index], 9) for index in (3, 7, 11, 2, 6, 10)] == [10, 380, 70, -1, 0, 0]
    assert_mismatch_in_the_revolute_joint(built(project, version, FakeFreeCAD(change=at_raw_values)))


def test_a_document_whose_second_joint_frame_alone_turns_about_its_axis_fails_the_build_with_no_receipt(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1263 review r1 (P1): ``j-003``'s ``Frame2`` turned 30° about its own +Z, the ±45° limits unchanged, with
    matching artifact and readback digests, moves FreeCAD's zero of the joint. Both frames turned together, with the marker at
    them, don't: the control."""
    project, version, _ = lamp

    def turn(*names: str) -> Callable[[dict[str, Any]], None]:
        def change(output: dict[str, Any]) -> None:
            joint = revolute(output)
            for name in names:
                joint[name] = turned(joint[name], [0.0, 1.0, 0.0], math.radians(30))
            if names == ("Frame1", "Frame2"):  # the marker is at the joint's frames, so it turns with them
                marker = next(each for each in output["objects"] if each["label"] == "j-003 frame")[
                    "properties"
                ]
                marker["Placement"] = turned(marker["Placement"], [0.0, 1.0, 0.0], math.radians(30))

        return change

    assert_mismatch_in_the_revolute_joint(built(project, version, FakeFreeCAD(change=turn("Frame2"))))
    both = built(project, version, FakeFreeCAD(change=turn("Frame1", "Frame2")))
    assert not both.failed, both.errors
    assert (both.job.folder / ROLE).read_bytes() == DOCUMENT


def test_a_document_whose_construction_marker_alone_turns_about_its_axis_fails_the_build_with_no_receipt(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1273 review r1 (P1): ``j-003 frame`` turned 180° about its own +Z, ``Frame1`` and ``Frame2`` unchanged, with
    matching digests, is a marker that isn't at its joint's frame (§22). All three turned together are: the control,
    M4.19's allowance for a shared turn."""
    project, version, _ = lamp
    marker = "j-003 frame"

    def turn(*names: str) -> Callable[[dict[str, Any]], None]:
        def change(output: dict[str, Any]) -> None:
            joint = revolute(output)
            for name in names:
                if name != marker:
                    joint[name] = turned(joint[name], [0.0, 1.0, 0.0], math.pi)
            if marker in names:
                placed = next(each for each in output["objects"] if each["label"] == marker)["properties"]
                placed["Placement"] = turned(placed["Placement"], [0.0, 1.0, 0.0], math.pi)

        return change

    alone = built(project, version, FakeFreeCAD(change=turn(marker)))

    assert_failed_with_no_document(alone, "build.document_mismatch")
    (mismatch,) = [finding for finding in alone.errors if finding.code == "build.document_mismatch"]
    assert f"{marker} differ" in mismatch.message
    together = built(project, version, FakeFreeCAD(change=turn(marker, "Frame1", "Frame2")))
    assert not together.failed, together.errors
    assert (together.job.folder / ROLE).read_bytes() == DOCUMENT
    assert (together.job.folder / "receipt.json").exists()


@pytest.mark.parametrize(
    "properties", [{"Suppressed": True}, {"Detach2": False}], ids=["suppressed", "frame-2-attached"]
)
def test_a_document_whose_joint_is_suppressed_or_has_an_attached_frame_fails_the_build_with_no_receipt(
    lamp: tuple[World, str, pygit2.Oid], properties: dict[str, Any]
) -> None:
    """PR #1263 review r1 (P1): the joint keeps every other value, and the digests match."""
    project, version, _ = lamp

    done = built(project, version, FakeFreeCAD(change=lambda output: revolute(output).update(properties)))

    assert_mismatch_in_the_revolute_joint(done)


# ---- the real HostKernel.export_document, which the cases above and in api/test_build_tools.py replace ---------

SCENE = {
    "project": "lamp-fdm",
    "version": {"name": "0.1.0", "commit": "3f2a9c1e7b5d4086a1c2e3f4051627384950a1b2"},
    "parts": [{"pn": "LMP-0001", "title": "Base", "supply": "make", "step": "/job/step/LMP-0001.step"}],
    "subassemblies": [],
    "occurrences": [],
    "joints": [],
}


def test_the_document_export_is_sent_to_the_freecad_provider_as_the_dumped_scene_below_the_job_folder(
    tmp_path: Path,
) -> None:
    sent: list[tuple[str, Path, dict[str, Any], str]] = []
    reply = HookOutcome("pass")

    class Recording(HostKernel):
        def request(  # type: ignore[override]
            self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build"
        ) -> HookOutcome:
            sent.append((name, out_dir, dict(stage), hook))
            return reply

    kernel = Recording(None, None, lambda: False)  # type: ignore[arg-type]  # request never reaches the host

    outcome = kernel.export_document(tmp_path, CadAppDocumentExportInput.model_validate(SCENE))

    assert outcome is reply
    assert sent == [("freecad", tmp_path, SCENE, "cad-app/document-export")]
