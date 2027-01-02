# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A kernel provider for the host's tests (spec 016): ``python fake_kernel_provider.py``. It serves ``kernel/inspect``
and answers a ``measure`` with a distance of 12.5 mm, and a ``joint_sweep`` with a pass of each side of each moving
joint at its authored travel and ``not_applicable`` for each fixed one, and a ``mount_distance`` with each mount's
point on both sides (distance 0), and a ``kernel/export`` with one mesh of one triangle per
destination the request names: a binary STL whose header, or a complete 3MF package (content types, relationships
and a model with its build item) whose model metadata, says ``<format> of <pn>``. Its bytes are fixed by that text:
``api.kernel_support.mesh_bytes`` builds the same files apart from it, so a test compares the published bytes. A
``mass_props`` of a tool works until the host cancels it. A build job's process plugins (M3.7e) get a whole answer:
an ``inspect``, ``wall_thickness`` or ``mass_props`` whose ``outDir`` is in the job's ``process/`` folder measures each
part it names at ``MEASURED_BOX``, with a sampled wall of ``WALL_MM`` and a mass from the part's density, and so does an ``inspect`` in
its ``plates/`` folder (M6.6a); an export's ``plates`` are held to the production exporter's request rules
(``benchhand_kernel.export``), and each gets its 3MF as that exporter writes it from its items' own 3MFs, a STEP
whose text is ``step of <name>`` and a readback that passes; with ``withhold-plate`` the reply leaves the last
plate out. A ``kernel/build`` of the ``parts`` stage passes each part: it writes
the part's STEP, whose text is ``STEP of <pn>``, its GLB, features and build record at the request's destinations
and lists each under its role, except a part whose parameters hold ``fail = true``, which fails with
``kernel.model_failed`` (design-v8.7 §5 Build; M3.7). Each build record holds the part's ``parameters`` as they
arrived, so a test reads their JSON types. An ``assemble`` stage reads each geometry file once and fails with
``kernel.geometry_mismatch`` unless its sha256 is the one named, then writes each model's four files, whose text is
``<output> of <model>``, and a scene GLB of the scene tree it was sent, each occurrence marked
(``viewer/glb_support.py``), at the request's destinations and lists each under its role. It reads no other geometry:
what a test checks is that the request reached it as the host built it. The provider's name is its first argument,
``kernel-build123d`` when it has none.
Its second argument, when given, is a way its ``kernel/build`` reply is wrong, for the host's checks of it:
``empty-step``, each STEP with no bytes; ``step-elsewhere``, each STEP written and listed at another name in the
part's folder; ``two-rows``, a failing row beside each passing one. With ``measured`` the reply is right, and each
build record is a whole ``record/part-build`` one, as a kernel of protocol 2.11.0 writes: it names the part's STEP at
its canonical entry ``parts/<pn>.step`` with that STEP's sha256 and measures its one solid at ``MEASURED_BOX`` and
the identity, so a FreeCAD document of the build has an expected tree. Its ``assemble`` reply is otherwise whole but
wrong in one way: ``assemble-coverage-fail`` and ``assemble-coverage-unknown``, that coverage;
``assemble-stale-sha256``, a product STEP written with other bytes than the ones its output's sha256 names, as when
the file is replaced between the worker's result and the artifact list; ``assemble-short-bin``, a product GLB whose
binary chunk runs past its end. With ``no-oracle`` its export reads no print file back, as a kernel environment
without lib3mf or trimesh: each part's readback and each plate's is ``unknown`` with ``readback.oracle_missing``
(bead bhn-pc07o). It lists ``integer-parameters`` and ``step-import``,
as a kernel provider built for protocol schema 2.24.0 does, except with the second argument ``outdated``, which
lists neither, as an older provider (beads bhn-ni4ib.43, bhn-jathi). With ``deaf``, its ``parts`` stage writes ``deaf.json`` in the
request's ``outDir``, naming its pid and process group, and then ignores the protocol's cancel and never answers, so
only the host's kill at the end of the cancel grace ends it (PR #1227 review r1). With ``gated=<folder>``, it takes two
requests at once, and each part of a ``parts`` request is gated by the named pipes of ``<folder>`` that name it
(bead bhn-li8vg): with ``<pn>.deaf`` the request writes its pid and process group to that pipe, before it writes
anything, and then ignores the cancel as ``deaf`` does; with ``<pn>.arrived`` and ``<pn>.release`` it writes its
files, then its pid and process group to the first, and answers only once the test has opened the second and
closed it. Each open of a pipe waits for the test's end of it, so the test reads each arrival, and lets each
request on, with no polling. With ``topopt``, each part's
features document holds that part alone, with the planes ``fixed_end``, ``load_strip`` and ``top_pad`` a topology
run names, as ``topopt.test_run.features_of`` writes it (PR #1269 review r1)."""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import struct
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import Status
from benchhand_provider import (
    Context,
    Coverage,
    HookParamsBase,
    HookResultBase,
    Needs,
    Provider,
    ProviderOptions,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the host's tests, for viewer.glb_support
from viewer.glb_support import leaves_of, pack, scene_document  # noqa: E402

KERNEL = {"name": "build123d", "version": "0.13.0"}
MEASURED_BOX = [0.0, 0.0, 0.0, 10.0, 10.0, 15.0]
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
IDENTITY_3X3 = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]
STALL_SECONDS = 120.0
WALL_MM = 2.5
_VOLUME_MM3 = 1500.0
_CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/></Types>'
)
_RELATIONSHIPS = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'
)
_MODEL = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<model unit="millimeter" xml:lang="en-US" '
    'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><metadata name="fake">{text}</metadata>'
    '<resources><object id="1" name="fake" type="model"><mesh><vertices><vertex x="0" y="0" z="0"/>'
    '<vertex x="1" y="0" z="0"/><vertex x="0" y="1" z="0"/></vertices><triangles><triangle v1="0" v2="1" v3="2"/>'
    '</triangles></mesh></object></resources><build><item objectid="1"/></build></model>'
)


