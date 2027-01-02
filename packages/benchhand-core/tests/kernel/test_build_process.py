# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FDM plugin run inside a saved lamp-fdm build (design-v8.7 §6 Boundary, FDM; M3.7e, bead bhn-ni4ib.46).

The kernel is :class:`ProcessFake`, the in-process stand-in of ``kernel/test_build_reuse.py``, whose build records
the part cache stores, with the two hooks the plugins need: ``kernel/inspect`` measures each part at fixed bounds,
wall and volume, and ``kernel/export`` writes one mesh of one triangle per destination
(``api.kernel_support.mesh_bytes``). Each test reads back what the build wrote into the job directory:
``checks.json``, the print files, ``print/hints.json`` and ``receipt.json``.

The regressions of PR #1270's review: the machine and the materials are the version's, read before any part ran
and bound to its manifest; a part built in a distinct manufactured state is checked and printed from its verified
manufacturing STEP; a print file counts only as the bytes this build published; an export reply that contradicts
itself credits nothing; and a job directory swapped for a link is never written through."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from api.kernel_support import mesh_bytes
from benchhand_contracts import Finding
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildAssembleInput,
    KernelBuildPartsInput,
    KernelName,
    KernelPartRequest,
)
from benchhand_contracts.models.store.part_key_schema import PartKeyDocument
from benchhand_core.freecad.lock import PLACEHOLDER_VERSION
from benchhand_core.jobs.provisional import Provisional
from benchhand_core.kernel import build_job
from benchhand_core.kernel.assemble_stage import KernelAssembly
from benchhand_core.kernel.build_evidence import build_evidence
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.build_stage import KernelParts
from benchhand_core.kernel.part_key import part_key
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.kernel.stage_times import StageClock
from benchhand_core.machines.snapshot import SNAPSHOT_DIR, read_snapshot
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.faults import fault_hook
from benchhand_core.project.job import Job
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome, failed
from benchhand_core.providers.diagnostics import PROVIDER_EXITED, host_failure
from benchhand_core.providers.host import PinnedDistribution, Preflight
from project.save_support import H2D_TOML, World, saved, world

from kernel.test_build_job import MADE, unlink_after_checks
from kernel.test_build_reuse import BUILD123D, KEYS, MANUFACTURED, Accessor, Kernel, _resolved
from kernel.test_build_sweep import STALLED_NOTE, timed_out

PROVIDER = "kernel-cadquery"
"""The provider of the kernel the lamp's parts build on, which measures them."""
PRINTER = "kernel-build123d"
"""The provider that exports and reads back the print files, whatever kernel built the part: the only one with lib3mf
and trimesh."""
KERNEL = {"name": "cadquery", "version": "2.5.2"}
"""The kernel the measuring provider reports."""
PRINT_KERNEL = {"name": "build123d", "version": "0.9.1"}
"""The kernel the exporting provider reports."""
BOUNDS = {"min": [0.0, 0.0, 0.0], "max": [40.0, 30.0, 20.0]}
WALL_MM = 2.5
VOLUME_MM3 = 1500.0
FDM_CHECKS = (
    "fdm.enclosure",
    "fdm.fits_build_volume",
    "fdm.material_supported",
    "fdm.min_feature",
    "fdm.nozzle_layer",
    "fdm.print_readback",
    "fdm.protect_supports",
    "fdm.temperatures",
)
PRINTS = [f"print/{pn}.{fmt}" for pn in MADE for fmt in ("3mf", "stl")]
"""The FDM plugin's print files of the lamp's made parts, in the plan's order."""
WITHDRAWN = ("unknown", "build.output_changed")


def _inspected(
    asked: dict[str, Any], coverage: str, extents: Mapping[str, float], kernel: Mapping[str, str] = KERNEL
) -> HookOutcome:
    """A ``kernel/inspect`` reply of ``kernel`` measuring each part ``asked`` names, at :data:`BOUNDS`, its x extent
    the one ``extents`` gives the name of the STEP file its geometry names, when it gives one."""
    densities = {each["pn"]: each["gPerCm3"] for each in asked.get("densities") or ()}
    steps = {each["pn"]: Path(each["step"]["path"]).name for each in asked["geometry"]}
    rows = []
    for pn in asked["parts"]:
        if asked["operation"] == "inspect":
            asked_strict = asked.get("strict_boolean") is not False
            strict = {"status": "pass" if asked_strict else "not_run", "failures": []}
            x = extents.get(steps[pn], BOUNDS["max"][0])
            row = {
                "pn": pn,
                "valid": True,
                "solids": 1,
                "strict_boolean": strict,
                "faces": 6,
                "bounds_mm": {"min": BOUNDS["min"], "max": [x, *BOUNDS["max"][1:]]},
            }
        elif asked["operation"] == "support_map":
            clean = {"overhangs": [], "landings": [], "unclassified": [], "support_area_mm2": 0.0}
            maps = [{"orientation": each, **clean} for each in asked["orientations"]]
            features = [{"id": each, "faces": [7]} for each in asked["protect"]]
            row = {"pn": pn, "status": "mapped", "features": features, "maps": maps}
        elif asked["operation"] == "wall_thickness":
            row = {"pn": pn, "status": "sampled", "sampled_min_mm": WALL_MM, "at": [0.0, 0.0, 0.0]}
            row |= {"samples": 120, "coverage": 1.0}
        else:
            row = {"pn": pn, "volume_mm3": VOLUME_MM3, "centre_mm": [5.0, 5.0, 7.5]}
            if pn in densities:
                row["mass_g"] = VOLUME_MM3 * densities[pn] / 1000
        rows.append(row)
    output = {"operation": asked["operation"], "kernel": dict(kernel), "values": {"parts": rows}}
    return HookOutcome(
        coverage, "the sampling didn't finish" if coverage != "pass" else None, {"output": output}
    )


def _label(fmt: str, pn: str, rotation: Mapping[str, Any] | None) -> str:
    """The name an oriented :class:`ProcessFake` export writes into its mesh: the format, the part and the
    rotation it was asked in, so files of two orientations differ."""
    return f"{fmt} of {pn}, {'as modelled' if rotation is None else json.dumps(rotation, sort_keys=True)}"


@dataclass
class ProcessFake(Kernel):
    """:class:`Kernel` with ``kernel/inspect`` and ``kernel/export``, recording each request. ``unknown`` names
    the operations it answers with an ``unknown`` coverage, ``open`` the formats whose mesh check says open,
    ``inward`` each part and format whose mesh check says wound inward, and ``extents`` the x extent it measures of a
    STEP by its file name. An export reply fails, as the provider's does, when a mesh check is open or inward, else
    passes, unless ``coverage`` gives its coverage. ``at_parts`` runs on the job directory as a
    ``parts`` reply returns, ``at_assemble`` as an ``assemble`` stage is sent and ``at_export`` once, as the first
    export reply returns its verified artifact; ``contradict`` may change an export reply's output. A part exported
    in both formats is read back as ``readback`` gives its row by part number, else as a pass. With ``oriented``,
    each export's bytes name the rotation it was asked in (:func:`_label`). ``launch`` is the environment key the
    host reports it launched the print exporter in, :data:`BUILD123D`'s by default as the preflight gives it, or
    None for none; an export in another than that one names it in its bytes, so its files differ. An inspect reply
    names the kernel of the provider asked, or ``inspector`` when given."""

    unknown: frozenset[str] = frozenset()
    open: frozenset[str] = frozenset()
    inward: frozenset[tuple[str, str]] = frozenset()
    coverage: str | None = None
    extents: Mapping[str, float] = field(default_factory=dict)
    at_parts: Callable[[Path], None] | None = None
    at_assemble: Callable[[Path], None] | None = None
    at_export: Callable[[Path], None] | None = None
    contradict: Callable[[dict[str, Any]], None] | None = None
    readback: Mapping[str, dict[str, Any]] = field(default_factory=dict)
    requests: list[tuple[str, Path, dict[str, Any], str]] = field(default_factory=list)
    oriented: bool = False
    launch: str | None = BUILD123D
    inspector: Mapping[str, str] | None = None
    _once: threading.Lock = field(default_factory=threading.Lock)

    def launch_key(self, name: str) -> str | None:
        return self.launch if name == PRINTER else KEYS.get(name)

    def build_parts(self, kernel: KernelName, out_dir: Path, stage: KernelBuildPartsInput) -> KernelParts:
        reply = super().build_parts(kernel, out_dir, stage)
        if self.at_parts is not None:
            self.at_parts(out_dir.parents[1])
        return reply

    def build_assemble(
        self, kernel: KernelName, out_dir: Path, stage: KernelBuildAssembleInput
    ) -> KernelAssembly:
        if self.at_assemble is not None:
            self.at_assemble(out_dir.parent)
        return super().build_assemble(kernel, out_dir, stage)

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> HookOutcome:
        asked = json.loads(json.dumps(stage))
        self.requests.append((name, out_dir, asked, hook))
        if hook == "kernel/inspect":
            coverage = "unknown" if asked["operation"] in self.unknown else "pass"
            kernel = self.inspector or (PRINT_KERNEL if name == PRINTER else KERNEL)
            return _inspected(asked, coverage, self.extents, kernel)
        assert hook == "kernel/export"
        files, checks, artifacts = [], [], []
        rotations = {each["pn"]: each.get("rotation") for each in asked["parts"]}
        for each in asked["outputs"]:
            fmt, pn, path = each["format"], each["pn"], Path(each["path"])
            data = mesh_bytes(fmt, _label(fmt, pn, rotations[pn]) if self.oriented else f"{fmt} of {pn}")
            if self.launch != BUILD123D:
                data = mesh_bytes(fmt, f"{fmt} of {pn}, in {self.launch}")
            try:
                path.write_bytes(data)
            except OSError as refused:  # its folder was moved away, as a provider's reply says
                return failed(
                    host_failure(PROVIDER_EXITED, f"the export couldn't write {path.name}: {refused}")
                )
            sha256 = hashlib.sha256(data).hexdigest()
            name_in = path.relative_to(out_dir).as_posix()
            artifacts.append(
                VerifiedArtifact(name_in, f"model/{fmt}", f"export-{fmt}", len(data), sha256, data)
            )
            files.append({"pn": pn, "format": fmt, "path": str(path), "sha256": sha256, "bytes": len(data)})
            checks.append(
                {
                    "pn": pn,
                    "format": fmt,
                    "closed": fmt not in self.open,
                    "outward": (pn, fmt) not in self.inward,
                }
            )
        pairs = [pn for pn in {each["pn"] for each in files} if sorted(asked["formats"]) == ["3mf", "stl"]]
        rows = [self.readback.get(pn, {"pn": pn, "status": "pass", "failures": []}) for pn in sorted(pairs)]
        output = {"kernel": PRINT_KERNEL, "files": files, "checks": checks, "readback": rows}
        broken = [each for each in checks if not (each["closed"] and each["outward"])]
        coverage = self.coverage or ("fail" if broken else "pass")
        if self.contradict is not None:
            self.contradict(output)
        with self._once:  # the parts' exports run side by side (bead bhn-qtk93): one of them runs it
            at_export, self.at_export = self.at_export, None
        if at_export is not None:
            at_export(out_dir.parents[2])
        reason = "a mesh breaks closed or outward" if coverage != "pass" else None
        return HookOutcome(coverage, reason, {"output": output}, tuple(artifacts))


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    found = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


def _run(
    project: World,
    version: str,
    kernel: ProcessFake,
    parts: list[str] | None = None,
    keys: Accessor | None = None,
) -> BuildDone | Finding:
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    call = BuildCall(version, new_ulid(), parts, processes=processes)
    return build_version(project.open(), kernel, call, keys)


def _built(
    project: World,
    version: str,
    kernel: ProcessFake,
    parts: list[str] | None = None,
    keys: Accessor | None = None,
) -> BuildDone:
    done = _run(project, version, kernel, parts, keys)
    assert isinstance(done, BuildDone), done
    return done


def _json(path: Path) -> Any:
    return json.loads(path.read_bytes())


