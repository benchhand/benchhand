# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved lamp-fdm built through a job directory (design-v8.7 §5 Build, §3 Build tree; M3.7, bead bhn-ni4ib.8).

The kernel is an in-process stand-in for the ``kernel/build`` hook: it answers each requested part with a pass and
one STEP artifact, as the host gives a verified one, or fails the parts a test names. What the build writes into
the job directory, its STEP roles, ``checks.json`` and ``receipt.json``, is read back and checked against the
generated contracts. The end-to-end run through the real provider host is ``api/test_build_tools.py``."""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import math
import os
import struct
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_contracts import Finding, violations
from benchhand_contracts.models.provider.protocol_schema import (
    ExportTree,
    ExportTreeNode,
    KernelBuildAssembleInput,
    KernelBuildAssembleOutput,
    KernelBuildPartsInput,
    KernelBuildPartsOutput,
    KernelInterferenceInput,
    KernelInterferenceOutput,
    KernelJointSweepInput,
    KernelJointSweepOutput,
    KernelMountDistanceInput,
    KernelMountDistanceOutput,
    KernelName,
    KernelToolReachInput,
    KernelToolReachOutput,
)
from benchhand_core.kernel import build_documents, build_job
from benchhand_core.kernel.assemble_stage import KernelAssembly
from benchhand_core.kernel.build_job import BuildCall, BuildDone, KernelParts, build_version
from benchhand_core.kernel.interference_stage import KernelInterference, interference_of
from benchhand_core.kernel.mount_stage import KernelMount, mount_of
from benchhand_core.kernel.reach_stage import KernelReach, reach_of
from benchhand_core.kernel.scene import Built, load_scene
from benchhand_core.kernel.sweep_stage import KernelSweep, sweep_of
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.artifacts import VerifiedArtifact, verify_artifacts
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.record.finding import error
from benchhand_core.report import ReportRefusedError
from benchhand_core.viewer import render_viewer, scene_joints, scene_marks
from project.save_support import World, saved, saving_failed_checks, world
from viewer.glb_support import TAMPERED, scene_glb

CHECKS = "https://benchhand.dev/contracts/store/checks.schema.json"
RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
REPORT = "https://benchhand.dev/contracts/report/report.schema.json"
LAMP_BOM = ["LMP-0001", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
"""The lamp's BOM roll-up: every placed part but LMP-0003, the scene's context part."""
LAMP_PARTS = ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
MADE = ["LMP-0001", "LMP-0004"]
"""The lamp's made parts: the plan has a STEP role for each, and the scene's other parts stay in the kernel's folder."""
SCENE_STEP = "kernel/cadquery/parts/LMP-0003/part.step"
"""The STEP of LMP-0003, a part with a model that isn't made: it stays in its kernel's folder."""
DOCUMENTS = [
    "viewer/index.html",
    "report/report.json",
    "report/index.html",
    "report/report.pdf",
    "report/bom.csv",
]
"""The viewer's page and the report's files, its BOM CSV among them, which the core renders and publishes for a
build with an assembly."""
RECEIPT_ROLES = [
    *(f"step/{pn}.step" for pn in MADE),
    "step/product.step",
    "viewer/index.html",
    "viewer/product.glb",
    *DOCUMENTS[1:],
    *(f"kernel/cadquery/parts/{pn}/part.step" for pn in LAMP_PARTS if pn not in MADE),
    *(f"kernel/cadquery/parts/{pn}/features.json" for pn in LAMP_PARTS),
    *(f"kernel/cadquery/parts/{pn}/part.glb" for pn in LAMP_PARTS),
    "assemble/models/assembly/scene.step",
    "assemble/models/assembly/scene.glb",
]
"""The receipt's outputs of a build of every lamp part: the made parts' STEP roles, the product STEP and GLB the
assemble stage wrote with the viewer's page and the report the core rendered, in the plan's order, then each other
part's STEP in its kernel's folder, the evidence it built, then each part's features document and GLB in its kernel's
folder, then the scene STEP and GLB in the assemble stage's folder, the stage's evidence."""
ASSEMBLED = {
    "productStep": "product-step",
    "sceneStep": "scene-step",
    "productGlb": "product-glb",
    "sceneGlb": "scene-glb",
}
"""The role of each output of an ``assemble`` request, as the kernel provider lists its artifacts."""


_WRONG_GLB: dict[str, dict[str, Any]] = {
    "short-bin": {"short_bin": True},
    "gltf-1-asset": {"asset": "1.0"},
    "external-buffer": {"external": True},
}
"""The scene GLBs the fake kernel gives that the viewer refuses, each otherwise whole, with every length right."""


def step_of(pn: str) -> bytes:
    return f"ISO-10303-21; the STEP of {pn}\n".encode()


def glb_of(text: str, *, short_bin: bool = False, asset: str = "2.0", external: bool = False) -> bytes:
    """A whole GLB 2.0 file of one triangle, a mesh a loader reads from its binary chunk, whose JSON names ``text``.
    With ``short_bin`` the binary chunk declares more bytes than the file holds after it, and the outer length is
    still the file's own: a GLB whose mesh can't be read. ``asset`` is the JSON's glTF asset version. With
    ``external`` the triangle's only buffer is the file ``mesh.bin`` beside it, and the GLB has no binary chunk;
    every length is still right."""
    blob = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    document = {
        "asset": {"version": asset},
        "extras": {"of": text},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "LMP-0001", "mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0, 0, 0],
                "max": [1, 1, 0],
            }
        ],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(blob)}],
        "buffers": [{"byteLength": len(blob), **({"uri": "mesh.bin"} if external else {})}],
    }
    data = json.dumps(document).encode()
    data += b" " * (-len(data) % 4)
    declared = len(blob) + (64 if short_bin else 0)
    body = struct.pack("<I", len(data)) + b"JSON" + data
    if not external:
        body += struct.pack("<I", declared) + b"BIN\0" + blob
    return b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body


def assembled_of(key: str) -> bytes:
    """The file the fake kernel writes for ``key``: text, and for the product GLB a whole GLB of one triangle. The
    scene GLB is the scene's own, marked as the kernel marks it (:func:`lamp_scene_glb`)."""
    text = f"the {key} of the assembly\n"
    return glb_of(text) if key == "productGlb" else text.encode()


LAMP_PAIRS = [
    "base+base-bushing",
    "base+upper-link",
    "base+head",
    "base+head-bushing",
    "base+head-insert",
    "base-bushing+upper-link",
    "base-bushing+head",
    "base-bushing+head-bushing",
    "base-bushing+head-insert",
    "upper-link+head",
    "upper-link+head-bushing",
    "upper-link+head-insert",
    "head+head-bushing",
    "head+head-insert",
    "head-bushing+head-insert",
]
"""Each pair of the lamp's six placed occurrences, in scene order: the subjects of its ``no_interference``."""


def _lamp_export(project: World) -> ExportTree:
    """The lamp's trees and joints, as the build sends them to the ``assemble`` stage."""
    built = load_scene(project.folder, "assembly")
    assert isinstance(built, Built), built
    return built.tree


def _lamp_tree(project: World) -> ExportTreeNode:
    """The lamp's scene tree, as the build sends it to the ``assemble`` stage."""
    return _lamp_export(project).scene


def lamp_scene_glb(project: World) -> bytes:
    """The scene GLB the fake kernel writes for the lamp's scene tree and joints."""
    tree = _lamp_export(project).model_dump(mode="json", by_alias=True, exclude_none=True)
    return scene_glb(tree["scene"], joints=tree.get("joints", ()))


ROLES = {"step": "step", "glb": "glb", "record": "part-build", "features": "features"}
"""The role of each output a ``parts`` request names, as the kernel provider lists its artifacts."""


def artifact(out_dir: Path, path: str, role: str, data: bytes) -> VerifiedArtifact:
    """The verified copy the host gives of a file the provider wrote at ``path``, below ``out_dir``, written there
    as the provider writes it."""
    name = Path(path).relative_to(out_dir).as_posix()
    (out_dir / name).parent.mkdir(parents=True, exist_ok=True)
    (out_dir / name).write_bytes(data)
    return VerifiedArtifact(
        name, "application/octet-stream", role, len(data), hashlib.sha256(data).hexdigest(), data
    )