def _mesh(fmt: str, text: str) -> bytes:
    if fmt == "stl":
        triangle = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
        return text.encode().ljust(80, b" ")[:80] + struct.pack("<I", 1) + triangle
    buffer = io.BytesIO()
    entries = (
        ("[Content_Types].xml", _CONTENT_TYPES),
        ("_rels/.rels", _RELATIONSHIPS),
        ("3D/3dmodel.model", _MODEL.format(text=text)),
    )
    with zipfile.ZipFile(buffer, "w") as package:
        for name, data in entries:
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            package.writestr(info, data.encode("utf-8"))
    return buffer.getvalue()


NAME = sys.argv[1] if len(sys.argv) > 1 else "kernel-build123d"
WRONG = sys.argv[2] if len(sys.argv) > 2 else None
GATED = "gated="
GATES = Path(WRONG.removeprefix(GATED)) if WRONG is not None and WRONG.startswith(GATED) else None
"""The folder of the named pipes that gate each part of a ``parts`` request, with ``gated=<folder>``."""
NO_ORACLE = "no-oracle"
_UNREAD = {"status": "unknown", "failures": [], "reason": "readback.oracle_missing"}
"""The readback of a print pair or a plate on a kernel environment without lib3mf or trimesh."""
FEATURES = ("progress", "artifacts", "cancel", "project-root")
provider = Provider(
    NAME,
    "1.0.0",
    ProviderOptions(
        needs=Needs(freecad=False, chromium=False, network=False),
        max_in_flight=1 if GATES is None else 2,
        optional_features=FEATURES
        if WRONG == "outdated"
        else (*FEATURES, "integer-parameters", "step-import"),
    ),
)


