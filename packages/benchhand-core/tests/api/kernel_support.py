# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the kernel tool tests share (spec 016): a lamp-arm project with a sealed version or a staged build whose STEP
files hold their own volume, and a fake kernel provider behind the link of ``benchhand_core.kernel.link``.

The fake answers as the real provider does for the request it is sent: the volume of a part is the number in its STEP
file, so a request that reaches the wrong file gives the wrong answer. It records each request it is sent, so a test
can see what the host put in it. A fake stands in for OCCT only; the host, the chain and the storage are the real
ones."""

from __future__ import annotations

import hashlib
import io
import itertools
import shutil
import struct
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.kernel.link import KernelReply
from benchhand_core.middleware import CallState
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.storage.hashing import snapshot as record_snapshot
from benchhand_core.storage.layout import ProjectLayout
from benchhand_core.storage.staging import BuildWriter
from flow.conftest import copy_lamp_arm
from record.evidence.conftest import BUILD_DIGEST, seal, sha256
from record.evidence.conftest import snapshot as seal_snapshot

PARTS = ("LMP-0001", "LMP-0002", "LMP-0003", "LMP-0004")
VOLUMES = {"LMP-0001": 1000.0, "LMP-0002": 2000.0, "LMP-0003": 3000.0, "LMP-0004": 4000.0}
DENSITY = 1.27
"""The density of the lamp-arm's one material profile in the test's record, in g/cm3."""
KERNEL = {"name": "build123d", "version": "0.13.0"}
MATERIALS = "design/manufacturing/materials.yaml"
_DENSITY_YAML = """    properties:
      - name: density
        value:
          status: known
          value: {{value: {density}, units: g_cm3}}
          sources: [{{kind: user, reference: a stated figure, origin: the owner}}]
          basis: user_declared
        conditions:
          test_standard: {{status: not_applicable, reason: a bulk property}}
          temperature: {{status: not_applicable, reason: a bulk property}}
          conditioning: unknown
"""


_ONE_TRIANGLE = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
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


def mesh_bytes(fmt: str, text: str) -> bytes:
    """A fake export of one triangle that says ``text``: a binary STL whose header holds it, or a complete 3MF
    package (its content types, its relationships and a model with one object and its build item) whose model
    metadata does. The same ``fmt`` and ``text`` give the same bytes."""
    if fmt == "stl":
        return text.encode().ljust(80, b" ")[:80] + struct.pack("<I", 1) + _ONE_TRIANGLE
    return package_of(_MODEL.format(text=text))


def package_of(model: str, relationships: str = _RELATIONSHIPS) -> bytes:
    """A 3MF package, a zip of stored entries with fixed dates, whose model part holds ``model``."""
    buffer = io.BytesIO()
    entries = (
        ("[Content_Types].xml", _CONTENT_TYPES),
        ("_rels/.rels", relationships),
        ("3D/3dmodel.model", model),
    )
    with zipfile.ZipFile(buffer, "w") as package:
        for name, text in entries:
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            package.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()


def step_bytes(volume: float) -> bytes:
    """The STEP file of a fake part: it holds its volume, which is all the fake kernel measures."""
    return f"volume={volume}\n".encode()


def set_density(root: Path, density: float) -> None:
    """The record's one material profile, with a density property of ``density`` g/cm3."""
    path = root / MATERIALS
    head = path.read_text(encoding="utf-8").split("    properties:")[0]
    path.write_text(head + _DENSITY_YAML.format(density=density), encoding="utf-8")


def set_colour(root: Path, pn: str, colour: str) -> None:
    """The print colour of part ``pn``, in its intent."""
    path = root / f"design/parts/{pn}/part.yaml"
    text = path.read_text(encoding="utf-8")
    key = "  material_profile: petg"
    assert key in text, "the part's intent names no petg material profile"
    path.write_text(text.replace(key, f'{key}\n  color: "{colour}"', 1), encoding="utf-8")