@dataclass
class FakeKernel:
    """Passes every part it is asked for with a verified artifact at each destination its request names, the STEP's
    bytes ``step_of(pn)``, except the parts of ``failing``, and records each stage it was sent. It answers an
    ``assemble`` stage with the four files at their destinations, ``assembled_of(key)``, unless ``assembly`` names a
    way it goes wrong: ``fail``, a failed call; ``elsewhere``, the product STEP written at another name; ``text-glb``, a
    scene GLB that is text, no GLB; ``short-bin``, a scene GLB whose binary chunk runs past its end;
    ``gltf-1-asset``, a GLB 2.0 container whose JSON asset is glTF 1.0; ``external-buffer``, a triangle whose only
    buffer is the file ``mesh.bin``; or a whole scene GLB of the right bytes that isn't the scene: ``unmarked-triangle``,
    one unmarked triangle in place of the scene, or one of ``viewer.glb_support.TAMPERED``, the scene with a wrong
    role, a phantom occurrence, a mark copied inside an occurrence from a part's GLB, or a stray unmarked mesh. The
    scene GLB is otherwise the scene tree's own (``viewer.glb_support.scene_glb``). ``features(pn)``, when given, is the bytes of the part's features document. It
    answers a ``joint_sweep`` with :func:`sweep_reply`, or with ``swept`` when a test gives one, and records each
    request."""

    failing: Collection[str] = ()
    asked: list[tuple[KernelName, Path, list[str]]] = field(default_factory=list)
    assembly: str | None = None
    assembles: list[tuple[KernelName, Path, KernelBuildAssembleInput]] = field(default_factory=list)
    features: Callable[[str], bytes] | None = None
    sweeps: list[tuple[Path, KernelJointSweepInput]] = field(default_factory=list)
    swept: Callable[[KernelJointSweepInput], KernelSweep] | None = None
    """How a ``joint_sweep`` request is answered, when not by :func:`sweep_reply`."""
    mounts: list[tuple[KernelName, Path, KernelMountDistanceInput]] = field(default_factory=list)
    measured: Callable[[KernelMountDistanceInput], KernelMount] | None = None
    """How a ``mount_distance`` request is answered, when not by :func:`mount_reply`."""
    interferences: list[tuple[KernelName, Path, KernelInterferenceInput]] = field(default_factory=list)
    interfered: Callable[[KernelInterferenceInput], KernelInterference] | None = None
    """How an ``interference`` request is answered, when not by :func:`interference_reply`."""
    reaches: list[tuple[KernelName, Path, KernelToolReachInput]] = field(default_factory=list)
    reached: Callable[[KernelToolReachInput], KernelReach] | None = None
    """How a ``tool_reach`` request is answered, when not by :func:`reach_reply`."""
    build_records: Callable[[str], bytes] | None = None
    """A part's build record by part number, when not the placeholder bytes: a record with ``metrics``."""

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        self.asked.append((kernel, out_dir, [each.pn for each in stage.parts]))
        rows: list[dict[str, Any]] = []
        artifacts: list[VerifiedArtifact] = []
        for part in stage.parts:
            if part.pn in self.failing:
                error = {"code": "kernel.model_failed", "message": f"{part.pn}'s model raised"}
                rows.append({"pn": part.pn, "status": "fail", "error": error, "warnings": []})
                continue
            outputs = part.outputs.model_dump(by_alias=True, exclude_none=True)
            for key, role in ROLES.items():
                data = step_of(part.pn) if key == "step" else f"{key} of {part.pn}".encode()
                if key == "features" and self.features is not None:
                    data = self.features(part.pn)
                if key == "record" and self.build_records is not None:
                    data = self.build_records(part.pn)
                artifacts.append(artifact(out_dir, outputs[key], role, data))
            record = Path(outputs["record"]).relative_to(out_dir).as_posix()
            rows.append({"pn": part.pn, "status": "pass", "warnings": [], "record": record})
        kernel_id = {"name": kernel.value, "version": "0.13.0"}
        output = KernelBuildPartsOutput.model_validate({"stage": "parts", "kernel": kernel_id, "parts": rows})
        return KernelParts(f"kernel-{kernel.value}", output, tuple(artifacts))

    def build_assemble(
        self, kernel: KernelName, out_dir: Path, stage: KernelBuildAssembleInput
    ) -> KernelAssembly:
        self.assembles.append((kernel, out_dir, stage))
        provider = f"kernel-{kernel.value}"
        if self.assembly == "fail":
            failed = error("kernel.assembly_failed", provider, "the assembly raised", subject="assembly")
            return KernelAssembly(provider, finding=failed)
        dumped = stage.model_dump(mode="json", by_alias=True, exclude_none=True)
        (outputs,), (tree,) = dumped["outputs"], dumped["trees"]
        artifacts, files = [], []
        for key, role in ASSEMBLED.items():
            path, data = outputs[key], assembled_of(key)
            if key == "sceneGlb":
                data = scene_glb(
                    tree["scene"],
                    self.assembly if self.assembly in TAMPERED else None,
                    tree.get("joints", ()),
                )
            if key == "sceneGlb" and self.assembly == "unmarked-triangle":
                data = glb_of("the sceneGlb of the assembly\n")
            if key == "productStep" and self.assembly == "elsewhere":
                path = path.replace("product.step", "other.step")
            if key == "sceneGlb" and self.assembly == "text-glb":
                data = b"the scene GLB as text\n"
            if key == "sceneGlb" and self.assembly in _WRONG_GLB:
                data = glb_of("the sceneGlb of the assembly\n", **_WRONG_GLB[self.assembly])
            artifacts.append(artifact(out_dir, path, role, data))
            files.append({"path": outputs[key], "sha256": hashlib.sha256(data).hexdigest()})
        output = KernelBuildAssembleOutput.model_validate(
            {
                "stage": "assemble",
                "kernel": {"name": kernel.value, "version": "0.13.0"},
                "models": [{"model": outputs["model"], "files": files}],
            }
        )
        return KernelAssembly(provider, output, tuple(artifacts))

    def sweep(self, out_dir: Path, request: KernelJointSweepInput) -> KernelSweep:
        self.sweeps.append((out_dir, request))
        if (refused := host_refusal(out_dir)) is not None:
            return sweep_of("kernel-build123d", refused)
        if self.swept is not None:
            return self.swept(request)
        return KernelSweep("kernel-build123d", sweep_reply(request))

    def mount(self, kernel: KernelName, out_dir: Path, request: KernelMountDistanceInput) -> KernelMount:
        self.mounts.append((kernel, out_dir, request))
        if (refused := host_refusal(out_dir)) is not None:
            return mount_of(f"kernel-{kernel.value}", refused)
        if self.measured is not None:
            return self.measured(request)
        return KernelMount(f"kernel-{kernel.value}", mount_reply(request))

    def interference(
        self, kernel: KernelName, out_dir: Path, request: KernelInterferenceInput
    ) -> KernelInterference:
        self.interferences.append((kernel, out_dir, request))
        if (refused := host_refusal(out_dir)) is not None:
            return interference_of(f"kernel-{kernel.value}", refused)
        if self.interfered is not None:
            return self.interfered(request)
        return interference_hook(f"kernel-{kernel.value}", interference_reply(request))

    def reach(self, kernel: KernelName, out_dir: Path, request: KernelToolReachInput) -> KernelReach:
        self.reaches.append((kernel, out_dir, request))
        if (refused := host_refusal(out_dir)) is not None:
            return reach_of(f"kernel-{kernel.value}", refused)
        if self.reached is not None:
            return self.reached(request)
        return KernelReach(f"kernel-{kernel.value}", reach_reply(request))


def host_refusal(out_dir: Path) -> ProviderFailure | None:
    """What the real host makes of an inspection reply, which lists no file, once the provider has answered: the
    failure ``outcome_of`` gives when ``out_dir`` holds a file anyway (``verify_artifacts``), or None. The inspection
    stubs read it first, so a build that leaves a file in an inspection's ``outDir`` reads ``not_run`` here as it does
    on the real host (bead bhn-wbvdk: the press fits' features file, which no stub used to see)."""
    try:
        verify_artifacts(str(out_dir), [])
    except ProviderFailure as failure:
        return failure
    return None


def interference_hook(
    name: str, output: KernelInterferenceOutput, coverage: str = "pass"
) -> KernelInterference:
    """The host's account of the hook reply carrying ``output`` with ``coverage``, as the real kernel port gives it:
    its whole reply too, which the result cache stores rows from only when its coverage is ``pass``."""
    reason = None if coverage == "pass" else "kernel.timeout: the interference ran out"
    dumped = output.model_dump(mode="json", by_alias=True, exclude_none=True)
    return interference_of(name, HookOutcome(coverage, reason, {"output": dumped}))


def interference_reply(
    request: KernelInterferenceInput, overlaps: dict[tuple[str, str], list[dict[str, Any]]] | None = None
) -> KernelInterferenceOutput:
    """An ``interference`` reply with a row for each pair of ``request``, in its order: no overlap, unless
    ``overlaps`` gives the components of the pair, either way round, each ``{volume_mm3, bbox}``."""
    rows = []
    for pair in request.pairs or []:
        given = overlaps or {}
        components = given.get((pair.a, pair.b), given.get((pair.b, pair.a), []))
        total = sum(each["volume_mm3"] for each in components)
        rows.append({"a": pair.a, "b": pair.b, "overlap_mm3": total, "components": components})
    kernel_id = {"name": "build123d", "version": "0.13.0"}
    return KernelInterferenceOutput.model_validate(
        {"operation": "interference", "kernel": kernel_id, "values": {"pairs": rows}}
    )