def _swept(asked: dict[str, Any]) -> list[dict[str, Any]]:
    """A ``joint_sweep`` reply's subjects: each side of a moving joint passes with its authored travel, and each fixed
    joint is ``not_applicable``, as the kernel answers a scene with no collision."""
    subjects: list[dict[str, Any]] = []
    for joint in asked["joints"]:
        if joint["type"] == "fixed":
            subjects.append({"joint": joint["joint"], "status": "not_applicable", "reason": "fixed_joint"})
            continue
        unit = "deg" if joint["type"] == "revolute" else "mm"
        for side, end in zip(("low", "high"), joint["range"], strict=True):
            travel = abs(end - joint["nominal"])
            run = {"joint": joint["joint"], "side": side, "unit": unit, "deflection_mm": 0.05}
            samples = (
                math.floor(travel) + 1 + (travel > math.floor(travel))
            )  # nominal, each whole step, the end
            subjects.append({**run, "samples": samples, "left_out": [], "status": "pass", "measured": travel})
    return subjects


def _mounted(asked: dict[str, Any]) -> list[dict[str, Any]]:
    """A ``mount_distance`` reply's rows: each mount's point lies on both sides, at the parent's placement of it."""
    placed = {each["occurrence"]: each for each in asked["occurrences"]}
    rows = []
    for mount in asked["mounts"]:
        matrix = placed[mount["parent"]]["placement"]
        world = [
            sum(matrix[4 * row + column] * mount["point"][column] for column in range(3))
            + matrix[4 * row + 3]
            for row in range(3)
        ]
        sides = {
            key: {"occurrence": mount[key], "pn": placed[mount[key]]["pn"], "distance_mm": 0.0}
            for key in ("parent", "child")
        }
        rows.append({"joint": mount["joint"], "world_mm": world, **sides})
    return rows


_SWEEP_COVERAGE = {
    "sweep-coverage-unknown": Coverage(status=Status.unknown, reason="high endpoint not reached")
}
"""The coverage of a sweep reply wrong in the way ``WRONG`` names: one the kernel didn't finish."""


def _part_values(asked: dict[str, Any]) -> list[dict[str, Any]]:
    """Each named part's entry of a build's ``inspect``, ``wall_thickness`` or ``mass_props``."""
    densities = {each["pn"]: each["gPerCm3"] for each in asked.get("densities") or ()}
    rows = []
    for pn in asked["parts"]:
        if asked["operation"] == "inspect":
            box = {"min": MEASURED_BOX[:3], "max": MEASURED_BOX[3:]}
            strict = {"status": "pass", "failures": []}
            row = {
                "pn": pn,
                "valid": True,
                "solids": 1,
                "strict_boolean": strict,
                "faces": 6,
                "bounds_mm": box,
            }
        elif asked["operation"] == "wall_thickness":
            row = {"pn": pn, "status": "sampled", "sampled_min_mm": WALL_MM, "at": [0.0, 0.0, 0.0]}
            row |= {"samples": 120, "coverage": 1.0}
        else:
            row = {"pn": pn, "volume_mm3": _VOLUME_MM3, "centre_mm": [5.0, 5.0, 7.5]}
            if pn in densities:
                row["mass_g"] = _VOLUME_MM3 * densities[pn] / 1000
        rows.append(row)
    return rows


