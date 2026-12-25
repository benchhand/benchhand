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

import hashlib
import json
import os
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
from benchhand_core.kernel import build_job
from benchhand_core.kernel.assemble_stage import KernelAssembly
from benchhand_core.kernel.build_evidence import build_evidence
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.build_stage import KernelParts
from benchhand_core.kernel.part_key import part_key
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.machines.snapshot import SNAPSHOT_DIR, read_snapshot
from benchhand_core.middleware.digest import canonical_json
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.job import Job
from benchhand_core.project.store import Store, find_store, project_store_dir
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from project.save_support import H2D_TOML, World, saved, world

from kernel.test_build_job import MADE
from kernel.test_build_reuse import MANUFACTURED, Accessor, Kernel

PROVIDER = "kernel-cadquery"
"""The provider of the kernel the lamp's parts build on, which measures and exports them."""
KERNEL = {"name": "cadquery", "version": "2.5.2"}
BOUNDS = {"min": [0.0, 0.0, 0.0], "max": [40.0, 30.0, 20.0]}
WALL_MM = 2.5
VOLUME_MM3 = 1500.0
FDM_CHECKS = (
    "fdm.enclosure",
    "fdm.fits_build_volume",
    "fdm.material_supported",
    "fdm.min_feature",
    "fdm.nozzle_layer",
    "fdm.temperatures",
)
PRINTS = [f"print/{pn}.{fmt}" for pn in MADE for fmt in ("3mf", "stl")]
"""The FDM plugin's print files of the lamp's made parts, in the plan's order."""


def _inspected(asked: dict[str, Any], coverage: str, extents: Mapping[str, float]) -> HookOutcome:
    """A ``kernel/inspect`` reply measuring each part ``asked`` names, at :data:`BOUNDS`, its x extent the one
    ``extents`` gives the name of the STEP file its geometry names, when it gives one."""
    densities = {each["pn"]: each["gPerCm3"] for each in asked.get("densities") or ()}
    steps = {each["pn"]: Path(each["step"]["path"]).name for each in asked["geometry"]}
    rows = []
    for pn in asked["parts"]:
        if asked["operation"] == "inspect":
            strict = {"status": "pass", "failures": []}
            x = extents.get(steps[pn], BOUNDS["max"][0])
            row = {
                "pn": pn,
                "valid": True,
                "solids": 1,
                "strict_boolean": strict,
                "faces": 6,
                "bounds_mm": {"min": BOUNDS["min"], "max": [x, *BOUNDS["max"][1:]]},
            }
        elif asked["operation"] == "wall_thickness":
            row = {"pn": pn, "status": "sampled", "sampled_min_mm": WALL_MM, "at": [0.0, 0.0, 0.0]}
            row |= {"samples": 120, "coverage": 1.0}
        else:
            row = {"pn": pn, "volume_mm3": VOLUME_MM3, "centre_mm": [5.0, 5.0, 7.5]}
            if pn in densities:
                row["mass_g"] = VOLUME_MM3 * densities[pn] / 1000
        rows.append(row)
    output = {"operation": asked["operation"], "kernel": KERNEL, "values": {"parts": rows}}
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
    the operations it answers with an ``unknown`` coverage, ``open`` the formats whose mesh check says open, and
    ``extents`` the x extent it measures of a STEP by its file name. ``at_parts`` runs on the job directory as a
    ``parts`` reply returns, ``at_assemble`` as an ``assemble`` stage is sent and ``at_export`` once, as the first
    export reply returns its verified artifact; ``contradict`` may change an export reply's output. With
    ``oriented``, each export's bytes name the rotation it was asked in (:func:`_label`)."""

    unknown: frozenset[str] = frozenset()
    open: frozenset[str] = frozenset()
    extents: Mapping[str, float] = field(default_factory=dict)
    at_parts: Callable[[Path], None] | None = None
    at_assemble: Callable[[Path], None] | None = None
    at_export: Callable[[Path], None] | None = None
    contradict: Callable[[dict[str, Any]], None] | None = None
    requests: list[tuple[str, Path, dict[str, Any], str]] = field(default_factory=list)
    oriented: bool = False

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
            return _inspected(asked, coverage, self.extents)
        assert hook == "kernel/export"
        files, checks, artifacts = [], [], []
        rotations = {each["pn"]: each.get("rotation") for each in asked["parts"]}
        for each in asked["outputs"]:
            fmt, pn, path = each["format"], each["pn"], Path(each["path"])
            data = mesh_bytes(fmt, _label(fmt, pn, rotations[pn]) if self.oriented else f"{fmt} of {pn}")
            path.write_bytes(data)
            sha256 = hashlib.sha256(data).hexdigest()
            name_in = path.relative_to(out_dir).as_posix()
            artifacts.append(
                VerifiedArtifact(name_in, f"model/{fmt}", f"export-{fmt}", len(data), sha256, data)
            )
            files.append({"pn": pn, "format": fmt, "path": str(path), "sha256": sha256, "bytes": len(data)})
            checks.append({"pn": pn, "format": fmt, "closed": fmt not in self.open, "outward": True})
        output = {"kernel": KERNEL, "files": files, "checks": checks}
        if self.contradict is not None:
            self.contradict(output)
        if self.at_export is not None:
            at_export, self.at_export = self.at_export, None
            at_export(out_dir.parents[2])
        return HookOutcome("pass", None, {"output": output}, tuple(artifacts))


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
        "materials.toml",
        'nozzle_c = [230, 250]\nbed_c = [70, 90]\nenclosure = "none"',
        'nozzle_c = [360, 380]\nbed_c = [70, 90]\nenclosure = "required"',
    ),
)
"""The edited lamp's two edits: LMP-0004 hinted turned 180° about x, and the project's petg needing an enclosure and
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
        "fdm.temperatures": ("pass", None),
    }
    assert _fdm(done) == {(check, pn): found for pn in MADE for check, found in expected.items()}
    inspected = [(asked["operation"], asked["parts"], hook) for _, _, asked, hook in kernel.requests[:3]]
    assert inspected == [
        (op, [MADE[0]], "kernel/inspect") for op in ("inspect", "wall_thickness", "mass_props")
    ]
    _, out_dir, mass, _ = kernel.requests[2]
    assert out_dir == done.job.folder / "process" / MADE[0] / "3"
    assert mass["densities"] == [{"pn": MADE[0], "gPerCm3": 1.27}]
    step = done.job.folder / "kernel" / "cadquery" / "parts" / MADE[0] / "part.step"
    assert mass["geometry"][0]["step"] == {
        "path": str(step),
        "sha256": hashlib.sha256(step.read_bytes()).hexdigest(),
    }
    assert {name for name, *_ in kernel.requests} == {PROVIDER}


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
    assert exports == [
        ([{"pn": "LMP-0001"}], ["3mf"]),
        ([{"pn": "LMP-0001"}], ["stl"]),
        ([{"pn": "LMP-0004", "rotation": {"axis": [1.0, 0.0, 0.0], "deg": 180.0}}], ["3mf"]),
        ([{"pn": "LMP-0004", "rotation": {"axis": [1.0, 0.0, 0.0], "deg": 180.0}}], ["stl"]),
    ]
    for role in PRINTS:
        fmt, pn = role.rsplit(".", 1)[1], role.split("/")[1].rsplit(".", 1)[0]
        assert (folder / role).read_bytes() == mesh_bytes(fmt, f"{fmt} of {pn}")
    receipt = _json(folder / "receipt.json")
    producers = {row["role"]: row["producer"] for row in receipt["outputs"]}
    assert {role: producers.get(role) for role in [*PRINTS, "print/hints.json"]} == {
        **dict.fromkeys(PRINTS, PROVIDER),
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
    check is open isn't written: its role is ``output.missing`` with ``kernel.export_mesh_failed``."""
    project, version, _ = lamp

    done = _built(
        project, version, ProcessFake(unknown=frozenset({"wall_thickness"}), open=frozenset({"stl"}))
    )

    found = _fdm(done)
    assert {found[("fdm.min_feature", pn)] for pn in MADE} == {("unknown", "measurement.missing")}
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