def lamp_arm(tmp_path: Path, factory: pytest.TempPathFactory) -> Path:
    """A project root: the lamp-arm record with a density on its material and a colour on LMP-0001."""
    root = copy_lamp_arm(tmp_path, factory)
    set_density(root, DENSITY)
    set_colour(root, "LMP-0001", "#336699")
    return root


def publish(
    root: Path, label: str = "v1", volumes: Mapping[str, float] = VOLUMES, *, binaries: bool = False
) -> Path:
    """Seal ``label`` of the record at ``root`` under ``.benchhand/sealed/versions/``: the record snapshot, and each
    made part's STEP, GLB and record under ``build/parts/``, which its manifest entry lists. With ``binaries`` the
    manifest lists each STEP and GLB as a binary a clone may lack. Returns the folder."""
    folder = root / ".benchhand" / "sealed" / "versions" / label
    seal_snapshot(root / "design", root / ".benchhand" / "sealed", label)
    parts: dict[str, dict[str, Any]] = {}
    for model in sorted((root / "design" / "parts").glob("*/model.py")):
        pn = model.parent.name
        outputs = (
            [f"parts/{pn}.{suffix}" for suffix in ("step", "glb", "build.json")] if pn in volumes else []
        )
        for output in outputs:
            target = folder / "build" / output
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(
                step_bytes(volumes[pn]) if output.endswith(".step") else f"{output}\n".encode()
            )
        parts[pn] = {"source_sha256": sha256(model), "rev": "X1", "outputs": outputs}
    seal(
        folder,
        version=label,
        kind="versions",
        path=f".benchhand/sealed/versions/{label}",
        build_digest=BUILD_DIGEST,
        carried=[],
        parts=parts,
        **({"binaries": _binaries(parts)} if binaries else {}),
    )
    return folder


def _binaries(parts: Mapping[str, Mapping[str, Any]]) -> list[str]:
    return sorted(
        f"build/{output}"
        for part in parts.values()
        for output in part["outputs"]
        if output.endswith((".step", ".glb"))
    )


def stage(root: Path, job_id: str, volumes: Mapping[str, float] = VOLUMES) -> None:
    """A complete staged build of job ``job_id``: each part's STEP, GLB and record, and the sha256 of the record files
    the build read, which are the assembly, every part's ``part.yaml`` and the material profiles."""
    writer = BuildWriter.start(ProjectLayout(root), job_id)
    rows: dict[str, Any] = {}
    for pn, volume in volumes.items():
        names = {
            f"parts/{pn}.step": step_bytes(volume),
            f"parts/{pn}.glb": b"glb",
            f"parts/{pn}.build.json": b"{}",
        }
        for name, data in names.items():
            writer.write_output(name, data)
        rows[pn] = {"source_sha256": "0" * 64, "rev": "X1", "outputs": sorted(names)}
    every_part = sorted(path.parent.name for path in (root / "design" / "parts").glob("*/part.yaml"))
    keys = [
        "assembly.yaml",
        *(f"parts/{pn}/part.yaml" for pn in every_part),
        "manufacturing/materials.yaml",
    ]
    inputs = {key: sha256(root / "design" / key) for key in keys}
    from benchhand_contracts.models.record.bundle_manifest_schema import VersionPart  # noqa: PLC0415

    writer.complete(inputs, {pn: VersionPart.model_validate(row) for pn, row in rows.items()})


RING = {"LMP-0011": 500.0}
"""The volume of the retaining ring, the one part whose occurrences the assembly places away from the origin. A build
that holds its geometry puts its placements in an interference's request."""


def move_occurrence(root: Path) -> None:
    """Move the ring occurrence ``ring-elbow`` of the working assembly 5 mm along z, which changes its placement."""
    path = root / "design" / "assembly.yaml"
    text = path.read_text(encoding="utf-8")
    placed = "translation_mm: [160, -11.005, 40]"
    assert text.count(placed) == 1, "the assembly doesn't place ring-elbow once at [160, -11.005, 40]"
    path.write_text(text.replace(placed, "translation_mm: [160, -11.005, 45]"), encoding="utf-8")