@provider.hook("kernel", "inspect")
def inspect(params: HookParamsBase, ctx: Context) -> HookResultBase:
    assert isinstance(params.input, dict)
    operation = params.input["operation"]
    stalled = None if GATES is None else GATES / f"{operation}.deaf"
    if (
        stalled is not None and stalled.is_fifo()
    ):  # an operation the kernel can't stop, as OCCT's strict Boolean
        _announce(stalled)  # says it arrived, then ignores the cancel, as a deaf ``parts`` request does
        time.sleep(STALL_SECONDS)
    folders = Path(ctx.out_dir).parts
    measured = "process" in folders or (operation == "inspect" and "plates" in folders)
    if operation in {"inspect", "wall_thickness", "mass_props"} and measured:
        output = {"operation": operation, "kernel": KERNEL, "values": {"parts": _part_values(params.input)}}
        return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=[], output=output)
    if operation == "mass_props":  # works until it is cancelled: the host's call budget ends it
        ctx.wait_cancelled(STALL_SECONDS)
        ctx.raise_if_cancelled()
    if params.input["operation"] == "joint_sweep":
        subjects = _swept(params.input)
        if WRONG == "sweep-measured-true":  # a JSON true where the high side's travel goes
            subjects = [
                {**each, "measured": True} if each.get("side") == "high" else each for each in subjects
            ]
        output = {"operation": "joint_sweep", "kernel": KERNEL, "values": {"subjects": subjects}}
        coverage = _SWEEP_COVERAGE.get(WRONG or "", Coverage(status=Status.pass_))
        return HookResultBase(coverage=coverage, artifacts=[], output=output)
    if params.input["operation"] == "mount_distance":
        output = {
            "operation": "mount_distance",
            "kernel": KERNEL,
            "values": {"mounts": _mounted(params.input)},
        }
        return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=[], output=output)
    assert params.input["operation"] == "measure"
    values = {"distance_mm": 12.5, "method": "exact"}
    output = {"operation": "measure", "kernel": KERNEL, "values": values}
    return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=[], output=output)


@provider.hook("kernel", "export")
def export(params: HookParamsBase, ctx: Context) -> HookResultBase:
    assert isinstance(params.input, dict)
    if WRONG == "export-fails":  # as a provider killed mid-export answers: the print files are never made
        raise RuntimeError("the fixture's export fails")
    files, checks, artifacts = [], [], []
    for output in params.input["outputs"]:
        data = _mesh(output["format"], f"{output['format']} of {output['pn']}")
        name = Path(output["path"]).relative_to(ctx.out_dir).as_posix()
        artifact = ctx.write_artifact(name, data, f"model/{output['format']}", f"export-{output['format']}")
        artifacts.append(artifact)
        files.append(
            {
                "pn": output["pn"],
                "format": output["format"],
                "path": output["path"],
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            }
        )
        checks.append({"pn": output["pn"], "format": output["format"], "closed": True, "outward": True})
    result: dict[str, Any] = {"kernel": KERNEL, "files": files, "checks": checks}
    if WRONG == NO_ORACLE:  # each print pair written and none read back, as on a host without lib3mf
        pairs = sorted({each["pn"] for each in files})
        result["readback"] = [{"pn": pn, **_UNREAD} for pn in pairs]
    if params.input.get("plates"):
        refused = _refused(params.input)
        if (
            refused is not None
        ):  # as the provider answers a request it refuses: no value, the reason in coverage
            output = {"kernel": KERNEL, "files": [], "checks": []}
            return HookResultBase(
                coverage=Coverage(status=Status.unknown, reason=refused), artifacts=[], output=output
            )
        plates = params.input["plates"]
        kept = plates[:-1] if WRONG == "withhold-plate" else plates
        result["plates"] = [_plate(plate, ctx, artifacts) for plate in kept]
    return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=artifacts, output=result)


def _production() -> bool:
    """Whether the production exporter is importable: an environment whose ``benchhand_kernel`` is a synthetic wheel
    of the host's tests has none, and gets the plates of before, whose 3MF is text no 3MF reader opens."""
    try:
        import benchhand_kernel.export  # noqa: F401, PLC0415
    except ImportError:
        return False
    return True


def _refused(asked: dict[str, Any]) -> str | None:
    """Why the production exporter, ``benchhand_kernel.export``, refuses the plates request ``asked``, None when it
    takes it: the fixture holds the request to the provider's own rules, not a copy of them."""
    if not _production():
        return None
    from benchhand_contracts.models.provider.protocol_schema import KernelExportInput  # noqa: PLC0415
    from benchhand_kernel.export import _refuse_request  # noqa: PLC0415
    from benchhand_kernel.inspection import Refusal  # noqa: PLC0415

    try:
        _refuse_request(KernelExportInput.model_validate(asked))
    except Refusal as refusal:
        return f"{refusal.code}: {refusal.message}"
    return None