def test_a_build_of_some_parts_runs_the_plugin_over_them_alone_and_publishes_no_hints(
    lamp: tuple[World, str, pygit2.Oid],
) -> None:
    """A build of LMP-0004 measures and exports only it; LMP-0001's checks read ``check.not_run``, but for the
    enclosure its material is exempt from before dispatch, and the hints, which describe the whole version, aren't
    published."""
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
        **{check: ("unknown", "check.not_run") for check in FDM_CHECKS if check != "fdm.enclosure"},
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
    """The version saved a printer too small for the parts. A larger one written over the staged snapshot as the
    parts reply returns is read by no plugin: the machine was read before any part ran, so the fit fails, as an
    unchanged build's does."""
    project, version = _project(tmp_path, SMALL_PRINTER)

    control = _built(project, version, ProcessFake())
    replaced = _built(project, version, ProcessFake(at_parts=_larger))

    assert _fit(control) == {("fail", None)}
    assert _fit(replaced) == {("fail", None)}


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
    asked = [asked for _, _, asked, _ in kernel.requests if asked["geometry"][0]["pn"] == "LMP-0001"]
    assert len(asked) == 5 and all(each["geometry"][0]["step"] == wanted for each in asked)
    credited = {row["role"] for row in _json(done.job.folder / "receipt.json")["outputs"]}
    assert {"print/LMP-0001.3mf", "print/LMP-0001.stl"} <= credited
    ((_, _, stage),) = kernel.assembles
    (installed,) = [each for each in stage.geometry if each.pn == "LMP-0001"]
    assert Path(installed.step.path) == parts / "LMP-0001" / "part.step"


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
    return next(each for each in checks if each["check"] == "outputs_present")["report"]["missing"]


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
    the role is missing and the receipt doesn't list it."""
    project, version, _ = lamp

    done = _built(project, version, kernel())

    assert (done.job.folder / role).read_bytes() == FOREIGN
    assert role in _missing_roles(done)
    receipt = _json(done.job.folder / "receipt.json")
    assert role not in {row["role"] for row in receipt["outputs"]}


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
    export: each 3MF and STL is the first build's, listed with its part's entry as its producer, outputs_present
    misses no print role, only ``env/lock.txt``, which no build writes yet, as the first build's does, and the
    receipt credits. The plugin runs over no reused part, so each of its checks of one, ``fdm.print_readback``
    once M3.20 adds it, reads ``unknown`` with ``check.not_run``: a reused file is never read back as a pass."""
    project = world(tmp_path, lamp=True)
    version = saved(project.save("the lamp")).version
    first = _built(project, version, ProcessFake(), keys=Accessor())
    kernel = ProcessFake()

    done = _built(project, version, kernel, keys=Accessor())

    receipt = _json(done.job.folder / "receipt.json")
    entries = {row["pn"]: row.get("entry") for row in receipt["parts"]}
    assert {row["source"] for row in receipt["parts"]} == {"reused"}
    assert [hook for *_, hook in kernel.requests if hook == "kernel/export"] == []
    listed = {row["role"]: row for row in receipt["outputs"]}
    for role in PRINTS:
        pn = role.removeprefix("print/").rsplit(".", 1)[0]
        stored = hashlib.sha256((first.job.folder / role).read_bytes()).hexdigest()
        assert (listed[role]["producer"], listed[role]["sha256"]) == (entries[pn], stored)
    assert _missing_roles(done) == _missing_roles(first) == ["env/lock.txt"]  # no build writes the lock yet
    fdm = _fdm(done)
    assert {pn for _, pn in fdm} == set(MADE)
    exempt = {key: fdm.pop(key) for key in [key for key in fdm if key[0] == "fdm.enclosure"]}
    assert set(exempt.values()) == {("not_applicable", "enclosure.not_required")}  # planned, not run
    assert set(fdm.values()) == {("unknown", "check.not_run")}
    assert _credit(project, done) is None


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
    assert listed["print/LMP-0001.stl"]["producer"] == PROVIDER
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
    assert exported == [[{"pn": "LMP-0004", "rotation": TURNED}]] * 2
    listed = {row["role"]: row for row in receipt["outputs"]}
    for fmt in ("3mf", "stl"):
        role = f"print/LMP-0004.{fmt}"
        data = (done.job.folder / role).read_bytes()
        assert data == mesh_bytes(fmt, _label(fmt, "LMP-0004", TURNED))
        sha256 = hashlib.sha256(data).hexdigest()
        assert (listed[role]["producer"], listed[role]["sha256"]) == (PROVIDER, sha256)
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
    record keys LMP-0004 with nothing. Its staged model.py is then edited just before the kernel reads it, so the
    kernel builds the edit. The part's source is still checked again after its build, as a keyed part's is:
    LMP-0004 fails with ``build.source_changed``, the build has no receipt, and it is never credited as A's."""
    project = world(tmp_path, lamp=True)
    first, _ = _turned_after_pinning(project, monkeypatch)

    racy = _run(project, first, ProcessFake(oriented=True, before=_edit_model), keys=Accessor())

    assert isinstance(racy, BuildDone), racy
    assert ("kernel.reuse_unkeyed", "LMP-0004") in {(each.code, each.subject) for each in racy.findings}
    assert [each.subject for each in racy.findings if each.code == "cache.source_changed"] == ["LMP-0004"]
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