def _fdm(done: BuildDone) -> dict[tuple[str, str], tuple[str, str | None]]:
    """Each ``fdm.*`` result ``checks.json`` holds, by check and part: its status and reason."""
    checks = _json(done.job.folder / "checks.json")["checks"]
    return {
        (each["check"], each["subject"]): (each["status"], each.get("reason"))
        for each in checks
        if each["check"].startswith("fdm.")
    }


EDITS = (
    (
        "parts/LMP-0004/part.toml",
        'orientation = "as-modelled"',
        "orientation = { axis = [1, 0, 0], deg = 180 }",
    ),
    (
        "parts/LMP-0004/part.toml",
        "orientation = { axis = [1, 0, 0], deg = 180 }",
        'orientation = { axis = [1, 0, 0], deg = 180 }\nprotect = ["seat_bore"]',
    ),
    (
        "materials.toml",
        'nozzle_c = [230, 250]\nbed_c = [70, 90]\nenclosure = "none"',
        'nozzle_c = [360, 380]\nbed_c = [70, 90]\nenclosure = "required"',
    ),
)
"""The edited lamp's edits: LMP-0004 hinted turned 180° about x and protecting ``seat_bore``, and the project's petg needing an enclosure and
a nozzle of 360 to 380 °C, past h2d's 350 °C, where the built-in petg needs neither."""


@pytest.fixture(scope="module")
def edited(tmp_path_factory: pytest.TempPathFactory) -> tuple[BuildDone, ProcessFake]:
    """A build of every part of the lamp saved with :data:`EDITS`, and the kernel it ran on."""
    project = world(tmp_path_factory.mktemp("edited"), lamp=True)
    for path, old, new in EDITS:
        file = project.folder / path
        text = file.read_text()
        assert text.count(old) == 1
        file.write_text(text.replace(old, new))
    kernel = ProcessFake()
    return _built(project, saved(project.save("the lamp, edited")).version, kernel), kernel