def _plate_3mf(plate: dict[str, Any]) -> bytes:
    """The plate's 3MF as the production exporter writes it (``benchhand_kernel.threemf.dumps_plate``): one object
    per item, the one object of the item's own 3MF, named for its part, and one build item each, shifted to its
    ``at_mm``, unturned."""
    from benchhand_kernel import threemf  # noqa: PLC0415

    objects = []
    for item in plate["items"]:
        (own,) = threemf.read(Path(item["print"]["path"]).read_bytes()).objects
        shift = [float(item["at_mm"][0]), float(item["at_mm"][1]), 0.0]
        objects.append(threemf.PlateObject(item["pn"], own.vertices, own.triangles, [*IDENTITY_3X3, *shift]))
    return threemf.dumps_plate(objects, material=plate.get("material"))


def _plate(plate: dict[str, Any], ctx: Context, artifacts: list[Any]) -> dict[str, Any]:
    """A plate's two files, its 3MF as :func:`_plate_3mf` writes it and its STEP, whose text is ``step of <name>``,
    written and listed, and a readback that passes."""
    files = []
    for output in plate["outputs"]:
        data = (
            _plate_3mf(plate)
            if output["format"] == "3mf" and _production()
            else f"{output['format']} of {plate['name']}".encode()
        )
        name = Path(output["path"]).relative_to(ctx.out_dir).as_posix()
        artifacts.append(
            ctx.write_artifact(name, data, f"model/{output['format']}", f"plate-{output['format']}")
        )
        digest = hashlib.sha256(data).hexdigest()
        files.append(
            {"format": output["format"], "path": output["path"], "sha256": digest, "bytes": len(data)}
        )
    readback = dict(_UNREAD) if WRONG == NO_ORACLE else {"status": "pass", "failures": []}
    return {"name": plate["name"], "files": files, "readback": readback}


def topopt_features(pn: str) -> bytes:
    """A features document holding the part ``pn`` alone, with the three planes a topology run names."""
    patch = {"point_mm": [0.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0], "support_type": "plane"}
    feature = {"kind": "plane_face", "source": "drawing_features", "locator": {"patches": [patch]}}
    names = ("fixed_end", "load_strip", "top_pad")
    document = {"format": "benchhand.features/1", "parts": {pn: {"features": dict.fromkeys(names, feature)}}}
    return json.dumps(document).encode()


def step_text(pn: str) -> bytes:
    """The STEP file the build writes for ``pn``: fixed text, which ``api.kernel_support`` doesn't need to rebuild."""
    return f"ISO-10303-21;\nSTEP of {pn}\nEND-ISO-10303-21;\n".encode()


def measured_record(pn: str, files: dict[str, bytes]) -> dict[str, Any]:
    """A whole build record of ``pn``: its STEP and GLB at their canonical entries, and its one solid measured."""
    low, high = MEASURED_BOX[:3], MEASURED_BOX[3:]
    return {
        "pn": pn,
        "kernel": {"name": "cadquery", "version": "2.5.2"},
        "outputs": [
            {
                "path": f"parts/{pn}.step",
                "sha256": hashlib.sha256(files["step"]).hexdigest(),
                "step_data_sha256": hashlib.sha256(b"").hexdigest(),
            },
            {"path": f"parts/{pn}.glb", "sha256": hashlib.sha256(files["glb"]).hexdigest()},
        ],
        "metrics": {
            "volume_mm3": 1500.0,
            "solids": 1,
            "faces": 6,
            "bounds_mm": {"min": low, "max": high},
            "per_solid": [{"bounds_mm": MEASURED_BOX, "pose": IDENTITY}],
        },
        "readback": {"valid": True, "solids_match": True, "agreement": "agree"},
        "glb": {"faces": 6, "edges_node": 1},
        "warnings": [],
    }