def _no_files(output: dict[str, Any]) -> None:
    if output["files"][0]["format"] == "stl":
        output["files"] = []


def _other_digest(output: dict[str, Any]) -> None:
    if output["files"][0]["format"] == "stl":
        output["files"][0]["sha256"] = "0" * 64


def _open_after(output: dict[str, Any]) -> None:
    if output["checks"][0]["format"] == "stl":
        output["checks"].append({**output["checks"][0], "closed": False})


@pytest.mark.parametrize(
    "contradict",
    [
        pytest.param(_no_files, id="no file row"),
        pytest.param(_other_digest, id="another digest"),
        pytest.param(_open_after, id="a closed check then an open one"),
    ],
)
def test_an_export_reply_that_contradicts_its_artifact_credits_no_print_file(
    lamp: tuple[World, str, pygit2.Oid], contradict: Callable[[dict[str, Any]], None]
) -> None:
    """Each STL reply keeps a valid artifact and a ``pass`` coverage, but its output contradicts it: no STL is
    published, its role is missing and the receipt doesn't list it, while each 3MF, whose reply agrees, counts."""
    project, version, _ = lamp

    done = _built(project, version, ProcessFake(contradict=contradict))

    stls = [f"print/{pn}.stl" for pn in MADE]
    assert [role for role in _missing_roles(done) if role.startswith("print/")] == stls
    assert not any((done.job.folder / role).exists() for role in stls)
    listed = {row["role"] for row in _json(done.job.folder / "receipt.json")["outputs"]}
    assert not set(stls) & listed and {f"print/{pn}.3mf" for pn in MADE} <= listed
    assert {each.code for each in done.findings if each.path == PROVIDER} == {"kernel.reply_invalid"}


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