def set_process(root: Path, pn: str, process: str) -> None:
    """The primary process of part ``pn``."""
    path = root / f"design/parts/{pn}/part.yaml"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    found = [index for index, line in enumerate(lines) if line.startswith("process: ")]
    assert len(found) == 1, "the part holds no single process line"
    lines[found[0]] = f"process: {process}\n"
    path.write_text("".join(lines), encoding="utf-8")


def tree_digest(root: Path, *folders: str) -> dict[str, str]:
    """Every file below the given folders of ``root`` with its sha256, which a read tool must leave as it was."""
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for folder in folders
        for path in sorted((root / folder).rglob("*"))
        if path.is_file()
    }


def _volume(geometry: Mapping[str, Any]) -> float:
    text = Path(geometry["step"]["path"]).read_text(encoding="utf-8")
    return float(text.split("=")[1])


@dataclass
class FakeKernel:
    """A kernel provider behind the link. ``refuse`` makes each inspection give its one named refusal, ``cracked``
    names the exports (``(pn, format)``) whose mesh check fails, ``written`` gives the bytes of an export file
    (``(pn, format)``) in place of its own, with a passing check, and ``requests`` holds each request it was sent as
    ``(hook, input)``. An export writes the exact bytes ``export_bytes`` of its file."""

    refuse: str | None = None
    cracked: Sequence[tuple[str, str]] = ()
    written: Mapping[tuple[str, str], bytes] = field(default_factory=dict)
    requests: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    pending: list[Callable[[], None]] = field(default_factory=list)

    def send(self, call: CallState, hook_id: str, out_dir: Path, input_value: dict[str, Any]) -> KernelReply:
        self.requests.append((hook_id, input_value))
        if hook_id == "export":
            return self._export(out_dir, input_value)
        operation = input_value["operation"]
        if self.refuse is not None:
            return self._refused(operation)
        answer = {
            "measure": self._measure,
            "section": self._section,
            "mass_props": self._mass_props,
            "interference": self._interference,
            "inspect": self._inspect,
            "step_query": self._step_query,
        }[operation]
        values, artifacts = answer(input_value)
        output = {"operation": operation, "kernel": KERNEL, "values": values}
        return self._reply("pass", output, artifacts)

    @staticmethod
    def _reply(
        status: str,
        output: dict[str, Any],
        artifacts: tuple[VerifiedArtifact, ...] = (),
        reason: str | None = None,
    ) -> KernelReply:
        coverage = {"status": status, **({"reason": reason} if reason else {})}
        outcome = HookOutcome(status, reason, {"coverage": coverage, "output": output}, artifacts)
        return KernelReply(outcome, "kernel-build123d")

    def _refused(self, operation: str) -> KernelReply:
        invalid = {"code": self.refuse, "message": "the query names a face the part doesn't have"}
        output = {"operation": operation, "kernel": KERNEL, "invalid": invalid}
        return self._reply("fail", output, reason=f"{self.refuse}: {invalid['message']}")

    def _measure(self, request: dict[str, Any]) -> tuple[dict[str, Any], tuple[VerifiedArtifact, ...]]:
        return {"distance_mm": 12.5, "method": "exact"}, ()

    def _section(self, request: dict[str, Any]) -> tuple[dict[str, Any], tuple[VerifiedArtifact, ...]]:
        path = Path(request["svg"])
        data = b"<svg/>\n"
        path.write_bytes(data)
        artifact = VerifiedArtifact(
            path.name, "image/svg+xml", "section", len(data), hashlib.sha256(data).hexdigest(), data
        )
        return {"area_mm2": 100.0, "perimeter_mm": 40.0, "svg": str(path)}, (artifact,)

    def _mass_props(self, request: dict[str, Any]) -> tuple[dict[str, Any], tuple[VerifiedArtifact, ...]]:
        density = {each["pn"]: each["gPerCm3"] for each in request.get("densities", [])}
        wanted = request.get("parts") or [each["pn"] for each in request["geometry"]]
        rows = []
        for geometry in (each for each in request["geometry"] if each["pn"] in wanted):
            volume = _volume(geometry)
            row: dict[str, Any] = {"pn": geometry["pn"], "volume_mm3": volume, "centre_mm": [0.0, 0.0, 0.0]}
            if geometry["pn"] in density:
                row["mass_g"] = volume * density[geometry["pn"]] / 1000
            rows.append(row)
        return {"parts": rows}, ()

    def _interference(self, request: dict[str, Any]) -> tuple[dict[str, Any], tuple[VerifiedArtifact, ...]]:
        names = [each["occurrence"] for each in request["occurrences"]]
        pairs = request.get("pairs") or [{"a": a, "b": b} for a, b in itertools.combinations(names, 2)]
        return {"pairs": [{**pair, "overlap_mm3": 0.0, "components": []} for pair in pairs]}, ()

    def _inspect(self, request: dict[str, Any]) -> tuple[dict[str, Any], tuple[VerifiedArtifact, ...]]:
        wanted = request.get("parts") or [each["pn"] for each in request["geometry"]]
        box = {"min": [0.0, 0.0, 0.0], "max": [10.0, 10.0, 10.0]}
        rows = [
            {
                "pn": pn,
                "valid": True,
                "solids": 1,
                "strict_boolean": {"status": "pass", "failures": []},
                "faces": 6,
                "bounds_mm": box,
            }
            for pn in wanted
        ]
        return {"parts": rows}, ()

    def _step_query(self, request: dict[str, Any]) -> tuple[dict[str, Any], tuple[VerifiedArtifact, ...]]:
        return {"faces": 18}, ()

    def _export(self, out_dir: Path, request: dict[str, Any]) -> KernelReply:
        """Each file asked for holds what the real files follow: the part's volume, colour and material."""
        declared = {each["pn"]: each for each in request["parts"]}
        volumes = {each["pn"]: _volume(each) for each in request["geometry"]}
        files, checks, artifacts = [], [], []
        for output in request["outputs"]:
            pn, fmt, path = output["pn"], output["format"], Path(output["path"])
            text = (
                f"{fmt} {pn} volume={volumes[pn]} {declared[pn].get('colour')} {declared[pn].get('material')}"
            )
            data = self.written.get((pn, fmt), mesh_bytes(fmt, text))
            path.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            artifacts.append(
                VerifiedArtifact(
                    str(path.relative_to(out_dir)), f"model/{fmt}", f"export-{fmt}", len(data), digest, data
                )
            )
            files.append({"pn": pn, "format": fmt, "path": str(path), "sha256": digest, "bytes": len(data)})
            check: dict[str, Any] = {
                "pn": pn,
                "format": fmt,
                "closed": (pn, fmt) not in self.cracked,
                "outward": True,
            }
            if not check["closed"]:
                check["crack"] = (
                    "1 edge isn't shared by two triangles, the first from (0, 0, 0) to (10, 0, 0)"
                )
            checks.append(check)
        output_value = {"kernel": KERNEL, "files": files, "checks": checks}
        if self.cracked:
            reason = "the stl of " + self.cracked[0][0] + " breaks closed"
            return self._reply("fail", output_value, tuple(artifacts), reason)
        return self._reply("pass", output_value, tuple(artifacts))


def copy_of(root: Path, destination: Path) -> Path:
    """A copy of the project at ``root``, for a test that compares what a call does to it."""
    return Path(shutil.copytree(root, destination))


__all__ = [
    "DENSITY",
    "PARTS",
    "RING",
    "VOLUMES",
    "FakeKernel",
    "copy_of",
    "lamp_arm",
    "mesh_bytes",
    "move_occurrence",
    "package_of",
    "publish",
    "record_snapshot",
    "set_colour",
    "set_density",
    "set_process",
    "stage",
    "step_bytes",
    "tree_digest",
]