_ROLES = (("step", "model/step"), ("glb", "model/gltf-binary"), ("features", "application/json"))


def _deaf(out_dir: Path) -> None:
    """Say where the request runs, by a rename so no reader sees half of it, then go on past any cancel."""
    ready = out_dir / "deaf.json.tmp"
    ready.write_text(json.dumps({"pid": os.getpid(), "group": os.getpgid(0)}))
    ready.replace(out_dir / "deaf.json")
    time.sleep(STALL_SECONDS)


def _gate(pns: list[str], suffix: str) -> Path | None:
    """The first pipe ``<pn><suffix>`` of ``GATES`` for a part of ``pns``, or None."""
    if GATES is None:
        return None
    return next((GATES / f"{pn}{suffix}" for pn in pns if (GATES / f"{pn}{suffix}").is_fifo()), None)


def _announce(pipe: Path) -> None:
    """Write this process's pid and group to ``pipe``: its open waits for the test to open it for reading."""
    with pipe.open("w", encoding="utf-8") as told:
        told.write(json.dumps({"pid": os.getpid(), "group": os.getpgid(0)}))


def _held(arrived: Path) -> None:
    """Say the request arrived on ``arrived``, then wait for the test to open its ``release`` pipe and close it."""
    _announce(arrived)
    with arrived.with_suffix(".release").open(encoding="utf-8") as release:
        release.read()


@provider.hook("kernel", "build")
def build(params: HookParamsBase, ctx: Context) -> HookResultBase:
    assert isinstance(params.input, dict)
    if params.input["stage"] == "assemble":
        return assemble(params.input, ctx)
    assert params.input["stage"] == "parts"
    if WRONG == "deaf":
        _deaf(Path(ctx.out_dir))
    pns = [part["pn"] for part in params.input["parts"]]
    deaf = _gate(pns, ".deaf")
    if deaf is not None:  # ignores the cancel, as ``deaf`` does
        _announce(deaf)
        time.sleep(STALL_SECONDS)
    rows, artifacts = [], []
    for part in params.input["parts"]:
        pn, outputs = part["pn"], part["outputs"]
        if (part.get("parameters") or {}).get("fail") is True:
            error = {"code": "kernel.model_failed", "message": f"{pn}'s model raised"}
            rows.append({"pn": pn, "status": "fail", "error": error, "warnings": []})
            continue
        step = b"" if WRONG == "empty-step" else step_text(pn)
        features = topopt_features(pn) if WRONG == "topopt" else b'{"parts":{}}'
        files = {"step": step, "glb": b"glTF of " + pn.encode(), "features": features}
        for role, media in _ROLES:
            name = Path(outputs[role]).relative_to(ctx.out_dir).as_posix()
            if role == "step" and WRONG == "step-elsewhere":
                name = name.replace("part.step", "other.step")
            artifacts.append(ctx.write_artifact(name, files[role], media, role))
        record = Path(outputs["record"]).relative_to(ctx.out_dir).as_posix()
        written = (
            measured_record(pn, files)
            if WRONG == "measured"
            else {"pn": pn, "parameters": part.get("parameters") or {}}
        )
        artifacts.append(
            ctx.write_artifact(record, json.dumps(written).encode(), "application/json", "part-build")
        )
        rows.append({"pn": pn, "status": "pass", "seconds": 0.01, "warnings": [], "record": record})
        if WRONG == "two-rows":
            error = {"code": "kernel.model_failed", "message": f"{pn}'s model raised"}
            rows.append({"pn": pn, "status": "fail", "error": error, "warnings": []})
    kernel = {**KERNEL, "name": NAME.removeprefix("kernel-")}
    output = {"stage": "parts", "kernel": kernel, "parts": rows}
    arrived = _gate(pns, ".arrived")
    if arrived is not None:
        _held(arrived)
    return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=artifacts, output=output)