def unlink_after_checks(monkeypatch: pytest.MonkeyPatch, role: str) -> None:
    """Remove the one file ``role``, a pattern below the job's folder, matches just after the build publishes
    ``checks.json``, the last point before the recheck of its measured files."""
    publish = build_job.publish_in_job

    def then_remove(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            (found,) = job.folder.glob(role)
            found.unlink()
        return published

    monkeypatch.setattr(build_job, "publish_in_job", then_remove)


def late_lost(done: Any, check: str) -> list[tuple[str, str, str | None, str | None]]:
    """Each ``check`` result, by subject, as ``checks.json``, the build's own checks and ``report/report.json`` hold
    it: the surface, the subject, its status and its reason."""
    written = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    report = json.loads((done.job.folder / "report" / "report.json").read_bytes())
    shown = [
        *(each["result"] for each in report["sweeps"] + report["mounts"]),
        *(each["tool_reach"] for each in report["steps"] if each.get("tool_reach")),
    ]
    surfaces = {
        "checks.json": written,
        "checks": [each.model_dump(mode="json", exclude_none=True) for each in done.checks],
        "report": shown,
    }
    return sorted(
        (surface, each["subject"], each["status"], each.get("reason"))
        for surface, found in surfaces.items()
        for each in found
        if each["check"] == check
    )


def reach_reply(request: KernelToolReachInput, **subjects: dict[str, Any]) -> KernelToolReachOutput:
    """A ``tool_reach`` reply that certifies each reach of ``request`` clear over its whole travel, with the base placed
    as the request places it, unless ``subjects`` gives a reach's whole subject by its id (the id of a step's first
    reach is ``<step>#0``)."""
    placed = {each.occurrence: each.placement for each in request.occurrences}
    rows = []
    for each in request.reaches:
        rows.append(
            subjects.get(each.id)
            or {
                "id": each.id,
                "base_placement": placed[each.base],
                "envelope_mm": {"min": [0.0, 0.0, 0.0], "max": [1.0, 1.0, 1.0]},
                "samples": 2,
                "intervals": [{"from": 0, "to": each.reach_mm, "status": "clear", "obstacles": []}],
                "status": "pass",
                "measured": each.reach_mm,
            }
        )
    kernel_id = {"name": "build123d", "version": "0.13.0"}
    values = {"reaches": rows, "obstacle_sets": 1, "samples": 2 * len(rows), "budget": 20000}
    return KernelToolReachOutput.model_validate(
        {"operation": "tool_reach", "kernel": kernel_id, "values": values}
    )


def mount_reply(request: KernelMountDistanceInput, **distances: float) -> KernelMountDistanceOutput:
    """A ``mount_distance`` reply with a row for each mount of ``request``: its point on both sides (distance 0),
    each side's world point the parent's placement of the mount point, unless ``distances`` gives the distance of
    ``parent`` or ``child``."""
    placed = {each.occurrence: each.placement for each in request.occurrences}
    rows = []
    for mount in request.mounts:
        matrix = placed[mount.parent]
        world = [
            sum(matrix[4 * row + column] * mount.point[column] for column in range(3)) + matrix[4 * row + 3]
            for row in range(3)
        ]
        side = {"parent": mount.parent, "child": mount.child}
        pns = {each.occurrence: each.pn for each in request.occurrences}
        rows.append(
            {
                "joint": mount.joint,
                "world_mm": world,
                **{
                    key: {"occurrence": path, "pn": pns[path], "distance_mm": distances.get(key, 0.0)}
                    for key, path in side.items()
                },
            }
        )
    kernel_id = {"name": "build123d", "version": "0.13.0"}
    return KernelMountDistanceOutput.model_validate(
        {"operation": "mount_distance", "kernel": kernel_id, "values": {"mounts": rows}}
    )


def sweep_reply(request: KernelJointSweepInput) -> KernelJointSweepOutput:
    """A ``joint_sweep`` reply that passes both sides of each revolute or prismatic joint of ``request`` with the
    authored travel, and gives each fixed joint ``not_applicable``, as the kernel does on a scene with no collision."""
    subjects: list[dict[str, Any]] = []
    for joint in request.joints:
        if joint.type.value == "fixed":
            subjects.append({"joint": joint.joint, "status": "not_applicable", "reason": "fixed_joint"})
            continue
        unit = "deg" if joint.type.value == "revolute" else "mm"
        for side, end in (("low", joint.range[0]), ("high", joint.range[1])):
            travel = abs(end - joint.nominal)
            subjects.append(
                {
                    "joint": joint.joint,
                    "side": side,
                    "unit": unit,
                    "deflection_mm": 0.05,
                    "samples": math.floor(travel) + 1 + (travel > math.floor(travel)),
                    "left_out": [],
                    "status": "pass",
                    "measured": travel,
                }
            )
    kernel_id = {"name": "build123d", "version": "0.13.0"}
    return KernelJointSweepOutput.model_validate(
        {"operation": "joint_sweep", "kernel": kernel_id, "values": {"subjects": subjects}}
    )


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    found = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


def _built(project: World, version: str, kernel: FakeKernel | None = None) -> BuildDone:
    done = build_version(project.open(), kernel or FakeKernel(), BuildCall(version, new_ulid()))
    assert isinstance(done, BuildDone), done
    return done


def _json(path: Path) -> Any:
    return json.loads(path.read_bytes())


def _refused_before_dispatch(project: World, version: str, kernel: FakeKernel) -> Finding:
    """The finding a build of ``version`` stops with before it asks any part: nothing is assembled or swept, and no
    job directory holds a checks document or a receipt."""
    jobs = project.folder / ".benchhand" / "tmp"
    before = set(jobs.glob("job-*"))
    done = build_version(project.open(), kernel, BuildCall(version, new_ulid()))
    assert isinstance(done, Finding), done
    assert (kernel.asked, kernel.assembles, kernel.sweeps) == ([], [], [])
    made = set(jobs.glob("job-*")) - before
    assert [
        each for job in made for each in (job / "receipt.json", job / "checks.json") if each.exists()
    ] == []
    return done


def test_a_lamp_fdm_build_writes_its_receipt_checks_and_outputs_into_the_job_directory(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, commit = lamp

    done = _built(project, version)

    folder = done.job.folder
    assert folder.parent == project.folder / ".benchhand" / "tmp"
    assert sorted(path.name for path in (folder / "step").iterdir()) == sorted(
        [*(f"{pn}.step" for pn in MADE), "product.step"]
    )
    for pn in MADE:
        assert (folder / "step" / f"{pn}.step").read_bytes() == step_of(pn)
    checks, receipt = _json(folder / "checks.json"), _json(folder / "receipt.json")
    assert (violations(CHECKS, checks), violations(RECEIPT, receipt)) == ([], [])
    assert checks["version_commit"] == receipt["recipe"]["version_commit"] == str(commit)
    assert [(row["role"], row["producer"]) for row in receipt["outputs"]] == [
        (role, "benchhand" if role in DOCUMENTS else "kernel-cadquery") for role in RECEIPT_ROLES
    ]
    products = {
        **{role: (folder / role).read_bytes() for role in DOCUMENTS},
        "step/product.step": assembled_of("productStep"),
        "viewer/product.glb": assembled_of("productGlb"),
        "assemble/models/assembly/scene.step": assembled_of("sceneStep"),
        "assemble/models/assembly/scene.glb": lamp_scene_glb(project),
    }
    features = {
        f"kernel/cadquery/parts/{pn}/{name}": f"{key} of {pn}".encode()
        for pn in LAMP_PARTS
        for key, name in (("features", "features.json"), ("glb", "part.glb"))
    }
    assert [row["sha256"] for row in receipt["outputs"]] == [
        hashlib.sha256({**products, **features}.get(row["role"], step_of(row["subject"]))).hexdigest()
        for row in receipt["outputs"]
    ]
    assert [(each["check"], each["subject"]) for each in checks["checks"]] == [
        (pair["check"], pair["subject"]) for pair in receipt["expected"]
    ]
    assert folder.name == f"job-{done.job_id}"
    assert (receipt["job_id"], receipt["project_id"]) == (done.job_id, project.open().project_id)
    assert receipt["checks_sha256"] == hashlib.sha256((folder / "checks.json").read_bytes()).hexdigest()
    assert done.payload() == {
        "job_id": done.job_id,
        "version": version,
        "version_commit": str(commit),
        "parts": [{"pn": pn, "state": "built"} for pn in LAMP_PARTS],
        "assembly": "built",
    }


def _present(done: BuildDone) -> dict[str, Any]:
    checks = _json(done.job.folder / "checks.json")["checks"]
    return next(each for each in checks if each["check"] == "outputs_present")


def test_a_lamp_fdm_build_publishes_its_viewer_of_the_scene_glb_and_its_report_of_the_version(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp

    done = _built(project, version)

    folder = done.job.folder
    page = (folder / "viewer" / "index.html").read_text(encoding="utf-8")
    assert base64.b64encode(lamp_scene_glb(project)).decode("ascii") in page
    report = _json(folder / "report" / "report.json")
    assert violations(REPORT, report) == []
    assert (report["version"], [row["pn"] for row in report["bom"]]) == (version, LAMP_BOM)
    assert [row["revision"] for row in report["bom"]] == ["A"] * len(LAMP_BOM)
    assert (folder / "report" / "report.pdf").read_bytes().startswith(b"%PDF-")
    assert b"benchhand.report/1" in (folder / "report" / "index.html").read_bytes()


def _bom_rows(folder: Path) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO((folder / "report" / "bom.csv").read_text(encoding="utf-8"))))


def test_a_lamp_fdm_build_publishes_its_bom_csv_from_the_report_s_roll_up_and_lists_it_in_its_receipt(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1199 review r1 (P1): the kept build's report/bom.csv [C-30] is rendered with the report, from the same
    roll-up: each row's PN, revision and quantity are the report's, LMP-0010 reads "not orderable", and the receipt
    lists the CSV with its sha256 and size."""
    project, version, _ = lamp

    done = _built(project, version)

    folder = done.job.folder
    report = _json(folder / "report" / "report.json")
    rows = _bom_rows(folder)
    assert [(row["pn"], row["revision"], int(row["quantity"])) for row in rows] == [
        (row["pn"], row["revision"], row["quantity"]) for row in report["bom"]
    ]
    assert {row["pn"]: row["sourcing"] for row in rows}["LMP-0010"] == "not orderable"
    data = (folder / "report" / "bom.csv").read_bytes()
    receipt = {row["role"]: row for row in _json(folder / "receipt.json")["outputs"]}
    assert (receipt["report/bom.csv"]["sha256"], receipt["report/bom.csv"]["size"]) == (
        hashlib.sha256(data).hexdigest(),
        len(data),
    )
    assert receipt["report/bom.csv"]["producer"] == "benchhand"


def test_the_environment_lock_and_the_print_hints_are_output_missing_and_only_the_kernel_s_sweep_reads_pass(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp

    done = _built(project, version)

    present = _present(done)
    assert (present["status"], present["reason"]) == ("fail", "output.missing")
    assert present["report"]["missing"] == ["env/lock.txt", "print/hints.json"]
    checks = _json(done.job.folder / "checks.json")["checks"]
    passed = [(each["check"], each["subject"]) for each in checks if each["status"] == "pass"]
    assert passed == [
        *(("no_interference", pair) for pair in LAMP_PAIRS),
        ("joint_sweep", "j-003/low"),
        ("joint_sweep", "j-003/high"),
    ]  # the stand-in's interference reply, no overlap, and its sweep reply
    readback = [each["reason"] for each in checks if each["check"] == "readback"]
    assert readback == ["readback.record_unread"] * len(MADE)  # the stand-in's records aren't JSON
    assert [finding.code for finding in done.findings] == ["kernel.reuse_unkeyed", "output.missing"]


def _no_documents(done: BuildDone) -> None:
    """The build failed with no receipt and holds no file of its viewer or its report."""
    assert done.failed
    assert not (done.job.folder / "receipt.json").exists()
    assert [role for role in DOCUMENTS if (done.job.folder / role).exists()] == []


@pytest.mark.parametrize("way", ["text-glb", "short-bin", "gltf-1-asset", "external-buffer"])
def test_a_scene_glb_that_isn_t_a_whole_glb_fails_the_build_with_build_viewer_refused_and_no_receipt(
    lamp: tuple[World, str, pygit2.Oid], way: str
) -> None:
    """PR #1199 review r1 (P0, P1): the scene GLB is text, or a GLB whose outer length is its own but whose
    binary chunk declares more bytes than it holds, so a loader can't read its mesh. The delta review (P0) adds a
    GLB 2.0 container whose JSON asset is glTF 1.0, which the page's loader refuses, and a triangle whose only buffer
    is the file mesh.bin, which the offline page never loads. The build has no viewer page, fails with
    build.viewer_refused and gets no receipt; the report isn't published either. The embedded glTF 2.0 triangle of
    every other build here is the positive control."""
    project, version, _ = lamp

    done = _built(project, version, FakeKernel(assembly=way))

    assert [(finding.code, finding.path) for finding in done.errors] == [
        ("build.viewer_refused", "viewer/index.html")
    ]
    _no_documents(done)
    assert done.payload()["assembly"] == "built"


@pytest.mark.parametrize("way", ["unmarked-triangle", *sorted(TAMPERED)])
def test_a_scene_glb_of_the_right_bytes_that_doesn_t_depict_the_scene_fails_the_build_with_no_viewer(
    lamp: tuple[World, str, pygit2.Oid], way: str
) -> None:
    """PR #1443 review r1 (P0): the kernel's scene GLB matches the sha256 it named, but isn't the lamp's scene: one
    unmarked triangle in its place, an occurrence with a wrong role, a phantom occurrence, an occurrence mark copied
    inside an occurrence from a part's GLB, or a stray mesh no occurrence owns. Review r2 (P0) adds an occurrence
    whose mark stays and whose mesh is gone, a ``hidden: 0`` the page refuses, and an occurrence's child given as a
    bare index. No viewer is credited with it: the
    build fails with build.viewer_refused, publishes no document and gets no receipt."""
    project, version, _ = lamp

    done = _built(project, version, FakeKernel(assembly=way))

    assert [(finding.code, finding.path) for finding in done.errors] == [
        ("build.viewer_refused", "viewer/index.html")
    ]
    assert "the scene GLB " in done.errors[0].message
    _no_documents(done)


def test_a_report_the_renderer_refuses_fails_the_build_with_build_report_refused_and_no_receipt(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1199 review r1 (P0): Typst refuses the report. The build fails with build.report_refused, publishes no
    file of the report or the viewer, and gets no receipt."""
    project, version, _ = lamp

    def refused(*_: Any, **__: Any) -> Any:
        raise ReportRefusedError("Typst refused the report: a stand-in error")

    monkeypatch.setattr(build_documents, "render_report", refused)

    done = _built(project, version)

    assert [(finding.code, finding.path) for finding in done.errors] == [
        ("build.report_refused", "report/report.json")
    ]
    _no_documents(done)


def test_a_part_the_kernel_fails_is_failed_with_its_code_and_has_no_step_output(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    project, version, _ = lamp

    done = _built(project, version, FakeKernel(failing={"LMP-0004"}))

    row = next(row for row in done.rows if row["pn"] == "LMP-0004")
    assert row == {
        "pn": "LMP-0004",
        "state": "failed",
        "error": {"code": "kernel.model_failed", "message": "LMP-0004's model raised"},
    }
    assert done.failed
    assert not (done.job.folder / "step" / "LMP-0004.step").exists()
    assert not (done.job.folder / "receipt.json").exists()  # a build that failed a part is never credited


def test_each_kernel_writes_into_a_fresh_folder_of_its_own(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, version, _ = lamp
    kernel = FakeKernel()

    done = _built(project, version, kernel)

    assert [(name, out_dir) for name, out_dir, _ in kernel.asked] == [
        (KernelName.cadquery, done.job.folder / "kernel" / "cadquery")
    ]


def test_a_build_cancelled_before_its_first_stage_runs_no_part(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, version, _ = lamp
    kernel = FakeKernel()

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), cancelled=lambda: True))

    assert isinstance(done, BuildDone)
    assert kernel.asked == []
    assert [row["state"] for row in done.rows] == ["not_run"] * len(LAMP_PARTS)
    assert [finding.code for finding in done.errors] == ["build.part_not_built"] * len(LAMP_PARTS)
    assert not (done.job.folder / "receipt.json").exists()


def test_a_version_the_project_never_saved_makes_no_job(lamp: tuple[World, str, pygit2.Oid]) -> None:
    project, _, _ = lamp
    before = sorted((project.folder / ".benchhand" / "tmp").glob("job-*"))

    stopped = build_version(project.open(), FakeKernel(), BuildCall("9.9.9", new_ulid()))

    assert isinstance(stopped, Finding) and stopped.code == "build.version_unknown"
    assert sorted((project.folder / ".benchhand" / "tmp").glob("job-*")) == before


# ---- the receipt's bytes (PR #1151 review r1, P1: one contained measurement) ------------------------------------


def _after_open_job(monkeypatch: pytest.MonkeyPatch, then: Callable[[Path], None]) -> None:
    """Run ``then`` on the job directory as soon as ``open_job`` has made it, before any part is asked."""
    real = build_job.open_job

    def opened(*args: Any, **kwargs: Any) -> Any:
        job = real(*args, **kwargs)
        if not isinstance(job, Finding):
            then(job.folder)
        return job

    monkeypatch.setattr(build_job, "open_job", opened)


@pytest.mark.parametrize(
    "step",
    [
        "step/LMP-0001.step",
        SCENE_STEP,
        "step/product.step",
        "viewer/product.glb",
        "assemble/models/assembly/scene.step",
        "assemble/models/assembly/scene.glb",
    ],
)
def test_a_step_removed_after_the_checks_and_before_the_receipt_leaves_no_receipt(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """The build measured its outputs and published ``checks.json``; a STEP it measured is removed then, a made
    part's or, PR #1158 review r3 (P0), the STEP of a part that isn't made, in its kernel's folder. The build finds
    the role isn't the file it measured and publishes no receipt."""
    project, version, _ = lamp
    publish = build_job.publish_in_job

    def then_remove(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            (job.folder / step).unlink()
        return published

    monkeypatch.setattr(build_job, "publish_in_job", then_remove)

    done = build_version(project.open(), FakeKernel(), BuildCall(version, new_ulid()))

    assert isinstance(done, BuildDone)
    assert done.failed
    assert [finding.code for finding in done.errors] == ["build.output_changed"]
    assert done.assembly == ("built" if step in ("step/LMP-0001.step", SCENE_STEP) else "not_run")
    assert (done.job.folder / "checks.json").is_file()
    assert not (done.job.folder / "receipt.json").exists()
    # PR #1199 delta review (P0): the documents the build published stay, never unlinked; no receipt credits them
    assert [role for role in DOCUMENTS if (done.job.folder / role).is_file()] == DOCUMENTS


def test_a_document_edited_in_place_as_a_build_with_no_receipt_ends_keeps_the_edited_bytes(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1199 delta review (P0): the build published its documents, then LMP-0001's STEP is removed once
    checks.json is published, so it gets no receipt. Another writer overwrites viewer/index.html in place, keeping
    its inode, right after the build last looked at it: on c85f1d98 that is the withdrawal's measurement, before its
    unlink. The build never unlinks a document it published, so the edited bytes stay at the path, and there is no
    receipt to credit them."""
    project, version, _ = lamp
    publish = build_job.publish_in_job
    measure = getattr(build_documents, "measure", None)
    edited = b"<html>edited in place by another writer</html>\n"
    overwritten: list[bool] = []

    def then_remove(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            (job.folder / "step" / "LMP-0001.step").unlink()
        return published

    def then_overwrite(plan: Any, fd: int) -> Any:
        assert measure is not None
        found = measure(plan, fd)
        if [each.role for each in plan] == ["index.html"]:
            page = os.open("index.html", os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW, dir_fd=fd)
            try:
                os.write(page, edited)
            finally:
                os.close(page)
            overwritten.append(True)
        return found

    monkeypatch.setattr(build_job, "publish_in_job", then_remove)
    monkeypatch.setattr(build_documents, "measure", then_overwrite, raising=False)

    done = _built(project, version)

    page = done.job.folder / "viewer" / "index.html"
    assert [finding.code for finding in done.errors] == ["build.output_changed"]
    assert not (done.job.folder / "receipt.json").exists()
    # never unlinked: the other writer's bytes where it wrote them, else the page the build published
    scene = [*scene_marks(_lamp_tree(project)), *scene_joints(_lamp_export(project))]
    published = render_viewer(lamp_scene_glb(project), scene).encode("utf-8")
    assert page.read_bytes() == (edited if overwritten else published)
    assert [role for role in DOCUMENTS if (done.job.folder / role).is_file()] == DOCUMENTS


@pytest.mark.parametrize(
    ("role", "seeded"),
    [
        ("report/report.json", "a link to a sibling's report"),
        ("viewer/index.html", "a regular file"),
        ("report/report.pdf", "a regular file"),
        ("report/bom.csv", "a regular file"),
    ],
)
def test_an_entry_already_at_a_document_role_fails_the_build_and_is_never_overwritten_or_credited(
    lamp: tuple[World, str, pygit2.Oid],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    role: str,
    seeded: str,
) -> None:
    """PR #1199 review r1 (P0): another writer's file stands at a document role before the build publishes it, a
    link to a sibling worktree's report or a regular file, the report's last roles among them. The build writes
    nothing over it, fails with build.path_refused and gets no receipt; outputs_present counts every document role
    missing, and the foreign bytes are kept."""
    project, version, _ = lamp
    foreign = tmp_path / "sibling" / ".benchhand" / "tmp" / "job-other" / "report" / "report.json"
    foreign.parent.mkdir(parents=True)
    foreign.write_text('{"a": "report of another worktree"}')

    def seed(folder: Path) -> None:
        (folder / role).parent.mkdir()
        if seeded == "a regular file":
            (folder / role).write_bytes(b"another writer's bytes\n")
        else:
            (folder / role).symlink_to(foreign)

    _after_open_job(monkeypatch, seed)

    done = _built(project, version)

    assert [(finding.code, finding.path) for finding in done.errors] == [("build.path_refused", role)]
    assert role in _present(done)["report"]["missing"]
    assert not (done.job.folder / "receipt.json").exists()
    assert foreign.read_text() == '{"a": "report of another worktree"}'
    if seeded == "a regular file":
        assert (done.job.folder / role).read_bytes() == b"another writer's bytes\n"
    assert [each for each in DOCUMENTS if each in _present(done)["report"]["missing"]] == DOCUMENTS


def test_a_viewer_page_replaced_after_it_was_published_and_before_the_measurement_fails_the_build(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1199 review r1 (P0): the build published its viewer page, and another writer replaces it before the one
    measurement. The measurement finds bytes the build didn't publish: the build fails with build.output_changed,
    outputs_present counts the page missing, the replacing file stays as it is, and there is no receipt."""
    project, version, _ = lamp
    measured = build_job._measured
    replacing = b"<html>another writer's page</html>\n"

    def replaced(job: Any, plan: Any) -> Any:
        page = job.folder / "viewer" / "index.html"
        aside = page.with_name("aside.html")
        aside.write_bytes(replacing)
        os.replace(aside, page)
        return measured(job, plan)

    monkeypatch.setattr(build_job, "_measured", replaced)

    done = _built(project, version)

    assert [(finding.code, finding.path) for finding in done.errors] == [
        ("build.output_changed", "viewer/index.html")
    ]
    assert done.failed
    assert "viewer/index.html" in _present(done)["report"]["missing"]
    assert (done.job.folder / "viewer" / "index.html").read_bytes() == replacing
    assert not (done.job.folder / "receipt.json").exists()
    assert [role for role in DOCUMENTS if role in _present(done)["report"]["missing"]] == DOCUMENTS


def test_a_kernel_folder_replaced_by_a_link_gets_no_provider_write(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``kernel/`` is a link to another folder once the job directory is made: the stage's folders are made from the
    job directory with no link followed, so the build refuses them with ``build.path_refused``, asks no kernel and
    makes nothing in the other folder."""
    project, version, _ = lamp
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _after_open_job(monkeypatch, lambda folder: (folder / "kernel").symlink_to(elsewhere))
    kernel = FakeKernel()

    done = _built(project, version, kernel)

    assert kernel.asked == []
    assert {row["error"]["code"] for row in done.rows} == {"build.path_refused"}
    assert list(elsewhere.iterdir()) == []
    assert not (done.job.folder / "receipt.json").exists()


# ---- the product and scene trees: the assemble stage (design-v8.7 §3 Build tree; spec 016 FR-021, FR-058) -------


def _leaves(node: dict[str, Any]) -> list[str]:
    """The part number of each leaf below ``node``, in tree order."""
    return [pn for child in node["children"] for pn in ([child["pn"]] if "pn" in child else _leaves(child))]


def test_a_lamp_fdm_build_assembles_its_trees_from_the_verified_geometry_of_every_leaf(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """After every part built, one assemble stage goes to the parts' one kernel, in a fresh folder of its own: the
    assembly's product tree, which leaves out the context part LMP-0003, and its scene tree, which holds every part,
    with each part's STEP and GLB where its kernel wrote them and the sha256 of the verified copies. The product
    STEP and GLB are published as their roles; the scene files stay in the stage's folder."""
    project, version, _ = lamp
    kernel = FakeKernel()

    done = _built(project, version, kernel)

    folder = done.job.folder
    ((name, out_dir, stage),) = kernel.assembles
    asked = stage.model_dump(mode="json", by_alias=True)
    (tree,) = asked["trees"]
    parts = folder / "kernel" / "cadquery" / "parts"
    models = folder / "assemble" / "models" / "assembly"
    assert (name, out_dir, tree["model"]) == (KernelName.cadquery, folder / "assemble", "assembly")
    assert sorted(_leaves(tree["product"])) == [pn for pn in LAMP_PARTS if pn != "LMP-0003"]
    assert sorted(_leaves(tree["scene"])) == LAMP_PARTS
    assert asked["geometry"] == [
        {
            "pn": pn,
            "step": {
                "path": str(parts / pn / "part.step"),
                "sha256": hashlib.sha256(step_of(pn)).hexdigest(),
            },
            "glb": {
                "path": str(parts / pn / "part.glb"),
                "sha256": hashlib.sha256(f"glb of {pn}".encode()).hexdigest(),
            },
            "source": "built",
        }
        for pn in LAMP_PARTS
    ]
    assert asked["outputs"] == [
        {
            "model": "assembly",
            "productStep": str(models / "product.step"),
            "sceneStep": str(models / "scene.step"),
            "productGlb": str(models / "product.glb"),
            "sceneGlb": str(models / "scene.glb"),
        }
    ]
    assert (folder / "step" / "product.step").read_bytes() == assembled_of("productStep")
    assert (folder / "viewer" / "product.glb").read_bytes() == assembled_of("productGlb")
    assert (models / "scene.step").read_bytes() == assembled_of("sceneStep")
    assert sorted(path.name for path in (folder / "step").iterdir()) == sorted(
        [*(f"{pn}.step" for pn in MADE), "product.step"]
    )
    assert (done.assembly, done.failed) == ("built", False)


@pytest.mark.parametrize(
    ("way", "code"), [("fail", "kernel.assembly_failed"), ("elsewhere", "kernel.artifact_unmatched")]
)
def test_a_build_whose_assemble_stage_fails_has_its_parts_built_and_no_receipt(
    lamp: tuple[World, str, pygit2.Oid], way: str, code: str
) -> None:
    """A failed assemble call, or a reply whose product STEP isn't at its destination, credits no file of the stage:
    every part stays built, the assembly is not_run, and the build fails with the stage's error and no receipt."""
    project, version, _ = lamp

    done = _built(project, version, FakeKernel(assembly=way))

    assert [row["state"] for row in done.rows] == ["built"] * len(LAMP_PARTS)
    assert (done.failed, done.assembly, done.payload()["assembly"]) == (True, "not_run", "not_run")
    assert [finding.code for finding in done.errors] == [code]
    assert not (done.job.folder / "step" / "product.step").exists()
    assert not (done.job.folder / "receipt.json").exists()


def test_a_build_of_some_parts_sends_no_assemble_stage(lamp: tuple[World, str, pygit2.Oid]) -> None:
    """A build of LMP-0001 alone has no geometry for the assembly's other leaves, so it sends no assemble stage, its
    assembly is not_run and it has no product files."""
    project, version, _ = lamp
    kernel = FakeKernel()

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), parts=["LMP-0001"]))

    assert isinstance(done, BuildDone)
    assert (kernel.assembles, done.assembly) == ([], "not_run")
    assert not (done.job.folder / "step" / "product.step").exists()
    # PR #1199 review r1 (P2): the skipped documents say why
    skipped = [(each.code, each.path) for each in done.findings if each.code == "build.documents_skipped"]
    assert skipped == [("build.documents_skipped", "parts")]
    assert (done.job.folder / "receipt.json").is_file()


@pytest.mark.parametrize(
    "kernel", [FakeKernel(failing={"LMP-0004"}), FakeKernel(assembly="fail")], ids=["part", "assembly"]
)
def test_a_build_whose_assembly_isn_t_credited_publishes_no_viewer_or_report_and_both_are_missing(
    lamp: tuple[World, str, pygit2.Oid], kernel: FakeKernel
) -> None:
    project, version, _ = lamp

    done = _built(project, version, kernel)

    assert [role for role in DOCUMENTS if (done.job.folder / role).exists()] == []
    missing = _present(done)["report"]["missing"]
    assert [role for role in DOCUMENTS if role in missing] == DOCUMENTS


def test_a_build_cancelled_after_its_parts_and_before_its_assembly_has_no_receipt(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The cancel comes once the one parts stage was sent: no assemble stage is sent, and the build ends with
    build.cancelled and no receipt."""
    project, version, _ = lamp
    kernel = FakeKernel()
    asked: list[bool] = []

    def cancelled() -> bool:
        asked.append(True)
        return len(asked) > 1

    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), cancelled=cancelled))

    assert isinstance(done, BuildDone)
    assert (kernel.assembles, done.assembly) == ([], "not_run")
    assert [row["state"] for row in done.rows] == ["built"] * len(LAMP_PARTS)
    assert [finding.code for finding in done.errors] == ["build.cancelled"]
    assert not (done.job.folder / "receipt.json").exists()


# ---- PR #1171 review r1: fresh stage folders, the assembly's sources and its files' credit -----------------------

SCENE_FILES = ("assemble/models/assembly/scene.step", "assemble/models/assembly/scene.glb")
"""The scene STEP and GLB the assemble stage keeps in its folder, the receipt's last rows."""


@pytest.mark.parametrize("seeded", ["a regular file", "a link to a sibling's file"])
@pytest.mark.parametrize(
    "at", ["assemble/models/assembly/product.glb", "kernel/cadquery/parts/LMP-0001/part.step"]
)
def test_an_entry_already_in_a_stage_s_output_folder_is_refused_before_the_stage_is_sent(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, at: str, seeded: str
) -> None:
    """P0: a stage's output folder is made new, with nothing at its name, before its request is sent. A file or a
    link already at one of the stage's destinations, here a link to a sibling worktree's file, refuses the stage with
    build.path_refused: no request, no receipt, and the sibling's bytes are unchanged."""
    project, version, _ = lamp
    sentinel = tmp_path / "sibling" / "kept.bin"
    sentinel.parent.mkdir()
    sentinel.write_bytes(b"the sibling's own bytes\n")

    def seed(folder: Path) -> None:
        (folder / at).parent.mkdir(parents=True)
        if seeded == "a regular file":
            (folder / at).write_bytes(b"there first\n")
        else:
            (folder / at).symlink_to(sentinel)

    _after_open_job(monkeypatch, seed)
    kernel = FakeKernel()

    done = _built(project, version, kernel)

    assert done.failed
    if at.startswith("assemble/"):
        assert kernel.assembles == []
        assert [finding.code for finding in done.errors] == ["build.path_refused"]
    else:
        assert kernel.asked == []
        assert {row["error"]["code"] for row in done.rows} == {"build.path_refused"}
    assert done.assembly == "not_run"
    assert sentinel.read_bytes() == b"the sibling's own bytes\n"
    assert not (done.job.folder / "receipt.json").exists()


def test_an_assembly_split_into_its_folder_alone_is_assembled(tmp_path: Path) -> None:
    """P1: the lamp's assembly moved whole from assembly.toml to assembly/lamp.toml, which the assembly's loader
    reads as the same assembly. A build of every part sends one assemble stage, its assembly is built, and the
    receipt lists both product files."""
    project = world(tmp_path, lamp=True)
    (project.folder / "assembly").mkdir()
    (project.folder / "assembly.toml").rename(project.folder / "assembly" / "lamp.toml")
    version = saved(project.save("the lamp, its assembly split")).version
    kernel = FakeKernel()

    done = _built(project, version, kernel)

    assert (len(kernel.assembles), done.assembly, done.failed) == (1, "built", False)
    roles = [row["role"] for row in _json(done.job.folder / "receipt.json")["outputs"]]
    assert {"step/product.step", "viewer/product.glb"} <= set(roles)


@pytest.mark.parametrize(
    ("role", "damage"),
    [
        ("step/product.step", "replace"),
        ("viewer/product.glb", "replace"),
        (SCENE_FILES[0], "replace"),
        (SCENE_FILES[0], "remove"),
        (SCENE_FILES[1], "replace"),
        (SCENE_FILES[1], "remove"),
    ],
)
def test_a_file_of_the_assembly_changed_before_the_measurement_withdraws_the_assembly_s_credit(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch, role: str, damage: str
) -> None:
    """P1: a file of the assemble stage, a published product file or a scene file in the stage's folder, is
    replaced or removed after the host verified it and before the build measures it. The build fails with
    build.output_changed, its assembly is not_run, a product file counts as missing in checks.json, and there is
    no receipt."""
    project, version, _ = lamp
    measured = build_job._measured

    def damaged(job: Any, plan: Any) -> Any:
        path = job.folder / role
        if damage == "remove":
            path.unlink()
        else:
            path.write_bytes(b"other bytes, not the ones the kernel gave\n")
        return measured(job, plan)

    monkeypatch.setattr(build_job, "_measured", damaged)

    done = _built(project, version)

    assert [finding.code for finding in done.errors] == ["build.output_changed"]
    assert (done.failed, done.assembly, done.payload()["assembly"]) == (True, "not_run", "not_run")
    present = next(
        each
        for each in _json(done.job.folder / "checks.json")["checks"]
        if each["check"] == "outputs_present"
    )
    assert (role in present["report"]["missing"]) is role.startswith(("step/", "viewer/"))
    assert not (done.job.folder / "receipt.json").exists()
    # PR #1199 review r1 (P1): documents made of an assembly that lost its credit are missing; since the delta
    # review (P0) the build leaves their files as published, never unlinked, and no receipt credits them
    assert [each for each in DOCUMENTS if each in present["report"]["missing"]] == DOCUMENTS


def test_an_assembly_that_places_no_part_fails_the_build_with_a_named_finding(tmp_path: Path) -> None:
    """P2: an assembly.toml with a subassembly and no occurrence is a valid assembly, but a request needs at least one
    part's geometry.
    The build sends no assemble stage and fails with build.assembly_incomplete, every part built and no receipt,
    never an uncaught validation error."""
    project = world(tmp_path, lamp=True)
    (project.folder / "assembly.toml").write_text(
        '[subassembly.base_sub]\ntitle = "a unit with no part yet"\n'
    )
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        version = saved(project.save("the lamp, its assembly empty")).version
    kernel = FakeKernel()

    done = _built(project, version, kernel)

    assert kernel.assembles == []
    assert [row["state"] for row in done.rows] == ["built"] * len(LAMP_PARTS)
    assert [finding.code for finding in done.errors] == ["build.assembly_incomplete"]
    assert (done.failed, done.assembly) == (True, "not_run")
    assert not (done.job.folder / "receipt.json").exists()


# ---- bhn-excga (PR #1171 final review): writes inside the job folder while the assemble stage runs ---------------


def test_a_file_written_at_an_assemble_destination_after_its_folder_is_made_is_refused_at_dispatch(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A file lands at assemble/models/assembly/product.glb after the stage's folder was made new and before its
    request is sent. The build refuses the stage with build.path_refused: no request, the file keeps its bytes, the
    assembly is not_run and there is no receipt."""
    project, version, _ = lamp
    request = build_job.assemble_request

    def then_write(tree: Any, geometry: Any, out_dir: Path) -> Any:
        (out_dir / "models" / "assembly" / "product.glb").write_bytes(b"copied in first\n")
        return request(tree, geometry, out_dir)

    monkeypatch.setattr(build_job, "assemble_request", then_write)
    kernel = FakeKernel()

    done = _built(project, version, kernel)

    assert kernel.assembles == []
    assert [finding.code for finding in done.errors] == ["build.path_refused"]
    assert (done.failed, done.assembly) == (True, "not_run")
    assert (done.job.folder / "assemble/models/assembly/product.glb").read_bytes() == b"copied in first\n"
    assert not (done.job.folder / "receipt.json").exists()


@dataclass
class _RemovingAfterParts(FakeKernel):
    """A kernel that removes ``gone``, a file of the job's staged source, once it answered the parts stage."""

    gone: str = ""

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        parts = super().build_parts(kernel, out_dir, stage)
        (out_dir.parent.parent / "source" / self.gone).unlink()
        return parts


def _replace_staged(source: Path, old: str, new: str) -> None:
    """Replace the staged ``assembly.toml`` below ``source`` at once with one where ``old`` reads ``new``, as an
    editor's save does: a whole new file renamed over it."""
    staged = source / "assembly.toml"
    text = staged.read_text()
    assert text.count(old) == 1
    fresh = source / "assembly.toml.new"
    fresh.write_text(text.replace(old, new))
    os.replace(fresh, staged)


def test_a_staged_range_replaced_after_the_job_opens_is_never_swept_under_the_version_s_receipt(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The staged lamp's head range ``[-45, 45]`` is replaced with ``[-45, 90]`` just after the job opens, before the
    build reads its record: those aren't the saved version's bytes, so the build asks no part, sweeps nothing over
    90° and no receipt credits the version's commit with it (bead bhn-zr467: a known mismatch is refused before
    dispatch)."""
    project, version, _ = lamp
    _after_open_job(
        monkeypatch,
        lambda folder: _replace_staged(folder / "source", "range = [-45, 45]", "range = [-45, 90]"),
    )
    kernel = FakeKernel()

    refused = _refused_before_dispatch(project, version, kernel)

    assert (refused.code, refused.path) == ("build.source_changed", "source/assembly.toml")


def test_a_placement_changed_between_the_record_and_the_assembly_s_read_is_refused_not_swept(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The build reads its record, then the staged assembly moves head-insert's joint origin before the build reads
    the assembly's files: the record's joint table and the changed placements never make one scene, so it is
    refused and nothing is swept."""
    project, version, _ = lamp
    real = build_job.load_project

    def paused(source: Path) -> Any:
        recorded = real(source)
        _replace_staged(source, "origin = [430, 0, 50]", "origin = [430, 0, 90]")
        return recorded

    monkeypatch.setattr(build_job, "load_project", paused)
    kernel = FakeKernel()

    refused = _refused_before_dispatch(project, version, kernel)

    assert (refused.code, refused.path) == ("build.source_changed", "source/assembly.toml")


def test_an_assembly_file_gone_from_the_staged_source_after_the_parts_fails_the_build(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The lamp's assembly.toml, which the build read with its record, is gone from the job's source once the parts
    built, as a split assembly/*.toml would be: the build still owes an assembly, so it sends no assemble stage and
    fails with build.source_changed, never a parts-only success with a receipt."""
    project, version, _ = lamp
    kernel = _RemovingAfterParts(gone="assembly.toml")

    done = _built(project, version, kernel)

    assert kernel.assembles == []
    assert [row["state"] for row in done.rows] == ["built"] * len(LAMP_PARTS)
    assert [(finding.code, finding.path) for finding in done.errors] == [
        ("build.source_changed", "source/assembly.toml")
    ]
    assert (done.failed, done.assembly) == (True, "not_run")
    assert not (done.job.folder / "receipt.json").exists()


def test_a_scene_file_removed_after_the_measurement_of_a_build_with_a_failed_part_withdraws_the_assembly_s_credit(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The assembly built, then LMP-0001's STEP is replaced before the measurement, so the part fails and no
    receipt is due; the scene STEP is removed once checks.json is published. The build rechecks the assembly's files
    anyway: the assembly is not_run in the payload, with build.output_changed after the part's error."""
    project, version, _ = lamp
    measured, publish = build_job._measured, build_job.publish_in_job

    def damaged(job: Any, plan: Any) -> Any:
        (job.folder / "step" / "LMP-0001.step").write_bytes(b"other bytes, not the ones the kernel gave\n")
        return measured(job, plan)

    def then_remove(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            (job.folder / SCENE_FILES[0]).unlink()
        return published

    monkeypatch.setattr(build_job, "_measured", damaged)
    monkeypatch.setattr(build_job, "publish_in_job", then_remove)

    done = _built(project, version)

    assert [row["state"] for row in done.rows if row["state"] != "built"] == ["failed"]
    assert [(finding.code, finding.path) for finding in done.errors] == [
        ("build.output_changed", "kernel"),
        ("build.output_changed", SCENE_FILES[0]),
    ]
    assert (done.failed, done.assembly, done.payload()["assembly"]) == (True, "not_run", "not_run")
    assert not (done.job.folder / "receipt.json").exists()


# ---- PR #1199 review r1: the documents' record, their bounds, and the plan before dispatch ----------------------


@dataclass
class _RetitlingAssembly(FakeKernel):
    """A kernel that, while it answers the assemble stage, puts another valid title in the job's staged
    benchhand.toml, replaced whole as an editor saves it."""

    def build_assemble(
        self, kernel: KernelName, out_dir: Path, stage: KernelBuildAssembleInput
    ) -> KernelAssembly:
        settings = out_dir.parent / "source" / "benchhand.toml"
        edited = settings.read_text().replace('title = "Lamp arm"', 'title = "Desk lamp, edited"')
        assert edited != settings.read_text()
        aside = settings.with_name("benchhand.toml.edit")
        aside.write_text(edited)
        os.replace(aside, settings)
        return super().build_assemble(kernel, out_dir, stage)


def test_a_title_edited_in_the_staged_source_during_the_assembly_isn_t_in_the_report_of_the_saved_version(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """PR #1199 review r1 (P1): the staged benchhand.toml gets another title while the assemble stage runs. The
    report is made from the record the build read before any part ran, so it names the saved version's title,
    "Lamp arm", under that version, never the edited one."""
    project, version, _ = lamp

    done = _built(project, version, _RetitlingAssembly())

    assert not done.failed, done.errors
    report = _json(done.job.folder / "report" / "report.json")
    assert (report["version"], report["identity"]["title"]) == (version, "Lamp arm")


@dataclass
class _Sending(FakeKernel):
    """A kernel that keeps each ``parts`` stage it is sent, as it was sent."""

    sent: list[KernelBuildPartsInput] = field(default_factory=list)

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        self.sent.append(stage)
        return super().build_parts(kernel, out_dir, stage)


def test_a_parameter_edited_in_the_staged_source_once_the_record_is_pinned_isn_t_sent_to_the_kernel(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1199 delta review (P0): once the build read its record, the staged LMP-0004 part.toml is replaced whole, as
    an editor saves it, with grip_flutes 21 for the saved 20, a geometry input of its model, while the stage's
    output folder is made. The stage is sent as it was planned from the record the build read: the provider gets
    20, and the report and the parts describe one revision."""
    project, version, _ = lamp
    make = build_job._stage_folder

    def then_edit(job: Any, name: KernelName, pns: Any) -> Any:
        part = job.source / "parts" / "LMP-0004" / "part.toml"
        edited = part.read_text().replace("grip_flutes = 20\n", "grip_flutes = 21\n")
        assert edited != part.read_text()
        aside = part.with_name("part.toml.edit")
        aside.write_text(edited)
        os.replace(aside, part)
        return make(job, name, pns)

    monkeypatch.setattr(build_job, "_stage_folder", then_edit)
    kernel = _Sending()

    done = _built(project, version, kernel)

    (stage,) = kernel.sent
    (part,) = [each for each in stage.parts if each.pn == "LMP-0004"]
    assert part.model_dump(mode="json", by_alias=True)["parameters"]["grip_flutes"] == 20
    folder = done.job.folder / "kernel" / "cadquery" / "parts" / "LMP-0004"
    assert Path(part.outputs.step) == folder / "part.step"
    assert (done.failed, (done.job.folder / "receipt.json").is_file()) == (False, True)


def test_a_viewer_page_past_the_bound_once_its_glb_is_inlined_is_never_rendered_and_fails_the_build(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1199 review r1 (P1): the scene GLB fits the bound of a build output on its own, but the viewer's page
    with it inlined doesn't. The build sizes the page before rendering it: the renderer is never called, the build
    fails with build.viewer_refused, and neither the page nor a receipt exists."""
    project, version, _ = lamp
    rendered: list[bytes] = []
    monkeypatch.setattr(
        build_documents, "DOCUMENT_MAX_BYTES", len(lamp_scene_glb(project)) + 16, raising=False
    )
    monkeypatch.setattr(build_documents, "render_viewer", lambda glb, *_: rendered.append(glb) or "")

    done = _built(project, version)

    assert rendered == []
    assert [finding.code for finding in done.errors] == ["build.viewer_refused"]
    _no_documents(done)


def test_a_report_file_one_byte_past_the_bound_fails_the_build_with_no_report_file_published(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1199 review r1 (P1): the report's renderer gives a PDF one byte past the bound of a build output. The
    build refuses it before publishing any file of the report: build.report_refused, no report file, no receipt."""
    project, version, _ = lamp
    limit = 8 << 20
    render = build_documents.render_report

    def oversized(report: Any, **kwargs: Any) -> Any:
        return {**render(report, **kwargs), "report/report.pdf": b"%PDF-" + b"x" * (limit - 4)}

    monkeypatch.setattr(build_documents, "DOCUMENT_MAX_BYTES", limit, raising=False)
    monkeypatch.setattr(build_documents, "render_report", oversized)

    done = _built(project, version)

    assert [(finding.code, finding.path) for finding in done.errors] == [
        ("build.report_refused", "report/report.pdf")
    ]
    _no_documents(done)


def test_a_build_plans_its_outputs_before_it_sends_any_stage(
    lamp: tuple[World, str, pygit2.Oid], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1199 review r1 (P2): every output is planned before dispatch (design-v8.7 §2 Required outputs): the plan
    is made once, before the kernel is sent its first stage."""
    project, version, _ = lamp
    kernel = FakeKernel()
    planned: list[int] = []
    plan = build_job.planned_outputs

    def planning(registry: Any, parts: Any, **options: Any) -> Any:
        planned.append(len(kernel.asked))
        return plan(registry, parts, **options)

    monkeypatch.setattr(build_job, "planned_outputs", planning)

    done = _built(project, version, kernel)

    assert (planned, done.failed) == ([0], False)


def test_a_version_with_no_assembly_builds_with_its_documents_skipped_for_that_reason(tmp_path: Path) -> None:
    """PR #1199 review r1 (P2): a version with no assembly file sends no assemble stage, so the build has no
    viewer or report; a warning on assembly.toml says why, beside their output.missing, and the build of every part
    still gets its receipt."""
    project = world(tmp_path, lamp=True)
    (project.folder / "assembly.toml").unlink()
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        version = saved(project.save("the lamp, no assembly yet")).version

    done = _built(project, version)

    skipped = [(each.code, each.path) for each in done.findings if each.code == "build.documents_skipped"]
    assert skipped == [("build.documents_skipped", "assembly.toml")]
    message = next(each.message for each in done.findings if each.code == "build.documents_skipped")
    fix = 'add assembly.toml that places each part once, such as [occurrence.lmp-0001-1] with pn = "LMP-0001"'
    assert fix in message
    assert [role for role in DOCUMENTS if role in _present(done)["report"]["missing"]] == DOCUMENTS
    assert (done.failed, done.assembly) == (False, "not_run")
    assert (done.job.folder / "receipt.json").is_file()


def test_an_assembly_that_places_a_part_the_record_has_no_file_of_fails_the_build_naming_its_part_toml(
    tmp_path: Path,
) -> None:
    """The assembly places ``LMP-0099``, which has no ``parts/LMP-0099/part.toml``: the build sends no assemble stage
    and fails with ``record.missing`` at that path, every part built and no receipt."""
    project = world(tmp_path, lamp=True)
    assembly = project.folder / "assembly.toml"
    assembly.write_text(assembly.read_text() + '\n[occurrence.ghost]\npn = "LMP-0099"\n')
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        version = saved(project.save("the lamp, a part the record lacks")).version
    kernel = FakeKernel()

    done = _built(project, version, kernel)

    assert kernel.assembles == []
    assert [row["state"] for row in done.rows] == ["built"] * len(LAMP_PARTS)
    assert [(finding.code, finding.path, finding.subject) for finding in done.errors] == [
        ("record.missing", "parts/LMP-0099/part.toml", "LMP-0099")
    ]
    assert (done.failed, done.assembly) == (True, "not_run")
    assert not (done.job.folder / "receipt.json").exists()


def test_a_version_that_holds_no_part_with_a_model_makes_no_job_and_says_so(tmp_path: Path) -> None:
    source = tmp_path / "source"
    (source / "parts").mkdir(parents=True)
    (source / "benchhand.toml").write_text('[project]\ntitle = "Nothing yet"\nunits = "mm"\n')
    (source / "spec.md").write_text("Nothing is modelled yet.\n")
    (tmp_path / "world").mkdir()
    project = world(tmp_path / "world", source=source)
    version = saved(project.save("nothing to build")).version
    kernel = FakeKernel()

    stopped = build_version(project.open(), kernel, BuildCall(version, new_ulid()))

    assert isinstance(stopped, Finding)
    assert (stopped.code, stopped.path, stopped.subject) == ("build.request_invalid", "parts", version)
    assert kernel.asked == []


def test_a_part_the_plan_refuses_is_a_failed_row_with_its_finding_and_the_others_still_build(
    tmp_path: Path,
) -> None:
    """LMP-0004 names a kernel no provider builds, so it is refused before any stage is sent: its row fails with the
    plan's finding, and every other part is built."""
    project = world(tmp_path, lamp=True)
    knuckle = project.folder / "parts" / "LMP-0004" / "part.toml"
    knuckle.write_text('kernel = "nonesuch"\n' + knuckle.read_text())
    version = saved(project.save("the lamp, a kernel nobody builds on")).version

    done = _built(project, version, FakeKernel())

    rows = {row["pn"]: row for row in done.rows}
    assert (rows["LMP-0004"]["state"], rows["LMP-0004"]["error"]["code"]) == (
        "failed",
        "build.kernel_unknown",
    )
    assert {pn: row["state"] for pn, row in rows.items() if pn != "LMP-0004"} == {
        pn: "built" for pn in LAMP_PARTS if pn != "LMP-0004"
    }
    assert [
        (finding.code, finding.subject) for finding in done.errors if finding.code == "build.kernel_unknown"
    ] == [("build.kernel_unknown", "LMP-0004")]
    assert done.failed


def test_a_part_folder_renamed_away_after_staging_stops_the_build_before_any_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-zr467 (PR #1384 review, P0): with no assembly to name the parts, the staged ``parts/LMP-0004`` is
    renamed away just after the job stages it. The build takes its parts from the version's manifest as well as from
    the staged folders, so the missing part is ``build.source_changed`` before any part is asked, never a receipt
    for the other parts with LMP-0004 and its checks dropped."""
    project = world(tmp_path, lamp=True)
    (project.folder / "assembly.toml").unlink()
    with saving_failed_checks():  # a version an older benchhand saved over its failed save checks
        version = saved(project.save("the lamp, no assembly yet")).version
    _after_open_job(
        monkeypatch,
        lambda folder: os.rename(folder / "source/parts/LMP-0004", folder / "source/LMP-0004-moved"),
    )
    kernel = FakeKernel()

    refused = _refused_before_dispatch(project, version, kernel)

    assert (refused.code, refused.path) == ("build.source_changed", "source/parts/LMP-0004/part.toml")
