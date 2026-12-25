# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FDM plugin run inside a saved lamp-fdm build (design-v8.7 §6 Boundary, FDM; M3.7e, bead bhn-ni4ib.46).

The kernel is :class:`ProcessFake`, the in-process stand-in of ``kernel/test_build_job.py`` with the two hooks the
plugins need: ``kernel/inspect`` measures each part at fixed bounds, wall and volume, and ``kernel/export`` writes one
mesh of one triangle per destination (``api.kernel_support.mesh_bytes``). Each test reads back what the build wrote
into the job directory: ``checks.json``, the print files, ``print/hints.json`` and ``receipt.json``."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from api.kernel_support import mesh_bytes
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.providers.artifacts import VerifiedArtifact
from benchhand_core.providers.calls import HookOutcome
from project.save_support import World, saved, world

from kernel.test_build_job import MADE, FakeKernel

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


def _inspected(asked: dict[str, Any], coverage: str) -> HookOutcome:
    """A ``kernel/inspect`` reply measuring each part ``asked`` names."""
    densities = {each["pn"]: each["gPerCm3"] for each in asked.get("densities") or ()}
    rows = []
    for pn in asked["parts"]:
        if asked["operation"] == "inspect":
            strict = {"status": "pass", "failures": []}
            row = {
                "pn": pn,
                "valid": True,
                "solids": 1,
                "strict_boolean": strict,
                "faces": 6,
                "bounds_mm": BOUNDS,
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


@dataclass
class ProcessFake(FakeKernel):
    """:class:`FakeKernel` with ``kernel/inspect`` and ``kernel/export``, recording each request. ``unknown`` names
    the operations it answers with an ``unknown`` coverage, and ``open`` the formats whose mesh check says open."""

    unknown: frozenset[str] = frozenset()
    open: frozenset[str] = frozenset()
    requests: list[tuple[str, Path, dict[str, Any], str]] = field(default_factory=list)

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> HookOutcome:
        asked = json.loads(json.dumps(stage))
        self.requests.append((name, out_dir, asked, hook))
        if hook == "kernel/inspect":
            return _inspected(asked, "unknown" if asked["operation"] in self.unknown else "pass")
        assert hook == "kernel/export"
        files, checks, artifacts = [], [], []
        for each in asked["outputs"]:
            fmt, pn, path = each["format"], each["pn"], Path(each["path"])
            data = mesh_bytes(fmt, f"{fmt} of {pn}")
            path.write_bytes(data)
            sha256 = hashlib.sha256(data).hexdigest()
            name_in = path.relative_to(out_dir).as_posix()
            artifacts.append(
                VerifiedArtifact(name_in, f"model/{fmt}", f"export-{fmt}", len(data), sha256, data)
            )
            files.append({"pn": pn, "format": fmt, "path": str(path), "sha256": sha256, "bytes": len(data)})
            checks.append({"pn": pn, "format": fmt, "closed": fmt not in self.open, "outward": True})
        output = {"kernel": KERNEL, "files": files, "checks": checks}
        return HookOutcome("pass", None, {"output": output}, tuple(artifacts))


@pytest.fixture(scope="module")
def lamp(tmp_path_factory: pytest.TempPathFactory) -> tuple[World, str, pygit2.Oid]:
    found = world(tmp_path_factory.mktemp("lamp"), lamp=True)
    version = saved(found.save("the lamp"))
    return found, version.version, version.version_commit


def _built(project: World, version: str, kernel: ProcessFake, parts: list[str] | None = None) -> BuildDone:
    processes = Processes(ProcessRegistry.of(FdmPlugin()), kernel)
    done = build_version(project.open(), kernel, BuildCall(version, new_ulid(), parts, processes=processes))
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