_ASSEMBLED = (
    ("productStep", "product-step", "model/step"),
    ("sceneStep", "scene-step", "model/step"),
    ("productGlb", "product-glb", "model/gltf-binary"),
    ("sceneGlb", "scene-glb", "model/gltf-binary"),
)

_PASS = Coverage(status=Status.pass_)
_ASSEMBLE_COVERAGE = {
    "assemble-coverage-fail": Coverage(status=Status.fail, reason="kernel.assembly_failed: one tree failed"),
    "assemble-coverage-unknown": Coverage(
        status=Status.unknown, reason="kernel.input_missing: no GLB judged"
    ),
}


def assembled_text(key: str, model: str, tree: dict[str, Any]) -> bytes:
    """The file the ``assemble`` stage writes for the output ``key`` of ``model``: fixed text; for the scene GLB the
    GLB of the scene tree of ``tree``, each occurrence and joint marked as the kernel marks it, so the build renders its
    viewer page from it; and for the product GLB a whole GLB 2.0 file of one triangle, read from its binary chunk, whose JSON names that
    text. With ``assemble-short-bin`` each GLB's binary chunk declares more bytes than it holds, its outer length
    still the file's own."""
    text = f"{key} of {model}\n"
    if key not in ("productGlb", "sceneGlb"):
        return text.encode()
    if key == "sceneGlb":
        document, blob = scene_document(leaves_of(tree["scene"]), tree.get("joints", ()))
        return pack(document, blob, declared=len(blob) + 64 if WRONG == "assemble-short-bin" else None)
    blob = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    document = {
        "asset": {"version": "2.0"},
        "extras": {"of": text},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": model, "mesh": 0}],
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
        "buffers": [{"byteLength": len(blob)}],
    }
    data = json.dumps(document).encode()
    data += b" " * (-len(data) % 4)
    declared = len(blob) + (64 if WRONG == "assemble-short-bin" else 0)
    body = struct.pack("<I", len(data)) + b"JSON" + data + struct.pack("<I", declared) + b"BIN\0" + blob
    return b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body


def assemble(stage: dict[str, Any], ctx: Context) -> HookResultBase:
    """The ``assemble`` stage: each geometry file read once and checked against its sha256, as the real provider
    does, then each model's four files written at the request's destinations and listed under their roles."""
    for part in stage["geometry"]:
        for kind in ("step", "glb"):
            ref = part[kind]
            if hashlib.sha256(Path(ref["path"]).read_bytes()).hexdigest() != ref["sha256"]:
                reason = f"kernel.geometry_mismatch: {part['pn']}'s {kind} isn't the bytes named"
                return HookResultBase(coverage=Coverage(status=Status.fail, reason=reason), artifacts=[])
    models, artifacts = [], []
    trees = {tree["model"]: tree for tree in stage["trees"]}
    for outputs in stage["outputs"]:
        files = []
        for key, role, media in _ASSEMBLED:
            data = assembled_text(key, outputs["model"], trees[outputs["model"]])
            written = (
                b"replaced " + data if key == "productStep" and WRONG == "assemble-stale-sha256" else data
            )
            name = Path(outputs[key]).relative_to(ctx.out_dir).as_posix()
            artifacts.append(ctx.write_artifact(name, written, media, role))
            files.append({"path": outputs[key], "sha256": hashlib.sha256(data).hexdigest()})
        models.append({"model": outputs["model"], "files": files})
    kernel = {**KERNEL, "name": NAME.removeprefix("kernel-")}
    output = {"stage": "assemble", "kernel": kernel, "models": models}
    return HookResultBase(
        coverage=_ASSEMBLE_COVERAGE.get(WRONG or "", _PASS), artifacts=artifacts, output=output
    )


if __name__ == "__main__":
    provider.run()
