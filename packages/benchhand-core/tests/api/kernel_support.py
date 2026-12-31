# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the kernel tool tests share (spec 016): a lamp-arm project with a staged build whose STEP
files hold their own volume, and a fake kernel provider behind the link of ``benchhand_core.kernel.link``.

The fake answers as the real provider does for the request it is sent: the volume of a part is the number in its STEP
file, so a request that reaches the wrong file gives the wrong answer. It records each request it is sent, so a test
can see what the host put in it. A fake stands in for OCCT only; the host, the chain and the storage are the real
ones."""

from __future__ import annotations

import hashlib
import io
import itertools
import struct
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import ExportTree, ExportTreeLeaf, ExportTreeNode
from benchhand_core.kernel.link import KernelReply
from benchhand_core.kernel.versions import Declaration, PartFiles, Preflight, ResolvedVersion, SceneTree
from benchhand_core.middleware import CallState, Envelope
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome

PARTS = ("LMP-0001", "LMP-0002", "LMP-0003", "LMP-0004")
VOLUMES = {"LMP-0001": 1000.0, "LMP-0002": 2000.0, "LMP-0003": 3000.0, "LMP-0004": 4000.0}
DENSITY = 1.27
"""The density of the lamp-arm's one material profile in the test's record, in g/cm3."""
KERNEL = {"name": "build123d", "version": "0.13.0"}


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


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


SAVED = "0.1.0"
"""The saved version the built files stand for."""
JOB = "build-00FIXED"
"""The build job whose job directory holds the built files, as ``built_version`` names a ``{staged: job}``."""
OCCURRENCES = {
    "base": "LMP-0001",
    "link": "LMP-0002",
    "arm": "LMP-0003",
    "head": "LMP-0004",
    "ring": "LMP-0011",
}
"""The occurrences of the version's scene tree and their parts. ``ring``'s part, LMP-0011, has no built geometry."""
HEAD_PLACEMENT = [1.0, 0.0, 0.0, 160.0, 0.0, 1.0, 0.0, -11.005, 0.0, 0.0, 1.0, 40.0, 0.0, 0.0, 0.0, 1.0]
"""Where the scene tree places ``head``, a translation, row-major."""
_IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def declared(pn: str, process: str = "fdm") -> Declaration:
    """What the record says of ``pn``: a PETG part of the lamp's density, blue for LMP-0001 and no colour for the rest."""
    return Declaration("#336699" if pn == "LMP-0001" else None, "PETG", DENSITY, process)


def _scene() -> ExportTree:
    leaves: list[ExportTreeNode | ExportTreeLeaf] = [
        ExportTreeLeaf(
            occurrence=name, pn=pn, placement=HEAD_PLACEMENT if name == "head" else _IDENTITY, role=None
        )
        for name, pn in OCCURRENCES.items()
    ]
    node = ExportTreeNode(key="lamp", label="lamp", hidden=False, children=leaves)
    return ExportTree(model="lamp", product=node, scene=node)


def resolved_version(
    root: Path,
    key: str,
    job_id: str = JOB,
    volumes: Mapping[str, float] = VOLUMES,
    declarations: Mapping[str, Declaration] | None = None,
) -> ResolvedVersion:
    """A version as ``built_version`` resolves one: the files of the build job ``job_id``, written below ``root`` as
    the build leaves them (``step/<pn>.step`` and ``kernel/cadquery/parts/<pn>/part.glb``) with the sha256 of each,
    each STEP holding its volume; the export folder of ``key``; and the scene tree ``OCCURRENCES`` places."""
    folder = root / ".benchhand" / "tmp" / f"job-{job_id}"
    geometry: dict[str, PartFiles] = {}
    for pn, volume in volumes.items():
        step = folder / "step" / f"{pn}.step"
        glb = folder / "kernel" / "cadquery" / "parts" / pn / "part.glb"
        for path, data in ((step, step_bytes(volume)), (glb, b"glb")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        geometry[pn] = PartFiles(pn, step, sha256(step), glb, sha256(glb))
    held = declarations if declarations is not None else {pn: declared(pn) for pn in volumes}
    return ResolvedVersion(
        key,
        root / ".benchhand" / "exports" / key,
        geometry,
        held,
        SceneTree(_scene()),
        hashed_bytes=3 * len(geometry),
    )


@dataclass
class FixedReader:
    """A ``VersionReader`` over versions written from known files: ``{name: version}``, a saved name by itself and a
    build job as ``{staged: job}``. ``asked`` holds each ``(selector, parts)`` it was asked for."""

    versions: Mapping[str, ResolvedVersion]
    asked: list[tuple[str | Mapping[str, str], Sequence[str] | None]] = field(default_factory=list)

    def __call__(
        self,
        call: CallState,
        selector: str | Mapping[str, str],
        preflight: Preflight | None = None,
        parts: Sequence[str] | None = None,
    ) -> ResolvedVersion | Envelope:
        self.asked.append((selector, None if parts is None else list(parts)))
        return self.versions[selector if isinstance(selector, str) else selector["staged"]]


def fixed_reader(
    root: Path,
    declarations: Mapping[str, Declaration] | None = None,
    builds: Mapping[str, Mapping[str, float]] | None = None,
) -> FixedReader:
    """The reader of the project at ``root``: the saved version ``SAVED``, built by the job ``JOB`` from ``VOLUMES``,
    and the job itself; and each job of ``builds`` with its own volumes."""
    found = {JOB: resolved_version(root, JOB, JOB, VOLUMES, declarations)}
    found[SAVED] = resolved_version(root, SAVED, JOB, VOLUMES, declarations)
    for job_id, volumes in (builds or {}).items():
        found[job_id] = resolved_version(root, job_id, job_id, volumes)
    return FixedReader(found)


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


STEP_WITNESS = {"point_mm": [0.0, 4.0, 15.0], "normal": [0.0, 0.0, 1.0]}
"""The witness the fake kernel lists for a STEP face, the one its written table cites."""
STEP_TABLE = (
    '[features.top]\nkind = "plane_face"\n\n[[features.top.patches]]\nsupport_type = "plane"\n'
    "point_mm = [0.0, 4.0, 15.0]\nnormal = [0.0, 0.0, 1.0]\n"
)
"""The ``[features]`` table the fake kernel writes: one plane_face whose patch cites ``STEP_WITNESS``."""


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
        kind = request["select"]["kind"]
        if kind == "face_list":
            first = request["select"].get("first", 0)
            face = {"face": first, "type": "plane", "witness": STEP_WITNESS}
            return {"total_faces": 18, "first": first, "face_list": [face]}, ()
        if kind == "features":
            return {"toml": STEP_TABLE}, ()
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


__all__ = [
    "DENSITY",
    "HEAD_PLACEMENT",
    "JOB",
    "OCCURRENCES",
    "PARTS",
    "SAVED",
    "VOLUMES",
    "FakeKernel",
    "FixedReader",
    "declared",
    "fixed_reader",
    "mesh_bytes",
    "package_of",
    "resolved_version",
    "step_bytes",
    "tree_digest",
]