def test_each_made_fdm_part_gets_the_plugin_s_checks_from_its_measured_geometry(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The plugin's six checks of each made FDM part read from the measurements the build ran on the part's own
    verified geometry, with the version's machine snapshot (h2d) and the part's resolved material (petg)."""
    project, version, _ = lamp
    kernel = ProcessFake()

    done = _built(project, version, kernel)

    assert done.failed is False
    expected = {
        "fdm.enclosure": ("not_applicable", "enclosure.not_required"),
        "fdm.fits_build_volume": ("pass", None),
        "fdm.material_supported": ("warn", None),
        # A sampled wall bounds nothing from below, so it never passes.
        "fdm.min_feature": ("unknown", "wall.sampled"),
        "fdm.nozzle_layer": ("unknown", "hint.missing"),
        "fdm.print_readback": ("pass", None),
        "fdm.protect_supports": ("not_applicable", "protect.none"),
        "fdm.temperatures": ("pass", None),
    }
    assert _fdm(done) == {(check, pn): found for pn in MADE for check, found in expected.items()}
    # the parts' requests go out side by side (bead bhn-qtk93), so only each part's own come in order
    first = [each for each in kernel.requests if each[2].get("parts") == [MADE[0]]]
    inspected = [(asked["operation"], asked["parts"], hook) for _, _, asked, hook in first[:3]]
    assert inspected == [
        (op, [MADE[0]], "kernel/inspect") for op in ("inspect", "wall_thickness", "mass_props")
    ]
    _, out_dir, mass, _ = first[2]
    assert out_dir == done.job.folder / "process" / MADE[0] / "3"
    assert mass["densities"] == [{"pn": MADE[0], "gPerCm3": 1.27}]
    step = done.job.folder / "kernel" / "cadquery" / "parts" / MADE[0] / "part.step"
    assert mass["geometry"][0]["step"] == {
        "path": str(step),
        "sha256": hashlib.sha256(step.read_bytes()).hexdigest(),
    }
    assert {name for name, _, _, hook in kernel.requests if hook == "kernel/inspect"} == {PROVIDER}


def test_the_process_stage_asks_the_kernel_for_bounds_with_no_strict_boolean_check(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """The FDM plugin reads only ``bounds_mm`` of ``inspect``, so its request skips the strict Boolean check, which
    takes many minutes on a modelled thread (bead bhn-zoiar), and the bounds still fit the part on the bed."""
    project, version, _ = lamp
    kernel = ProcessFake()

    done = _built(project, version, kernel)

    bounds = [asked for _, _, asked, _ in kernel.requests if asked.get("operation") == "inspect"]
    assert sorted(pn for asked in bounds for pn in asked["parts"]) == sorted(MADE)
    assert [asked["strict_boolean"] for asked in bounds] == [False] * len(MADE)
    fits = {pn: found for (check, pn), found in _fdm(done).items() if check == "fdm.fits_build_volume"}
    assert fits == dict.fromkeys(MADE, ("pass", None))


def test_a_part_that_protects_a_face_is_mapped_over_its_own_verified_features_document(
    edited: tuple[BuildDone, ProcessFake],
) -> None:
    """The plugin asks for LMP-0004's support map once the machine is resolved, in its hinted orientation first,
    past the generic 45 degrees, and the build sends it the features document its kernel wrote, with the sha256 it
    verified; LMP-0001, which protects nothing, is never mapped. The map goes to the print exporter, though the part
    builds on CadQuery, as it bounds the triangles of the print files' mesh, which another OCCT may cut otherwise."""
    done, kernel = edited
    mapped = [
        (name, asked) for name, _, asked, _ in kernel.requests if asked.get("operation") == "support_map"
    ]
    ((name, asked),) = mapped
    assert name == PRINTER
    assert asked["parts"] == ["LMP-0004"]
    assert (asked["protect"], asked["overhang_max_deg"]) == (["seat_bore"], 45.0)
    assert asked["orientations"][0] == {"axis": [1.0, 0.0, 0.0], "deg": 180.0}
    features = Path(asked["features"]["path"])
    assert features == done.job.folder / "kernel/cadquery/parts/LMP-0004/features.json"
    assert asked["features"]["sha256"] == hashlib.sha256(features.read_bytes()).hexdigest()
    found = _fdm(done)
    assert found[("fdm.protect_supports", "LMP-0004")] == ("pass", None)
    assert found[("fdm.protect_supports", "LMP-0001")] == ("not_applicable", "protect.none")


def test_a_support_map_from_another_kernel_than_the_print_exporter_s_credits_nothing(tmp_path: Path) -> None:
    """A clean map whose reply names CadQuery, whose OCCT may cut the print files' mesh otherwise than build123d's,
    which exports them, is the provider's contract broken: LMP-0004's check reads unknown, never a pass."""
    project = world(tmp_path, lamp=True)
    for path, old, new in EDITS:
        file = project.folder / path
        file.write_text(file.read_text().replace(old, new))
    kernel = ProcessFake(inspector=KERNEL)
    done = _built(project, saved(project.save("the lamp, edited")).version, kernel)
    status, reason = _fdm(done)[("fdm.protect_supports", "LMP-0004")]
    assert (status, reason) == ("unknown", "measurement.missing")


def test_each_made_fdm_part_s_print_readback_passes_from_one_export_of_both_files_with_its_evidence(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """M3.20: each made FDM part's print pair is one ``kernel/export`` of both formats on kernel-build123d, though
    the lamp builds on cadquery; its readback makes ``fdm.print_readback`` pass, and ``checks.json`` names the
    sha256 of the two files read back, the very bytes published at the part's print roles."""
    project, version, _ = lamp
    kernel = ProcessFake()

    done = _built(project, version, kernel)

    exports = [
        (name, asked["parts"], asked["formats"])
        for name, _, asked, hook in kernel.requests
        if hook == "kernel/export"
    ]
    assert sorted(exports, key=lambda each: each[1][0]["pn"]) == [  # side by side (bead bhn-qtk93)
        (PRINTER, [{"pn": pn}], ["3mf", "stl"]) for pn in MADE
    ]
    folder = done.job.folder
    checks = _json(folder / "checks.json")["checks"]
    readback = {each["subject"]: each for each in checks if each["check"] == "fdm.print_readback"}
    assert {pn: (each["status"], each["report"]) for pn, each in readback.items()} == {
        pn: (
            "pass",
            {
                "files": {
                    fmt: hashlib.sha256((folder / "print" / f"{pn}.{fmt}").read_bytes()).hexdigest()
                    for fmt in ("3mf", "stl")
                }
            },
        )
        for pn in MADE
    }


def _other_glb(pn: str, record: dict[str, Any]) -> None:
    if pn == MADE[1]:
        record["outputs"] = [
            {**each, "sha256": "f" * 64} if each["path"].endswith(".glb") else each
            for each in record["outputs"]
        ]


def test_a_record_whose_glb_isn_t_the_verified_one_credits_no_core_readback_and_leaves_the_print_readback(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """Review r1 of PR #1440: a fresh part's record names the verified STEP and says ``agreement=agree``, but of
    another GLB than the one the build verified, so core ``readback`` credits nothing. ``fdm.print_readback`` judges
    the 3MF/STL pair, so it reads as it does with the true record."""
    project, version, _ = lamp
    baseline = _built(project, version, ProcessFake())

    done = _built(project, version, ProcessFake(tamper=_other_glb))

    checks = _json(done.job.folder / "checks.json")["checks"]
    core = {each["subject"]: each for each in checks if each["check"] == "readback"}
    assert (core[MADE[1]]["status"], core[MADE[1]].get("reason")) == ("unknown", "readback.agreement_unknown")
    assert "GLB" in core[MADE[1]]["message"]
    assert (core[MADE[0]]["status"], core[MADE[0]].get("reason")) == ("pass", None)
    printed = {key: found for key, found in _fdm(done).items() if key[0] == "fdm.print_readback"}
    assert printed == {("fdm.print_readback", pn): ("pass", None) for pn in MADE}
    assert printed == {key: found for key, found in _fdm(baseline).items() if key[0] == "fdm.print_readback"}


@pytest.mark.parametrize(
    ("row", "inward", "found", "withheld"),
    [
        pytest.param(
            {"status": "fail", "failures": [{"field": "stl.winding", "message": "a face is flipped"}]},
            frozenset({("LMP-0004", "stl")}),
            ("fail", None, {"fields": ["stl.winding"]}),
            {"print/LMP-0004.stl"},
            id="a face flipped",
        ),
        pytest.param(
            {"status": "unknown", "failures": [], "reason": "readback.oracle_missing"},
            frozenset(),
            ("unknown", "readback.oracle_missing", {}),
            set(),
            id="no lib3mf",
        ),
    ],
)
def test_a_print_readback_the_kernel_found_wrong_or_couldn_t_read_is_never_a_pass(
    lamp: tuple[World, str, pygit2.Oid],
    row: dict[str, Any],
    inward: frozenset[tuple[str, str]],
    found: tuple[str, str | None, dict[str, Any]],
    withheld: set[str],
) -> None:
    """A face flipped in LMP-0004's STL is what the kernel reports it as: the STL's mesh check wound inward, a
    ``fail`` coverage naming it and a readback failing ``stl.winding``. The STL isn't kept, but the readback's
    failure is: the check fails naming the field, and the healthy 3MF is still published. A readback from a host
    without lib3mf, as Linux arm64 is, is unknown with ``readback.oracle_missing``, and both files are published."""
    project, version, _ = lamp
    kernel = ProcessFake(inward=inward, readback={"LMP-0004": {"pn": "LMP-0004", **row}})

    done = _built(project, version, kernel)

    checks = _json(done.job.folder / "checks.json")["checks"]
    (result,) = [
        each for each in checks if each["check"] == "fdm.print_readback" and each["subject"] == "LMP-0004"
    ]
    report = {key: value for key, value in result["report"].items() if key != "files"}
    assert (result["status"], result.get("reason"), report) == found
    assert _fdm(done)[("fdm.print_readback", "LMP-0001")] == ("pass", None)
    roles = {"print/LMP-0004.3mf", "print/LMP-0004.stl"}
    assert roles & set(_missing_roles(done)) == withheld
    listed = {row["role"] for row in _json(done.job.folder / "receipt.json")["outputs"]}
    assert roles & listed == roles - withheld
    codes = [each.code for each in done.findings if each.subject == "LMP-0004"]
    assert codes == (["kernel.export_mesh_failed"] if withheld else [])
    unread = [each for each in done.findings if each.code == "build.readback_unavailable"]  # bead bhn-pc07o
    assert [("LMP-0004" in each.message) for each in unread] == (
        [True] if found[1] == "readback.oracle_missing" else []
    )


def test_each_print_file_is_the_kernel_s_export_in_the_part_s_orientation_and_the_receipt_lists_it(
    edited: tuple[BuildDone, ProcessFake],
) -> None:
    """LMP-0004 is hinted turned 180° about x: its export carries that rotation, and LMP-0001, as modelled, none.
    Each print file holds the export's bytes; the receipt lists it with the kernel provider as its producer, and
    ``print/hints.json`` with a row for each FDM part. Only ``env/lock.txt`` is missing."""
    done, kernel = edited

    folder = done.job.folder
    exports = [
        (asked["parts"], asked["formats"]) for _, _, asked, hook in kernel.requests if hook == "kernel/export"
    ]
    assert sorted(exports, key=lambda each: each[0][0]["pn"]) == [  # side by side (bead bhn-qtk93)
        ([{"pn": "LMP-0001"}], ["3mf", "stl"]),
        ([{"pn": "LMP-0004", "rotation": {"axis": [1.0, 0.0, 0.0], "deg": 180.0}}], ["3mf", "stl"]),
    ]
    for role in PRINTS:
        fmt, pn = role.rsplit(".", 1)[1], role.split("/")[1].rsplit(".", 1)[0]
        assert (folder / role).read_bytes() == mesh_bytes(fmt, f"{fmt} of {pn}")
    receipt = _json(folder / "receipt.json")
    producers = {row["role"]: row["producer"] for row in receipt["outputs"]}
    assert {role: producers.get(role) for role in [*PRINTS, "print/hints.json"]} == {
        **dict.fromkeys(PRINTS, PRINTER),
        "print/hints.json": "benchhand",
    }
    hints = _json(folder / "print" / "hints.json")["parts"]
    assert sorted(hints) == MADE
    assert hints["LMP-0004"]["orientation"] == {"axis": [1.0, 0.0, 0.0], "deg": 180.0}
    checks = _json(folder / "checks.json")["checks"]
    present = next(each for each in checks if each["check"] == "outputs_present")
    assert present["report"]["missing"] == ["env/lock.txt"]


def test_the_expected_set_and_the_run_read_the_project_s_own_material_and_never_the_built_in_one(
    edited: tuple[BuildDone, ProcessFake],
) -> None:
    """The project's petg needs an enclosure and a nozzle past h2d's; the built-in petg needs neither. The expected
    set keeps ``fdm.enclosure`` (no exemption) and the run judges the project's temperatures, so both read from the
    one resolved material."""
    done, _ = edited

    found = _fdm(done)
    for pn in MADE:
        assert found[("fdm.temperatures", pn)][0] == "fail"
        # h2d's record omits whether it is enclosed, so the need the project's petg states can't be judged.
        assert found[("fdm.enclosure", pn)] == ("unknown", "limit.missing")
    expected = _json(done.job.folder / "receipt.json")["expected"]
    assert {("fdm.enclosure", pn) for pn in MADE} <= {(row["check"], row["subject"]) for row in expected}


def test_a_measurement_whose_reply_isn_t_a_pass_and_an_open_mesh_credit_nothing(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A ``wall_thickness`` reply of ``unknown`` coverage gives the plugin no wall: ``fdm.min_feature`` reads
    ``unknown`` with ``measurement.missing``, never a pass, and the coverage warning says why. An STL whose mesh
    check is open isn't written: its role is ``output.missing`` with ``kernel.export_mesh_failed``, and the pair's
    readback, of a file the build doesn't keep, gives ``fdm.print_readback`` nothing: ``readback.missing``."""
    project, version, _ = lamp

    done = _built(
        project, version, ProcessFake(unknown=frozenset({"wall_thickness"}), open=frozenset({"stl"}))
    )

    found = _fdm(done)
    assert {found[("fdm.min_feature", pn)] for pn in MADE} == {("unknown", "measurement.missing")}
    assert {found[("fdm.print_readback", pn)] for pn in MADE} == {("unknown", "readback.missing")}
    codes = [(each.code, each.subject) for each in done.findings if each.subject in MADE]
    assert codes == [
        ("kernel.coverage_unknown", "LMP-0001"),
        ("kernel.coverage_unknown", "LMP-0004"),
        ("kernel.export_mesh_failed", "LMP-0001"),
        ("kernel.export_mesh_failed", "LMP-0004"),
    ]
    folder = done.job.folder
    assert sorted(path.name for path in (folder / "print").iterdir()) == [
        "LMP-0001.3mf",
        "LMP-0004.3mf",
        "hints.json",
    ]
    present = next(
        each for each in _json(folder / "checks.json")["checks"] if each["check"] == "outputs_present"
    )
    assert present["report"]["missing"] == ["env/lock.txt", "print/LMP-0001.stl", "print/LMP-0004.stl"]


@dataclass
class _SlowWall(ProcessFake):
    """:class:`ProcessFake` whose ``wall_thickness`` the host stopped at its deadline of 300 s, as on a thread."""

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> HookOutcome:
        if hook == "kernel/inspect" and stage.get("operation") == "wall_thickness":
            self.requests.append((name, out_dir, json.loads(json.dumps(stage)), hook))
            return failed(timed_out(name))
        return super().request(name, out_dir, stage, hook)


def test_a_measurement_the_host_stopped_at_its_deadline_is_a_timeout_of_its_part_naming_the_operation(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """Bead bhn-kfh1w: each part's ``wall_thickness`` ran past its deadline and the host stopped it. Each part's
    finding is the timeout, about that part, naming the operation, the hook, the deadline and the setting that
    raises it, and its ``fdm.min_feature`` reads ``unknown``, never a pass."""
    project, version, _ = lamp

    kernel = _SlowWall()

    done = _built(project, version, kernel)

    found = _fdm(done)
    assert {found[("fdm.min_feature", pn)] for pn in MADE} == {("unknown", "measurement.missing")}
    timeouts = [each for each in done.findings if each.code == "infra.provider.timeout"]
    assert sorted(str(each.subject) for each in timeouts) == sorted(MADE), done.findings
    [name] = {name for name, _, asked, _ in kernel.requests if asked.get("operation") == "wall_thickness"}
    for each in timeouts:
        assert each.message.startswith(
            f"the wall_thickness request of {name}:kernel/inspect passed its deadline of 300 s; to allow longer, set "
            f'[providers.timeouts] "{name}:kernel/inspect" = <seconds> in benchhand.toml'
        ), each.message
        assert each.message.endswith(STALLED_NOTE), each.message  # the provider's last words are kept


def test_a_build_of_some_parts_runs_the_plugin_over_them_alone_and_publishes_no_hints(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A build of LMP-0004 measures and exports only it; LMP-0001's checks read ``check.not_run``, but for the
    enclosure its material is exempt from and for the supports it protects no face, both before dispatch, and the
    hints, which describe the whole version, aren't published."""
    project, version, _ = lamp
    kernel = ProcessFake()

    done = _built(project, version, kernel, parts=["LMP-0004"])

    named = [
        each if isinstance(each, str) else each["pn"]
        for *_, asked, _ in kernel.requests
        for each in asked["parts"]
    ]
    assert set(named) == {"LMP-0004"}
    found = _fdm(done)
    assert {check: found[(check, "LMP-0001")] for check in FDM_CHECKS} == {
        "fdm.enclosure": ("not_applicable", "enclosure.not_required"),
        "fdm.protect_supports": ("not_applicable", "protect.none"),
        **{
            check: ("unknown", "check.not_run")
            for check in FDM_CHECKS
            if check not in {"fdm.enclosure", "fdm.protect_supports"}
        },
    }
    assert sorted(path.name for path in (done.job.folder / "print").iterdir()) == [
        "LMP-0004.3mf",
        "LMP-0004.stl",
    ]


# --------------------------------------------------------------------------- the review's regressions (PR #1270)


SMALL_PRINTER = H2D_TOML.replace(b"build_volume_mm = [325, 320, 325]", b"build_volume_mm = [35, 320, 325]")
"""h2d with a 35 mm x axis, too small for the fake's 40 mm part."""
PERMISSIVE_PETG = 'nozzle_c = [230, 250]\nbed_c = [70, 90]\nenclosure = "none"'
STRICT_PETG = 'nozzle_c = [360, 380]\nbed_c = [70, 90]\nenclosure = "required"'
SNAPSHOT = f"{SNAPSHOT_DIR}/fdm.json"


def _project(tmp_path: Path, printer: bytes, edits: Mapping[str, tuple[str, str]] = {}) -> tuple[World, str]:
    """The lamp saved with ``printer`` as its library's machines and each of ``edits``, ``old`` to ``new`` by
    path."""
    project = world(tmp_path, lamp=True)
    (project.library / "machines.toml").write_bytes(printer)
    for path, (old, new) in edits.items():
        file = project.folder / path
        text = file.read_text()
        assert text.count(old) == 1
        file.write_text(text.replace(old, new))
    return project, saved(project.save("the lamp")).version


def _larger(job: Path) -> None:
    """Replace the staged fdm snapshot with a valid one of a printer large enough for every part."""
    staged = job / "source" / SNAPSHOT
    document = json.loads(staged.read_bytes())
    document["machine"]["build_volume_mm"] = [325, 320, 325]
    staged.write_bytes(canonical_json(document))


def _bool_axis(job: Path) -> None:
    staged = job / "source" / SNAPSHOT
    document = json.loads(staged.read_bytes())
    document["machine"]["build_volume_mm"] = [True, 320, 325]
    staged.write_bytes(canonical_json(document))


def _sheet_format(job: Path) -> None:
    staged = job / "source" / SNAPSHOT
    document = json.loads(staged.read_bytes())
    document["format"] = "benchhand.machine.sheet/1"
    document["machine"]["build_volume_mm"] = [325, 320, 325]
    staged.write_bytes(canonical_json(document))


def _before_record(monkeypatch: pytest.MonkeyPatch, edit: Callable[[Path], None]) -> None:
    """Run ``edit`` on the job directory just before the build reads its record, once the job staged it."""
    bound = build_job._bound_record

    def edited(job: Job) -> Any:
        edit(job.folder)
        return bound(job)

    monkeypatch.setattr(build_job, "_bound_record", edited)


def _fit(done: BuildDone) -> set[tuple[str, str | None]]:
    found = _fdm(done)
    return {found[("fdm.fits_build_volume", pn)] for pn in MADE}


def test_a_snapshot_replaced_as_the_parts_reply_returns_never_turns_the_saved_fit_into_a_pass(
    tmp_path: Path,
) -> None:
    """The version saved a printer too small for the parts. A larger one written over the staged snapshot once the
    parts were built and their staged source checked again, as the first print export is sent, is read by no
    plugin: the machine was read before any part ran, so the fit fails, as an unchanged build's does. One written
    as the parts reply returns fails each FDM part with ``build.source_changed``, keyed or not (PR #1358 review)."""
    project, version = _project(tmp_path, SMALL_PRINTER)

    control = _built(project, version, ProcessFake())
    replaced = _built(project, version, ProcessFake(at_export=_larger))
    racy = _built(project, version, ProcessFake(at_parts=_larger))

    assert _fit(control) == {("fail", None)}
    assert _fit(replaced) == {("fail", None)}
    rows = {row["pn"]: row for row in racy.rows}
    assert {pn: rows[pn].get("error", {}).get("code") for pn in MADE} == dict.fromkeys(
        MADE, "build.source_changed"
    )


@pytest.mark.parametrize(
    "edit",
    [
        pytest.param(_larger, id="a valid larger printer"),
        pytest.param(_bool_axis, id="a boolean axis"),
        pytest.param(_sheet_format, id="the sheet format over an fdm machine"),
    ],
)
def test_a_staged_snapshot_that_isn_t_the_manifest_s_bytes_gives_no_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edit: Callable[[Path], None]
) -> None:
    """A staged snapshot whose bytes aren't the ones the version's manifest lists, even a valid one, gives the
    plugin no machine: every check that needs one reads ``machine.missing``, never a pass, and a
    ``build.process_unrun`` warning names the snapshot."""
    project, version = _project(tmp_path, SMALL_PRINTER)
    _before_record(monkeypatch, edit)

    done = _built(project, version, ProcessFake())

    assert _fit(done) == {("unknown", "machine.missing")}
    assert [(each.code, each.path) for each in done.findings if each.code == "build.process_unrun"] == [
        ("build.process_unrun", SNAPSHOT)
    ]


CALIBRATED_30 = H2D_TOML.replace(
    b"min_feature_mm = 0.45\n", b"min_feature_mm = 0.45\noverhang_max_deg = 30\n"
)
"""h2d calibrated to 30 degrees of overhang, past which a face needs support."""
PROTECTED_SEAT = {
    "parts/LMP-0004/part.toml": (
        'orientation = "as-modelled"',
        'orientation = "as-modelled"\nprotect = ["seat_bore"]',
    )
}
"""LMP-0004 protecting ``seat_bore``."""


@dataclass
class _SteepSeat(ProcessFake):
    """:class:`ProcessFake` whose support map puts ``seat_bore``'s face, at 35 degrees, under support past any
    overhang limit below 35 degrees, and leaves it clean past the generic 45."""

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> HookOutcome:
        reply = super().request(name, out_dir, stage, hook)
        asked = json.loads(json.dumps(stage))  # its own request: the parts' go out side by side
        if asked.get("operation") == "support_map" and asked["overhang_max_deg"] < 35:  # noqa: PLR2004 - the face
            assert reply.result is not None
            for row in reply.result["output"]["values"]["parts"]:
                for each in row["maps"]:
                    each["overhangs"] = [{"face": 7, "area_mm2": 28.3}]
        return reply


def _no_snapshot(job: Path) -> None:
    (job / "source" / SNAPSHOT).unlink()


def test_a_snapshot_removed_after_staging_never_relaxes_the_saved_overhang_limit_to_the_generic_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-zr467 (PR #1384 review, P0): the version saved a printer calibrated to 30 degrees, and LMP-0004's
    protected seat, at 35 degrees, needs support past it, so ``fdm.protect_supports`` fails. With the staged
    snapshot removed after staging, the build has no machine: the check reads ``unknown`` with ``machine.missing``
    and the part is never mapped past the generic 45 degrees, where the seat would be clean and pass."""
    project, version = _project(tmp_path, CALIBRATED_30, PROTECTED_SEAT)
    control = _built(project, version, _SteepSeat())
    _before_record(monkeypatch, _no_snapshot)
    kernel = _SteepSeat()

    done = _built(project, version, kernel)

    assert _fdm(control)[("fdm.protect_supports", "LMP-0004")] == ("fail", None)
    assert _fdm(done)[("fdm.protect_supports", "LMP-0004")] == ("unknown", "machine.missing")
    assert [asked for _, _, asked, _ in kernel.requests if asked.get("operation") == "support_map"] == []
    assert [(each.code, each.path) for each in done.findings if each.code == "build.process_unrun"] == [
        ("build.process_unrun", SNAPSHOT)
    ]


@pytest.mark.parametrize(
    "edit", [pytest.param(_bool_axis, id="a boolean axis"), pytest.param(_sheet_format, id="a sheet format")]
)
def test_a_snapshot_that_breaks_the_published_schema_is_refused_not_coerced(
    tmp_path: Path, edit: Callable[[Path], None]
) -> None:
    """The generated model would read ``true`` as a 1 mm axis and keep an fdm machine under the sheet format; the
    published schema refuses both."""
    project, version = _project(tmp_path, H2D_TOML)
    done = _built(project, version, ProcessFake())
    edit(done.job.folder)

    with pytest.raises(ValueError, match="breaks its contract"):
        read_snapshot(done.job.source, "fdm")


@pytest.mark.parametrize("edited", [False, True], ids=["unchanged", "permissive petg staged"])
def test_a_materials_file_replaced_before_the_record_is_read_credits_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edited: bool
) -> None:
    """The version's petg needs 360 °C and an enclosure. A permissive petg written over the staged
    ``materials.toml`` just before the build reads its record isn't the version's: the build asks no part and
    publishes no checks, so its temperatures can't pass and its enclosure isn't exempted. Unchanged, the
    temperatures fail and the enclosure is kept."""
    project, version = _project(tmp_path, H2D_TOML, {"materials.toml": (PERMISSIVE_PETG, STRICT_PETG)})

    def permissive(job: Path) -> None:
        staged = job / "source" / "materials.toml"
        staged.write_text(staged.read_text().replace(STRICT_PETG, PERMISSIVE_PETG))

    if edited:
        _before_record(monkeypatch, permissive)
    kernel = ProcessFake()

    done = _run(project, version, kernel)

    if not edited:
        assert isinstance(done, BuildDone)
        found = _fdm(done)
        assert {found[("fdm.temperatures", pn)][0] for pn in MADE} == {"fail"}
        assert {found[("fdm.enclosure", pn)] for pn in MADE} == {("unknown", "limit.missing")}
        return
    assert isinstance(done, Finding)
    assert (done.code, done.path) == ("build.source_changed", "source/materials.toml")
    assert kernel.asked == [] and kernel.requests == []
    jobs = project.folder / ".benchhand" / "tmp"
    assert not list(jobs.glob("job-*/checks.json")) and not list(jobs.glob("job-*/receipt.json"))


def test_a_part_with_a_distinct_manufactured_state_is_checked_and_printed_from_its_manufacturing_step(
    tmp_path: Path,
) -> None:
    """LMP-0001 is 30 mm installed and 60 mm flat, as it is printed, against a 40 mm bed axis: its fit is judged
    from the verified manufacturing STEP and fails, and its print files are exported from that STEP, by its digest.
    The assembly still gets the installed STEP; LMP-0004, with one state, fits."""
    printer = H2D_TOML.replace(b"build_volume_mm = [325, 320, 325]", b"build_volume_mm = [40, 320, 325]")
    project, version = _project(
        tmp_path, printer, {"parts/LMP-0001/part.toml": ('model = "model.py"\n', MANUFACTURED)}
    )
    kernel = ProcessFake(extents={"part.step": 30.0, "manufacture.step": 60.0})

    done = _built(project, version, kernel)

    found = _fdm(done)
    assert found[("fdm.fits_build_volume", "LMP-0001")] == ("fail", None)
    assert found[("fdm.fits_build_volume", "LMP-0004")] == ("pass", None)
    parts = done.job.folder / "kernel" / "cadquery" / "parts"
    flat = parts / "LMP-0001" / "manufacture.step"
    wanted = {"path": str(flat), "sha256": hashlib.sha256(flat.read_bytes()).hexdigest()}
    asked = [
        (asked, hook) for _, _, asked, hook in kernel.requests if asked["geometry"][0]["pn"] == "LMP-0001"
    ]
    assert [hook for _, hook in asked] == [*["kernel/inspect"] * 3, "kernel/export"]
    assert all(each["geometry"][0]["step"] == wanted for each, _ in asked)
    assert found[("fdm.print_readback", "LMP-0001")] == ("pass", None)
    credited = {row["role"] for row in _json(done.job.folder / "receipt.json")["outputs"]}
    assert {"print/LMP-0001.3mf", "print/LMP-0001.stl"} <= credited
    assert "kernel/cadquery/parts/LMP-0001/manufacture.step" in credited  # what its checks were judged from
    ((_, _, stage),) = kernel.assembles
    (installed,) = [each for each in stage.geometry if each.pn == "LMP-0001"]
    assert Path(installed.step.path) == parts / "LMP-0001" / "part.step"


def test_a_manufacturing_step_replaced_before_the_measurement_fails_its_part(tmp_path: Path) -> None:
    """LMP-0001's process checks are judged from its manufacturing STEP, which is replaced as the assembly is sent,
    before the outputs are measured: the part fails with ``build.output_changed``, so none of its checks passes."""
    project, version = _project(
        tmp_path, H2D_TOML, {"parts/LMP-0001/part.toml": ('model = "model.py"\n', MANUFACTURED)}
    )

    def replace(job: Path) -> None:
        (job / "kernel" / "cadquery" / "parts" / "LMP-0001" / "manufacture.step").write_bytes(
            b"not the kernel's\n"
        )

    done = _run(project, version, ProcessFake(at_assemble=replace))

    assert isinstance(done, BuildDone)
    (row,) = [each for each in done.rows if each["pn"] == "LMP-0001"]
    assert (row["state"], row["error"]["code"]) == ("failed", "build.output_changed")
    assert "manufacturing STEP" in row["error"]["message"]
    assert "pass" not in {status for (_, pn), (status, _) in _fdm(done).items() if pn == "LMP-0001"}


def test_a_part_printed_in_a_distinct_manufactured_state_is_never_credited_by_its_installed_state_s_witnesses(
    tmp_path: Path,
) -> None:
    """LMP-0001 is printed flat and protects ``seat_bore``, whose witnesses features.json gives on the installed
    STEP. A face of the manufacturing STEP can hold such a witness by chance, as an upward bore of a block turned
    over can sit where the protected bore was, so the build never maps the part over that document: the check reads
    unknown and offers no orientation, though the fake kernel would map any face clean."""
    project = world(tmp_path, lamp=True)
    part = project.folder / "parts" / "LMP-0001" / "part.toml"
    text = part.read_text()
    text = text.replace('model = "model.py"\n', MANUFACTURED, 1)
    text = text.replace(
        'orientation = "as-modelled"', 'orientation = "as-modelled"\nprotect = ["seat_bore"]', 1
    )
    part.write_text(text)
    version = saved(project.save("the lamp")).version
    kernel = ProcessFake()

    done = _built(project, version, kernel)

    assert [asked for _, _, asked, _ in kernel.requests if asked.get("operation") == "support_map"] == []
    assert _fdm(done)[("fdm.protect_supports", "LMP-0001")] == ("unknown", "measurement.missing")
    unrun = [
        each for each in done.findings if each.code == "build.process_unrun" and each.subject == "LMP-0001"
    ]
    assert len(unrun) == 1
    checks = _json(done.job.folder / "checks.json")["checks"]
    (found,) = [
        each for each in checks if (each["check"], each["subject"]) == ("fdm.protect_supports", "LMP-0001")
    ]
    assert "next_action" not in (found.get("report") or {})


FOREIGN = b"bytes no build of this job published\n"


def _plant(role: str) -> Callable[[Path], None]:
    def plant(job: Path) -> None:
        (job / role).parent.mkdir(parents=True, exist_ok=True)
        (job / role).write_bytes(FOREIGN)

    return plant


def _replace(role: str) -> Callable[[Path], None]:
    def replace(job: Path) -> None:
        assert (job / role).exists()
        os.unlink(job / role)
        (job / role).write_bytes(FOREIGN)

    return replace


def _missing_roles(done: BuildDone) -> list[str]:
    checks = _json(done.job.folder / "checks.json")["checks"]
    return next(each for each in checks if each["check"] == "outputs_present")["report"].get("missing", [])


@pytest.mark.parametrize(
    ("role", "kernel"),
    [
        pytest.param(
            "print/LMP-0001.stl", lambda: ProcessFake(at_parts=_plant("print/LMP-0001.stl")), id="there first"
        ),
        pytest.param(
            "print/LMP-0001.stl",
            lambda: ProcessFake(at_assemble=_replace("print/LMP-0001.stl")),
            id="replaced once published",
        ),
        pytest.param(
            "print/hints.json",
            lambda: ProcessFake(at_parts=_plant("print/hints.json")),
            id="hints there first",
        ),
    ],
)
def test_a_print_file_counts_only_as_the_bytes_this_build_published(
    lamp: tuple[World, str, pygit2.Oid], role: str, kernel: Callable[[], ProcessFake]
) -> None:
    """A file at a print role that this build didn't publish, there first or replaced since, is kept as it is, but
    the role is missing and the receipt doesn't list it. A print file's part then has no ``fdm.print_readback`` pass:
    the files read back aren't both the bytes at its roles."""
    project, version, _ = lamp

    done = _built(project, version, kernel())

    assert (done.job.folder / role).read_bytes() == FOREIGN
    assert role in _missing_roles(done)
    receipt = _json(done.job.folder / "receipt.json")
    assert role not in {row["role"] for row in receipt["outputs"]}
    readback = _fdm(done)
    assert (readback[("fdm.print_readback", "LMP-0001")], readback[("fdm.print_readback", "LMP-0004")]) == (
        ("unknown", "readback.missing") if role.endswith(".stl") else ("pass", None),
        ("pass", None),
    )


def test_a_print_file_replaced_after_a_reused_part_s_entry_published_it_counts_for_nothing(
    tmp_path: Path,
) -> None:
    """A reused part's print file is published from its entry; one replaced after that is no output of this build:
    it is kept, its role is missing and the receipt doesn't list it."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    first = _built(project, version, ProcessFake(), keys=Accessor())
    assert "print/LMP-0001.stl" not in _missing_roles(first)
    role = "print/LMP-0001.stl"
    replaced: list[bytes] = []

    def replace(job: Path) -> None:
        replaced.append((job / role).read_bytes())  # raises unless the entry published a file there
        _replace(role)(job)

    done = _built(project, version, ProcessFake(at_assemble=replace), keys=Accessor())

    assert {row["pn"]: row["source"] for row in _json(done.job.folder / "receipt.json")["parts"]}[
        "LMP-0001"
    ] == ("reused")
    assert replaced == [(first.job.folder / role).read_bytes()]
    assert (done.job.folder / role).read_bytes() == FOREIGN
    assert role in _missing_roles(done)
    assert role not in {row["role"] for row in _json(done.job.folder / "receipt.json")["outputs"]}


def _cache(project: World) -> Path:
    store = find_store(project.folder)
    assert isinstance(store, Store)
    return project_store_dir(store, project.open().project_id) / "part-cache"


def _credit(project: World, done: BuildDone) -> Finding | None:
    return build_evidence(project.folder, done.job_id, {"payload": done.payload()})


def test_a_second_build_with_every_part_reused_publishes_each_print_file_from_its_entry(
    tmp_path: Path,
) -> None:
    """Once a build stored lamp-fdm's parts with their print files, a second build reuses every part and sends no
    export and no inspect: each 3MF and STL is the first build's, listed with its part's entry as its producer,
    outputs_present misses no print role, only ``env/lock.txt``, which no build writes yet, as the first build's does,
    and the receipt credits. The plugin runs again over each reused part, from its entry's measurements and print
    files, so each of its checks gives the result the first build gave, ``fdm.print_readback`` among them."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    first = _built(project, version, ProcessFake(), keys=Accessor())
    kernel = ProcessFake()

    done = _built(project, version, kernel, keys=Accessor())

    receipt = _json(done.job.folder / "receipt.json")
    entries = {row["pn"]: row.get("entry") for row in receipt["parts"]}
    assert {row["source"] for row in receipt["parts"]} == {"reused"}
    processed = {  # the process bytes each reused part's checks ran again over, of a part a plugin serves
        row["pn"]: row.get("process_sha256")
        == _json(_cache(project) / row["key"] / "entry.json").get("process_sha256")
        for row in receipt["parts"]
        if "process_sha256" in row
    }
    assert processed == dict.fromkeys(MADE, True)
    assert [hook for *_, hook in kernel.requests if hook in {"kernel/export", "kernel/inspect"}] == []
    listed = {row["role"]: row for row in receipt["outputs"]}
    for role in PRINTS:
        pn = role.removeprefix("print/").rsplit(".", 1)[0]
        stored = hashlib.sha256((first.job.folder / role).read_bytes()).hexdigest()
        assert (listed[role]["producer"], listed[role]["sha256"]) == (entries[pn], stored)
    assert _missing_roles(done) == _missing_roles(first) == ["env/lock.txt"]  # no build writes the lock yet
    assert _fdm(done) == _fdm(first)
    assert {_fdm(done)[("fdm.print_readback", pn)] for pn in MADE} == {("pass", None)}
    assert not [each for each in done.findings if each.code == "build.process_unrun"]
    assert _credit(project, done) is None


def test_a_print_file_of_a_reused_part_removed_before_the_receipt_withdraws_its_readback_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second build reuses every part; just after it writes ``checks.json``, LMP-0004's STL is removed. The build
    publishes no receipt, and LMP-0004's ``fdm.print_readback`` reads ``unknown`` with ``build.output_changed`` in
    both ``checks.json`` and the build's own checks, never the pass it read over the first bytes; LMP-0001's stays a
    pass (PR #1429 review r1, P0)."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    _built(project, version, ProcessFake(), keys=Accessor())
    publish = build_job.publish_in_job

    def then_remove(job: Any, relative: str, data: bytes) -> Any:
        published = publish(job, relative, data)
        if relative == build_job.CHECKS_FILE:
            (job.folder / "print" / "LMP-0004.stl").unlink()
        return published

    monkeypatch.setattr(build_job, "publish_in_job", then_remove)

    done = _built(project, version, ProcessFake(), keys=Accessor())

    assert done.failed
    assert [each.code for each in done.errors] == ["build.output_changed"]
    assert not (done.job.folder / "receipt.json").exists()
    checks = {(each.check, each.subject): (each.status.value, each.reason) for each in done.checks}
    for found in (_fdm(done), checks):
        assert found[("fdm.print_readback", "LMP-0004")] == ("unknown", "build.output_changed")
        assert found[("fdm.print_readback", "LMP-0001")] == ("pass", None)


def test_a_step_removed_before_the_receipt_withdraws_every_fdm_result_of_its_part(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-802iz: just after the build writes ``checks.json``, LMP-0004's STEP is removed. The build publishes
    no receipt, and every ``fdm.*`` pass of LMP-0004, each judged from that STEP, reads ``unknown`` with
    ``build.output_changed`` in both ``checks.json`` and the build's own checks, its declared exemptions staying;
    LMP-0001's keep theirs. Over 1 s: a
    lamp build through the FDM plugin. PR-justified: it is the bead's regression of a false pass, which a nightly run
    would catch only after it merged."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    unlink_after_checks(monkeypatch, "step/LMP-0004.step")

    done = _built(project, version, ProcessFake(), keys=Accessor())

    assert [each.code for each in done.errors] == ["build.output_changed"]
    assert not (done.job.folder / "receipt.json").exists()
    checks = {
        (each.check, each.subject): (each.status.value, each.reason)
        for each in done.checks
        if each.check.startswith("fdm.")
    }
    for found in (_fdm(done), checks):
        lost = {check: outcome for (check, pn), outcome in found.items() if pn == "LMP-0004"}
        assert lost == {
            **dict.fromkeys(FDM_CHECKS, WITHDRAWN),
            "fdm.enclosure": ("not_applicable", "enclosure.not_required"),
            "fdm.protect_supports": ("not_applicable", "protect.none"),
        }
        assert found[("fdm.print_readback", "LMP-0001")] == ("pass", None)
        assert [key for key, outcome in found.items() if key[1] == "LMP-0001" and outcome == WITHDRAWN] == []


def test_a_step_removed_before_the_receipt_keeps_a_known_fdm_failure_of_its_part_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1489 review r1 (P0): LMP-0004's protected seat fails ``fdm.protect_supports`` on a printer calibrated to
    30 degrees. With its STEP removed just after ``checks.json``, the late recheck withdraws the part's passes, its
    ``fdm.print_readback`` among them, but the failure stays the one the build judged, its reason, message and
    evidence too, in both ``checks.json`` and the build's own checks: a known failure never becomes a waivable
    unknown (C-09). The receipt's refusal names the file lost. Over 1 s: two lamp builds through the FDM plugin.
    PR-justified: it is the review's regression of an erased failure."""
    project, version = _project(tmp_path, CALIBRATED_30, PROTECTED_SEAT)
    control = _built(project, version, _SteepSeat())
    unlink_after_checks(monkeypatch, "step/LMP-0004.step")

    done = _built(project, version, _SteepSeat())

    seat, readback = ("fdm.protect_supports", "LMP-0004"), ("fdm.print_readback", "LMP-0004")
    written = {
        (each["check"], each["subject"]): each for each in _json(done.job.folder / "checks.json")["checks"]
    }
    before = {
        (each["check"], each["subject"]): each for each in _json(control.job.folder / "checks.json")["checks"]
    }
    returned = {(each.check, each.subject): each for each in done.checks}
    assert before[seat]["status"] == "fail"
    assert before[readback]["status"] == "pass"
    assert written[seat] == before[seat]
    assert returned[seat].model_dump(mode="json", by_alias=True, exclude_none=True) == before[seat]
    assert (written[readback]["status"], written[readback]["reason"]) == WITHDRAWN
    assert (returned[readback].status.value, returned[readback].reason) == WITHDRAWN
    assert [(each.code, each.path) for each in done.errors] == [
        ("build.output_changed", "step/LMP-0004.step")
    ]
    assert not (done.job.folder / "receipt.json").exists()


def test_two_jobs_that_miss_one_key_with_other_process_results_mark_the_entry_not_reusable(
    tmp_path: Path,
) -> None:
    """Job B misses LMP-0004's key, and job A misses it too and stores its entry first. Both export the same print
    files and measure the same, but A's readback passes where B's fails ``3mf.unit``, so only ``process.json``
    differs: B's store marks A's entry not reusable (``cache.store_conflict``), and a third build builds the part
    again rather than credit A's disputed pass (PR #1429 review r1, P0)."""
    project = world(tmp_path, lamp=True)
    first = saved(project.save("version 0.1.0", version="0.1.0")).version
    flow = project.folder / "flow.toml"
    text = flow.read_text()
    assert text.count("tolerance_pct = 10") == 1
    flow.write_text(text.replace("tolerance_pct = 10", "tolerance_pct = 15"))  # outside LMP-0004's key
    second = saved(project.save("version 0.2.0", version="0.2.0")).version
    failing = {"pn": "LMP-0004", "status": "fail", "failures": [{"field": "3mf.unit", "message": "inches"}]}
    jobs: list[BuildDone] = []
    started: list[str] = []

    def during(point: str) -> None:
        if point == "dispatched(LMP-0004)" and not started:
            started.append(point)
            jobs.append(_built(project, first, ProcessFake(), ["LMP-0004"], Accessor()))  # A runs to its end

    with fault_hook(during):
        b = _built(project, second, ProcessFake(readback={"LMP-0004": failing}), ["LMP-0004"], Accessor())

    (a,) = jobs
    assert _fdm(a)[("fdm.print_readback", "LMP-0004")] == ("pass", None)
    assert _fdm(b)[("fdm.print_readback", "LMP-0004")][0] == "fail"
    (key,) = {row["key"] for done in (a, b) for row in _json(done.job.folder / "receipt.json")["parts"]}
    entry = _json(_cache(project) / key / "entry.json")
    assert entry["made_by"]["job"] == a.job_id
    assert entry["reusable"] is False
    assert [each.subject for each in b.findings if each.code == "cache.store_conflict"] == ["LMP-0004"]
    kernel = ProcessFake()
    third = _built(project, second, kernel, ["LMP-0004"], Accessor())
    assert [row["source"] for row in _json(third.job.folder / "receipt.json")["parts"]] == ["built"]
    assert "kernel/export" in {hook for *_, hook in kernel.requests}


PASSING = {
    "fdm.enclosure": ("not_applicable", "enclosure.not_required"),
    "fdm.fits_build_volume": ("pass", None),
    "fdm.material_supported": ("pass", None),
    # A sampled wall bounds nothing from below, so it never passes: it reads the wall the kernel measured.
    "fdm.min_feature": ("unknown", "wall.sampled"),
    "fdm.nozzle_layer": ("pass", None),
    "fdm.print_readback": ("pass", None),
    "fdm.protect_supports": ("not_applicable", "protect.none"),
    "fdm.temperatures": ("pass", None),
}
"""Each ``fdm.*`` result of a made part of :func:`_passing`'s lamp, by check: its status and reason."""


def _passing(tmp_path: Path) -> tuple[World, str]:
    """The lamp saved with h2d listing petg and each made part hinting a 0.4 mm nozzle and 0.2 mm layers, so every
    ``fdm.*`` check that can pass on a sampled wall passes."""
    project = world(tmp_path, lamp=True)
    machines = project.library / "machines.toml"
    machines.write_bytes(
        machines.read_bytes().replace(b"bed_max_c = 120\n", b'bed_max_c = 120\nmaterials = ["petg"]\n')
    )
    for pn in MADE:
        file = project.folder / "parts" / pn / "part.toml"
        text = file.read_text()
        assert text.count('orientation = "as-modelled"') == 1
        file.write_text(text + "nozzle_mm = 0.4\nlayer_height_mm = 0.2\n")
    return project, saved(project.save("the lamp, hinted")).version


def test_a_reused_part_s_process_checks_give_the_results_the_build_that_stored_it_gave(
    tmp_path: Path,
) -> None:
    """A part built, then reused in a second build, gets the same ``fdm.*`` results in both: the checks that need a
    measurement read it from the entry, which the lookup verified by its sha256, and no kernel measures the part
    again. Before bead bhn-lykus, each read ``unknown`` with ``check.not_run`` once the part was reused."""
    project, version = _passing(tmp_path)
    first = _built(project, version, ProcessFake(), keys=Accessor())
    kernel = ProcessFake()

    done = _built(project, version, kernel, keys=Accessor())

    expected = {(check, pn): found for pn in MADE for check, found in PASSING.items()}
    assert _fdm(first) == expected
    assert {row["source"] for row in _json(done.job.folder / "receipt.json")["parts"]} == {"reused"}
    assert _fdm(done) == expected
    assert kernel.requests == []  # no kernel measures or exports a reused part
    assert _credit(project, done) is None


def _entry_files(project: World, done: BuildDone, pn: str) -> tuple[str, Path]:
    key = {row["pn"]: row["key"] for row in _json(done.job.folder / "receipt.json")["parts"]}[pn]
    return key, _cache(project) / key


def _unrun(done: BuildDone, pn: str) -> list[str]:
    return [
        each.message for each in done.findings if each.code == "build.process_unrun" and each.subject == pn
    ]


def test_a_reused_part_whose_entry_lacks_a_measurement_reads_unknown_naming_why(tmp_path: Path) -> None:
    """A wall the kernel didn't measure when the part was stored isn't in its entry: once the part is reused,
    ``fdm.min_feature`` reads ``unknown`` with ``measurement.missing``, never a pass, and the build says the entry
    holds no wall measurement. An entry stored before entries held their plugin's measurements gives none of them:
    each check that needs one reads unknown, and the build says so."""
    project, version = _passing(tmp_path)
    first = _built(project, version, ProcessFake(unknown=frozenset({"wall_thickness"})), keys=Accessor())
    key, _ = _entry_files(project, first, "LMP-0001")

    done = _built(project, version, ProcessFake(), keys=Accessor())

    assert {row["source"] for row in _json(done.job.folder / "receipt.json")["parts"]} == {"reused"}
    assert _fdm(done)[("fdm.min_feature", "LMP-0001")] == ("unknown", "measurement.missing")
    assert _fdm(done) == _fdm(first)
    assert _unrun(done, "LMP-0001") == [
        f"LMP-0001 was reused from part-cache/{key}, whose entry holds no wall measurement (wall_thickness), so "
        "the checks that need it are unknown"
    ]


def test_a_reused_part_whose_entry_holds_no_process_measurements_credits_none_of_them(tmp_path: Path) -> None:
    """An entry with no ``process.json``, as one stored before bead bhn-lykus: the part is reused, and each check
    that needs a measurement reads unknown, naming why; the ones that need none, of the machine and the material,
    still give their result."""
    project, version = _passing(tmp_path)
    first = _built(project, version, ProcessFake(), keys=Accessor())
    key, folder = _entry_files(project, first, "LMP-0001")
    entry = _json(folder / "entry.json")
    del entry["process_sha256"]
    (folder / "entry.json").write_text(json.dumps(entry))
    (folder / "process.json").unlink()

    done = _built(project, version, ProcessFake(), keys=Accessor())

    fdm = {check: found for (check, pn), found in _fdm(done).items() if pn == "LMP-0001"}
    assert fdm == PASSING | {
        "fdm.fits_build_volume": ("unknown", "measurement.missing"),
        "fdm.min_feature": ("unknown", "measurement.missing"),
        "fdm.print_readback": ("unknown", "readback.missing"),
    }
    why = (
        f"LMP-0001 was reused from part-cache/{key}, whose entry holds no measurements of its process plugin"
    )
    assert set(_unrun(done, "LMP-0001")) == {f"{why}, so the checks that need it are unknown"}


def test_an_entry_whose_process_measurements_were_altered_is_never_reused(tmp_path: Path) -> None:
    """A ``process.json`` that isn't the bytes its entry records damages the entry: the part is built and measured
    again, so an altered measurement credits nothing."""
    project, version = _passing(tmp_path)
    first = _built(project, version, ProcessFake(), keys=Accessor())
    key, folder = _entry_files(project, first, "LMP-0001")
    process = folder / "process.json"
    process.write_bytes(process.read_bytes().replace(b'"sampled"', b'"measured"'))

    done = _built(project, version, ProcessFake(), keys=Accessor())

    rows = {row["pn"]: row["source"] for row in _json(done.job.folder / "receipt.json")["parts"]}
    assert rows.pop("LMP-0001") == "built"
    assert set(rows.values()) == {"reused"}
    damaged = [each.path for each in done.findings if each.code == "cache.entry_damaged"]
    assert damaged == [f"part-cache/{key}"]
    assert _fdm(done) == _fdm(first)


def _resealed(folder: Path, edit: Callable[[dict[str, Any]], None]) -> None:
    """Rewrite the entry's ``process.json`` with ``edit`` and record the new bytes' sha256 in its ``entry.json``,
    so the lookup's digest check passes and only the record's own rules judge it."""
    process = folder / "process.json"
    document = _json(process)
    edit(document)
    process.write_text(json.dumps(document, sort_keys=True, separators=(",", ":")))
    entry = _json(folder / "entry.json")
    entry["process_sha256"] = hashlib.sha256(process.read_bytes()).hexdigest()
    (folder / "entry.json").write_text(json.dumps(entry))


def _measurement(document: dict[str, Any], key: str) -> dict[str, Any]:
    return next(each for each in document["measurements"] if each["key"] == key)


def test_an_entry_whose_process_record_measures_one_key_twice_is_never_reused(tmp_path: Path) -> None:
    """A ``process.json`` that its entry's digest vouches for but that holds a second ``wall`` measurement, of
    another value, damages the entry: the part is built and measured again, never credited from whichever comes
    first (PR #1429 review r1, P2)."""
    project, version = _passing(tmp_path)
    first = _built(project, version, ProcessFake(), keys=Accessor())
    key, folder = _entry_files(project, first, "LMP-0001")

    def twice(document: dict[str, Any]) -> None:
        wall = _measurement(document, "wall")
        document["measurements"].insert(0, wall | {"value": wall["value"] | {"sampled_min_mm": 0.1}})

    _resealed(folder, twice)

    done = _built(project, version, ProcessFake(), keys=Accessor())

    rows = {row["pn"]: row["source"] for row in _json(done.job.folder / "receipt.json")["parts"]}
    assert rows["LMP-0001"] == "built"
    damaged = [each.path for each in done.findings if each.code == "cache.entry_damaged"]
    assert damaged == [f"part-cache/{key}"]
    assert _fdm(done) == _fdm(first)


def test_a_reused_measurement_counts_only_for_a_request_of_the_same_json_types(tmp_path: Path) -> None:
    """An entry's ``mass`` measurement asked with the density ``true`` doesn't answer a request with the density
    ``1.0``, though Python's ``==`` calls them equal: the reused part says its entry measured another request, and
    nothing is credited from it (PR #1429 review r1, P2)."""
    project = world(tmp_path, lamp=True)
    materials = project.folder / "materials.toml"
    text = materials.read_text()
    assert text.count("density_g_cm3 = 1.27") == 1
    materials.write_text(text.replace("density_g_cm3 = 1.27", "density_g_cm3 = 1.0"))
    version = saved(project.save("the lamp, of density 1")).version
    first = _built(project, version, ProcessFake(), keys=Accessor())
    key, folder = _entry_files(project, first, "LMP-0001")
    assert _measurement(_json(folder / "process.json"), "mass")["request"]["density_g_cm3"] == 1.0
    _resealed(folder, lambda document: _measurement(document, "mass")["request"].update(density_g_cm3=True))

    done = _built(project, version, ProcessFake(), keys=Accessor())

    assert {row["source"] for row in _json(done.job.folder / "receipt.json")["parts"]} == {"reused"}
    assert (
        f"LMP-0001 was reused from part-cache/{key}, whose entry holds its mass measurement for another request "
        "than this build asks, so the checks that need it are unknown"
    ) in _unrun(done, "LMP-0001")


def test_an_entry_whose_stored_print_file_was_altered_is_never_reused(tmp_path: Path) -> None:
    """An entry whose stored STL isn't the bytes it recorded is damaged: the part is built and exported again,
    and the altered bytes are in no output of the build."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    first = _built(project, version, ProcessFake(), keys=Accessor())
    key = {row["pn"]: row["key"] for row in _json(first.job.folder / "receipt.json")["parts"]}["LMP-0001"]
    stl = _cache(project) / key / "outputs" / "LMP-0001.stl"
    original = stl.read_bytes()
    altered = original[:-1] + bytes([original[-1] ^ 0xFF])
    stl.write_bytes(altered)

    done = _built(project, version, ProcessFake(), keys=Accessor())

    rows = {row["pn"]: row for row in _json(done.job.folder / "receipt.json")["parts"]}
    assert (rows["LMP-0001"]["source"], rows["LMP-0004"]["source"]) == ("built", "reused")
    damaged = [each for each in done.findings if each.code == "cache.entry_damaged"]
    assert [(each.subject, each.path) for each in damaged] == [("LMP-0001", f"part-cache/{key}")]
    published = (done.job.folder / "print/LMP-0001.stl").read_bytes()
    assert published == (first.job.folder / "print/LMP-0001.stl").read_bytes() != altered
    listed = {row["role"]: row for row in _json(done.job.folder / "receipt.json")["outputs"]}
    assert listed["print/LMP-0001.stl"]["producer"] == PRINTER
    assert hashlib.sha256(altered).hexdigest() not in {row["sha256"] for row in listed.values()}


TURNED = {"axis": [1.0, 0.0, 0.0], "deg": 180.0}
"""LMP-0004's orientation in the second version of :func:`test_an_orientation_edited_after_the_record_was_pinned_never_poisons_the_cache`."""


def _turned_after_pinning(project: World, monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """Versions A and B of ``project``, which differ only in LMP-0004's orientation, as modelled against turned
    180° about x, with the next build's staged part.toml edited to B's just after it pinned its record, once."""
    first = saved(project.save("as modelled")).version
    path, old, new = EDITS[0]
    (project.folder / path).write_text((project.folder / path).read_text().replace(old, new))
    second = saved(project.save("turned")).version
    bound = build_job._bound_record

    def edited(job: Job) -> Any:
        found = bound(job)
        monkeypatch.setattr(build_job, "_bound_record", bound)  # once: the next build's staging is untouched
        staged = job.source / path
        staged.chmod(0o644)
        staged.write_text(staged.read_text().replace(old, new))
        return found

    monkeypatch.setattr(build_job, "_bound_record", edited)
    return first, second


def test_an_orientation_edited_after_the_record_was_pinned_never_poisons_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Versions A and B differ only in LMP-0004's orientation, as modelled against turned 180° about x. A build of
    A whose staged part.toml is edited to B's just after the build pinned A's record exports A's orientation, so it
    keys LMP-0004 with nothing: the key it read is B's. A later clean build of B, on the same cache, builds
    LMP-0004 and lists both its freshly exported, turned print files; it never reuses A's files under B's key."""
    project = world(tmp_path, lamp=True)
    first, second = _turned_after_pinning(project, monkeypatch)
    racy = _run(project, first, ProcessFake(oriented=True), keys=Accessor())
    assert isinstance(racy, BuildDone), racy
    assert ("kernel.reuse_unkeyed", "LMP-0004") in {(each.code, each.subject) for each in racy.findings}
    kernel = ProcessFake(oriented=True)

    done = _built(project, second, kernel, keys=Accessor())

    receipt = _json(done.job.folder / "receipt.json")
    rows = {row["pn"]: row for row in receipt["parts"]}
    assert rows["LMP-0004"]["source"] == "built"
    exported = [asked["parts"] for _, _, asked, hook in kernel.requests if hook == "kernel/export"]
    assert exported == [[{"pn": "LMP-0004", "rotation": TURNED}]]  # one export of the print pair
    listed = {row["role"]: row for row in receipt["outputs"]}
    for fmt in ("3mf", "stl"):
        role = f"print/LMP-0004.{fmt}"
        data = (done.job.folder / role).read_bytes()
        assert data == mesh_bytes(fmt, _label(fmt, "LMP-0004", TURNED))
        sha256 = hashlib.sha256(data).hexdigest()
        assert (listed[role]["producer"], listed[role]["sha256"]) == (PRINTER, sha256)
    assert _credit(project, done) is None


def _edit_model(part: KernelPartRequest) -> None:
    """Append a line to LMP-0004's staged model.py just before the kernel reads it; other parts are untouched."""
    if part.pn != "LMP-0004":
        return
    model = Path(part.model)
    model.chmod(0o644)
    model.write_text(model.read_text() + "\nCHANGED = True\n")


def test_a_model_edited_while_a_part_with_an_unpinned_key_builds_is_never_credited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1297 review round 2 (P0): the build of A whose staged part.toml is turned to B's just after it pinned A's
    record keys LMP-0004 with nothing. Its staged model.py is then edited just before the kernel reads it. The kernel
    reads the model and the files beside it once and checks them against the saved version's sha256, keyed or not
    (bead bhn-zr467), so it never builds the edit: LMP-0004 fails with ``build.source_changed``, the build has no receipt, and it is never credited as A's."""
    project = world(tmp_path, lamp=True)
    first, _ = _turned_after_pinning(project, monkeypatch)

    racy = _run(project, first, ProcessFake(oriented=True, before=_edit_model), keys=Accessor())

    assert isinstance(racy, BuildDone), racy
    assert ("kernel.reuse_unkeyed", "LMP-0004") in {(each.code, each.subject) for each in racy.findings}
    rows = {row["pn"]: row for row in racy.rows}
    assert (rows["LMP-0004"]["state"], rows["LMP-0004"]["error"]["code"]) == (
        "failed",
        "build.source_changed",
    )
    assert not (racy.job.folder / "receipt.json").exists()
    assert _credit(project, racy) is not None


def _other_plugin_version(receipt: dict[str, Any]) -> None:
    """LMP-0001's reused row keyed with another FDM plugin version, its key, entry and outputs made to agree."""
    (row,) = [each for each in receipt["parts"] if each["pn"] == "LMP-0001"]
    row["key_document"]["processes"] = {"fdm": "9.9.9"}
    key = part_key(PartKeyDocument.model_validate(row["key_document"]))
    old, row["key"], row["entry"] = row["entry"], key, f"part-cache/{key}"
    for output in receipt["outputs"]:
        if output["producer"] == old:
            output["producer"] = row["entry"]


def test_a_part_row_keyed_with_a_plugin_the_core_doesn_t_ship_binds_nothing(tmp_path: Path) -> None:
    """A reused row whose key holds another version of the FDM plugin than the core's, its key and producers
    consistent, is ``build.reuse_unbound``: no binding recomputes a key over a plugin it doesn't run."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    _built(project, version, ProcessFake(), keys=Accessor())
    done = _built(project, version, ProcessFake(), keys=Accessor())
    assert _credit(project, done) is None
    path = done.job.folder / "receipt.json"
    receipt = _json(path)
    _other_plugin_version(receipt)
    path.write_bytes(json.dumps(receipt).encode())

    assert getattr(_credit(project, done), "code", None) == "build.reuse_unbound"


OTHER_PRINTER_KEY = "e" * 64
"""Another environment key of the print exporter, as a change to the build123d environment gives it."""


def _print_producers(done: BuildDone) -> dict[str, str]:
    listed = {row["role"]: row for row in _json(done.job.folder / "receipt.json")["outputs"]}
    return {role: listed[role]["producer"] for role in PRINTS}


@pytest.mark.parametrize(
    ("printer_key", "source"),
    [
        pytest.param(BUILD123D, "reused", id="unchanged"),
        pytest.param(OTHER_PRINTER_KEY, "built", id="changed"),
    ],
)
def test_the_print_exporter_s_environment_decides_whether_a_second_build_reuses_the_print_files(
    tmp_path: Path, printer_key: str, source: str
) -> None:
    """PR-justified: design-v8.7 §9 Part cache, an entry's print files are never reused once a fresh export would
    differ; a stale reuse credits files from another environment, so a PR must catch it before merge.

    The lamp's parts build on CadQuery and their print files are exported by build123d. After a first build stored
    them, a second build whose build123d environment key is unchanged reuses every part and exports nothing; one
    whose key changed, the CadQuery key the same, misses, so it exports each part's print pair again and lists each
    print file with the exporter as its producer. Each receipt row's key document names the exporter and the key it
    was keyed with, and the receipt credits."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    _built(project, version, ProcessFake(), keys=Accessor())
    kernel = ProcessFake(
        launch=printer_key
    )  # the host launches the exporter in the environment its preflight gives

    done = _built(project, version, kernel, keys=Accessor(keys={**KEYS, PRINTER: printer_key}))

    every = {row["pn"]: row for row in _json(done.job.folder / "receipt.json")["parts"]}
    rows = {pn: every.pop(pn) for pn in MADE}
    assert {pn: row["source"] for pn, row in rows.items()} == dict.fromkeys(MADE, source)
    named = {pn: row["key_document"].get("exporter") for pn, row in rows.items()}
    assert named == dict.fromkeys(MADE, {"provider": PRINTER, "key": printer_key})
    assert {(row["source"], row["key_document"].get("exporter")) for row in every.values()} == {
        ("reused", None)
    }
    exported = sorted(
        asked["parts"][0]["pn"] for _, _, asked, hook in kernel.requests if hook == "kernel/export"
    )
    assert exported == ([] if source == "reused" else sorted(MADE))
    entries = {pn: row.get("entry") for pn, row in rows.items()}
    wanted = {role: entries[role.removeprefix("print/").rsplit(".", 1)[0]] for role in PRINTS}
    assert _print_producers(done) == (wanted if source == "reused" else dict.fromkeys(PRINTS, PRINTER))
    assert _credit(project, done) is None


@dataclass
class _PlaceholderPrinter(Accessor):
    """:class:`Accessor` whose answer for ``placeholder``, the print exporter unless named, pins ``benchhand-kernel``
    at the unpublished placeholder version, which the host replaces with a workspace's or a release's wheel before
    it builds the environment it launches the provider in."""

    placeholder: str = PRINTER

    def preflight(self, name: str) -> Preflight:
        found = super().preflight(name)
        if name != self.placeholder:
            return found
        placeholder = PinnedDistribution("benchhand-kernel", PLACEHOLDER_VERSION, ("1" * 64,))
        return dataclasses.replace(found, distributions=(placeholder,))


@pytest.mark.parametrize(
    "keys",
    [
        pytest.param(lambda: Accessor(keys={PROVIDER: KEYS[PROVIDER]}), id="no exporter key"),
        pytest.param(_PlaceholderPrinter, id="a placeholder pin"),
    ],
)
def test_a_build_whose_print_exporter_has_no_key_stores_and_reuses_no_part_with_print_files(
    tmp_path: Path, keys: Callable[[], Accessor]
) -> None:
    """PR-justified: design-v8.7 §9 Part cache, fail closed: an entry stored with print files under no exporter key
    would be reused after any build123d change, a stale credit a PR must catch before merge.

    With no environment key of build123d, the print exporter, or one from an answer that still pins the
    placeholder, the build reports ``kernel.reuse_unkeyed`` for the exporter and keys no part with print files: it
    exports each one's print pair, lists the exporter as each print file's producer and stores no entry of it, so no
    later build reuses one. The lamp's other parts, which have no print files, are still keyed."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    kernel = ProcessFake()

    done = _built(project, version, kernel, keys=keys())

    unkeyed = [each.subject for each in done.findings if each.code == "kernel.reuse_unkeyed"]
    assert unkeyed == [PRINTER]
    every = {row["pn"]: row for row in _json(done.job.folder / "receipt.json")["parts"]}
    rows = {pn: every.pop(pn) for pn in MADE}
    assert {pn: (row["source"], row.get("key")) for pn, row in rows.items()} == dict.fromkeys(
        MADE, ("built", None)
    )
    assert all(row.get("key") for row in every.values())  # the parts with no print files are keyed
    exported = sorted(
        asked["parts"][0]["pn"] for _, _, asked, hook in kernel.requests if hook == "kernel/export"
    )
    assert exported == sorted(MADE)
    assert _print_producers(done) == dict.fromkeys(PRINTS, PRINTER)
    stored = {_json(path)["key_document"]["pn"] for path in _cache(project).glob("*/entry.json")}
    assert stored == set(every)


def _keyed_rows(done: BuildDone) -> dict[str, tuple[str, str | None]]:
    """Each made FDM part's receipt row: its source and its key, None when it names none."""
    rows = {row["pn"]: row for row in _json(done.job.folder / "receipt.json")["parts"]}
    return {pn: (rows[pn]["source"], rows[pn].get("key")) for pn in MADE}


@pytest.mark.parametrize(
    "launch",
    [pytest.param(OTHER_PRINTER_KEY, id="another environment"), pytest.param(None, id="no launch key")],
)
def test_print_files_exported_in_another_environment_than_the_preflight_s_are_never_stored_under_its_key(
    tmp_path: Path, launch: str | None
) -> None:
    """PR-justified: design-v8.7 §9 Part cache, PR #1308 review round 4 (P0): an entry holds print files under the
    key of the environment that exported them; one stored under a preflight's key from another launch is credited
    to an environment that never made it, so a PR must catch it before merge.

    The preflight gives build123d's fully pinned key A, but the host launches the first build's exports in B, or
    reports no environment: their files differ from A's. That build keys no FDM part with print files, reports
    ``kernel.reuse_unkeyed`` for the exporter and stores none of them. A second build, launched in A, exports
    each part afresh, with A's bytes, and stores them under A, so a third, unchanged, reuses A's files."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version

    first = _built(project, version, ProcessFake(launch=launch), keys=Accessor())

    assert _keyed_rows(first) == dict.fromkeys(MADE, ("built", None))
    assert PRINTER in [each.subject for each in first.findings if each.code == "kernel.reuse_unkeyed"]
    assert {_json(path)["key_document"]["pn"] for path in _cache(project).glob("*/entry.json")}.isdisjoint(
        MADE
    )
    assert _credit(project, first) is None
    kernel = ProcessFake()
    second = _built(project, version, kernel, keys=Accessor())
    exported = sorted(
        asked["parts"][0]["pn"] for *_, asked, hook in kernel.requests if hook == "kernel/export"
    )
    assert exported == sorted(MADE)
    assert {pn: source for pn, (source, _) in _keyed_rows(second).items()} == dict.fromkeys(MADE, "built")
    for role in PRINTS:
        pn, fmt = role.removeprefix("print/").rsplit(".", 1)
        assert (second.job.folder / role).read_bytes() == mesh_bytes(fmt, f"{fmt} of {pn}")
    kernel = ProcessFake()

    third = _built(project, version, kernel, keys=Accessor())

    assert _keyed_rows(third) == {pn: ("reused", key) for pn, (_, key) in _keyed_rows(second).items()}
    assert [hook for *_, hook in kernel.requests if hook == "kernel/export"] == []
    for role in PRINTS:
        assert (third.job.folder / role).read_bytes() == (second.job.folder / role).read_bytes()
    assert _credit(project, third) is None


@pytest.mark.parametrize(
    "keys",
    [
        pytest.param(lambda: Accessor(keys={PROVIDER: KEYS[PROVIDER]}), id="no exporter key"),
        pytest.param(lambda: _PlaceholderPrinter(placeholder=PROVIDER), id="a placeholder pin on cadquery"),
    ],
)
def test_a_model_edited_while_a_part_with_no_exporter_key_builds_is_never_credited(
    tmp_path: Path, keys: Callable[[], Accessor]
) -> None:
    """PR-justified: design-v8.7 §9 Part cache, PR #1308 review round 4 (P0), PR #1358 review (P0): a part with no
    print-exporter key, or whose kernel's answer pins a placeholder and so has no key, still has its staged source
    checked by its kernel's verified read (bead bhn-zr467); without it an edit made while the kernel built is
    credited to the saved version, so a PR must catch it before merge.

    With CadQuery keyed and build123d not, or build123d keyed and CadQuery's answer a placeholder, LMP-0004's
    staged model.py is edited just before the kernel reads it: LMP-0004 fails with ``build.source_changed``, the
    build has no receipt, and it is never credited."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version

    racy = _run(project, version, ProcessFake(before=_edit_model), keys=keys())

    assert isinstance(racy, BuildDone), racy
    rows = {row["pn"]: row for row in racy.rows}
    assert (rows["LMP-0004"]["state"], rows["LMP-0004"]["error"]["code"]) == (
        "failed",
        "build.source_changed",
    )
    assert not (racy.job.folder / "receipt.json").exists()
    assert _credit(project, racy) is not None


@pytest.mark.parametrize(
    "keys",
    [
        pytest.param(
            lambda: Accessor(keys={PROVIDER: KEYS[PROVIDER]}, resolved=_resolved("2.8.0")),
            id="no exporter key",
        ),
        pytest.param(
            lambda: _PlaceholderPrinter(resolved=_resolved("2.8.0"), placeholder=PROVIDER),
            id="a placeholder pin on cadquery",
        ),
    ],
)
def test_a_header_the_kernel_s_environment_doesnt_satisfy_refuses_a_part_with_no_exporter_key(
    tmp_path: Path, keys: Callable[[], Accessor]
) -> None:
    """PR-justified: design-v8.7 §9 Part cache (FR-072), PR #1308 review round 4 (P0), PR #1358 review (P0): a
    header the environment doesn't satisfy is built under pins it never asked for, so a PR must catch a path that
    skips the check.

    A part with no print-exporter key, or whose kernel's answer pins a placeholder, is still refused by its inline
    header when the known CadQuery environment doesn't satisfy it: LMP-0004 fails with
    ``kernel.header_incompatible`` and is never sent to its kernel."""
    project = world(tmp_path, lamp=True)
    model = project.folder / "parts/LMP-0004/model.py"
    header = '# /// script\n# requires-python = ">=3.12,<3.13"\n# dependencies = ["cadquery==2.4.0"]\n# ///\n'
    model.write_text(header + model.read_text())
    version = saved(project.save("the lamp")).version
    kernel = ProcessFake()

    done = _run(project, version, kernel, keys=keys())

    assert isinstance(done, BuildDone), done
    assert "LMP-0004" not in [pn for *_, pns in kernel.asked for pn in pns]
    rows = {row["pn"]: row for row in done.rows}
    assert (rows["LMP-0004"]["state"], rows["LMP-0004"]["error"]["code"]) == (
        "failed",
        "kernel.header_incompatible",
    )


def test_a_header_saved_just_before_the_staged_source_s_snapshot_is_refused_not_built_under_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR-justified: design-v8.7 §9 Part cache (FR-072), PR #1358 review round 3 (P0): a header read before the
    staged source's snapshot approves a model the kernel never builds, and the post-build check, against that
    snapshot, passes the replacement, so a PR must catch a header check run before the snapshot.

    LMP-0004 alone is built, with CadQuery 2.8.0 keyed and no print-exporter key. A header requiring
    ``cadquery==2.4.0`` is saved to its staged model.py just before the snapshot: LMP-0004 fails with
    ``kernel.header_incompatible``, is never sent to its kernel, and the build has no receipt and no credit."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    staged = build_job._staged_document
    header = '# /// script\n# requires-python = ">=3.12,<3.13"\n# dependencies = ["cadquery==2.4.0"]\n# ///\n'
    saves = []

    def saved_first(request: KernelPartRequest, built: Any) -> Any:
        if request.pn == "LMP-0004" and not saves:
            model = Path(request.model)
            model.chmod(0o644)
            model.write_text(header + model.read_text())
            saves.append(request.pn)
        return staged(request, built)

    monkeypatch.setattr(build_job, "_staged_document", saved_first)
    kernel = ProcessFake()
    keys = Accessor(keys={PROVIDER: KEYS[PROVIDER]}, resolved=_resolved("2.8.0"))

    done = _run(project, version, kernel, ["LMP-0004"], keys)

    assert isinstance(done, BuildDone), done
    assert saves == ["LMP-0004"]
    assert [pns for *_, pns in kernel.asked if "LMP-0004" in pns] == []
    rows = {row["pn"]: row for row in done.rows}
    assert (rows["LMP-0004"]["state"], rows["LMP-0004"]["error"]["code"]) == (
        "failed",
        "kernel.header_incompatible",
    )
    assert not (done.job.folder / "receipt.json").exists()
    assert _credit(project, done) is not None


def _no_exporter(document: dict[str, Any]) -> None:
    del document["exporter"]


def _another_exporter(document: dict[str, Any]) -> None:
    document["exporter"]["provider"] = PROVIDER


@pytest.mark.parametrize(
    "edit",
    [pytest.param(_no_exporter, id="no exporter"), pytest.param(_another_exporter, id="another exporter")],
)
def test_a_reused_row_whose_key_names_no_print_exporter_or_another_binds_nothing(
    tmp_path: Path, edit: Callable[[dict[str, Any]], None]
) -> None:
    """PR-justified: design-v8.7 §9 Binding, a reused row's print files are credited only under the exporter its
    key recomputes with; a row that drops or swaps it is false credit, so a PR must catch it before merge.

    A reused FDM row whose key document holds no print exporter, or names another provider than build123d, its
    key, entry and producers made to agree, is ``build.reuse_unbound``: the binding recomputes the key with the
    exporter the row holds, and a part with print files has no key without build123d's."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    _built(project, version, ProcessFake(), keys=Accessor())
    done = _built(project, version, ProcessFake(), keys=Accessor())
    assert _credit(project, done) is None
    path = done.job.folder / "receipt.json"
    receipt = _json(path)
    (row,) = [each for each in receipt["parts"] if each["pn"] == "LMP-0001"]
    edit(row["key_document"])
    key = part_key(PartKeyDocument.model_validate(row["key_document"]))
    old, row["key"], row["entry"] = row["entry"], key, f"part-cache/{key}"
    for output in receipt["outputs"]:
        if output["producer"] == old:
            output["producer"] = row["entry"]
    path.write_bytes(json.dumps(receipt).encode())

    assert getattr(_credit(project, done), "code", None) == "build.reuse_unbound"


def _no_files(output: dict[str, Any]) -> None:
    output["files"] = [each for each in output["files"] if each["format"] != "stl"]


def _other_digest(output: dict[str, Any]) -> None:
    (stl,) = [each for each in output["files"] if each["format"] == "stl"]
    stl["sha256"] = "0" * 64


def _open_after(output: dict[str, Any]) -> None:
    (stl,) = [each for each in output["checks"] if each["format"] == "stl"]
    output["checks"].append({**stl, "closed": False})


def _cracked(output: dict[str, Any]) -> None:
    (stl,) = [each for each in output["checks"] if each["format"] == "stl"]
    stl["crack"] = "edge (12, 13) has one triangle"


def _other_kernel(output: dict[str, Any]) -> None:
    output["kernel"] = KERNEL


@pytest.mark.parametrize(
    "kernel",
    [
        pytest.param(lambda: ProcessFake(contradict=_no_files), id="no file row"),
        pytest.param(lambda: ProcessFake(contradict=_other_digest), id="another digest"),
        pytest.param(lambda: ProcessFake(contradict=_open_after), id="a closed check then an open one"),
        pytest.param(lambda: ProcessFake(coverage="fail"), id="a fail no mesh check explains"),
        pytest.param(lambda: ProcessFake(contradict=_cracked), id="a closed stl with a crack"),
        pytest.param(lambda: ProcessFake(contradict=_other_kernel), id="another kernel than build123d"),
    ],
)
def test_an_export_reply_that_contradicts_its_artifact_credits_no_print_file(
    lamp: tuple[World, str, pygit2.Oid], kernel: Callable[[], ProcessFake]
) -> None:
    """Each pair's reply keeps valid artifacts and a pass readback, but its output contradicts its STL, its
    coverage or the provider asked: a ``fail`` coverage while both mesh checks are closed and wound outward, an STL
    check that is closed and has a crack, or the kernel cadquery from kernel-build123d. Neither file of the pair is
    published, their roles are missing and the receipt lists neither, and ``fdm.print_readback`` reads
    ``readback.missing``, never the reply's pass."""
    project, version, _ = lamp

    done = _built(project, version, kernel())

    assert [role for role in _missing_roles(done) if role.startswith("print/")] == PRINTS
    assert not any((done.job.folder / role).exists() for role in PRINTS)
    listed = {row["role"] for row in _json(done.job.folder / "receipt.json")["outputs"]}
    assert not set(PRINTS) & listed
    assert [(each.code, each.subject) for each in done.findings if each.path == PRINTER] == [
        ("kernel.reply_invalid", pn) for pn in MADE
    ]
    assert {_fdm(done)[("fdm.print_readback", pn)] for pn in MADE} == {("unknown", "readback.missing")}


def test_a_rejected_print_export_is_reported_as_errors_so_far_while_the_build_succeeds(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """bhn-8uino (PR #1858 review, P2): a print export the kernel's reply contradicts leaves a
    ``kernel.reply_invalid`` error, yet the build writes its receipt and succeeds. While it runs, its provisional
    findings report that error as found so far and never say the build will fail; the job then succeeds, with the
    readback ``unknown``."""
    project, version, _ = lamp
    kept: list[Provisional] = []
    reported: list[str | None] = []
    clock = StageClock(progress=lambda _fraction, message: reported.append(message), found=kept.append)
    kernel = ProcessFake(contradict=_no_files)
    call = BuildCall(
        version, new_ulid(), None, processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel), stages=clock
    )

    done = build_version(project.open(), kernel, call, None)

    assert isinstance(done, BuildDone), done
    codes = [each.finding.code for each in kept[-1].findings]
    assert "kernel.reply_invalid" in codes
    assert not any(each.fails for each in kept)
    assert any(message is not None and "errors found so far" in message for message in reported)
    assert not any(message is not None and "will fail" in message for message in reported)
    assert not done.failed
    assert {_fdm(done)[("fdm.print_readback", pn)] for pn in MADE} == {("unknown", "readback.missing")}


def _tree(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*"))


def test_a_job_directory_swapped_for_a_link_while_an_export_runs_is_never_written_through(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """As the first export returns its verified artifact, the job directory is moved and its name made a link to a
    sibling with no ``print/``: nothing is published through the link, the build stops with ``build.path_refused``
    and gets no receipt, and the sibling holds what it held."""
    project, version, _ = lamp
    jobs = project.folder / ".benchhand" / "tmp"
    sibling = jobs / "sibling"  # no job's name, so no stale sweep removes it
    sibling.mkdir(parents=True)
    (sibling / "kept.txt").write_text("the sibling's own file\n")
    before = _tree(sibling)
    moved: list[Path] = []

    def swap(job: Path) -> None:
        aside = job.with_name(job.name + "-aside")
        job.rename(aside)
        os.symlink(sibling.name, job)
        moved.append(aside)

    done = _run(project, version, ProcessFake(at_export=swap))

    assert isinstance(done, Finding)
    assert done.code == "build.path_refused"
    assert _tree(sibling) == before
    (aside,) = moved
    assert not (aside / "receipt.json").exists() and not (aside / "print").exists()
