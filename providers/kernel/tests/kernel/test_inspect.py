# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``kernel/inspect`` hook (spec 016, FR-034 to FR-038, FR-070; bead bhn-tvyop). Each case drives the real
provider over the protocol with the real kernel (``task kernel-test -- cadquery|build123d``), on STEP files this suite
writes with the provider's own writer. The part geometry comes in the request, as the host sends it from a version's
snapshot, and the provider reads nothing from the project.

The prototype's ``test_metrics_volumes_and_mass``, ``test_check_measures_each_read_back_shape_once`` and
``test_check_reads_declarations_from_the_version_snapshot_not_hw`` are ported by name. Then each operation, the strict
Boolean report, the not-applicable reason and the findings for an input the provider can't use. After every operation
the project and the snapshot hold the same bytes."""

from __future__ import annotations

import hashlib
import math
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from _builds import SUITE
from benchhand_core.kernel.interference_stage import interference_of
from benchhand_core.providers import HookRequest, ProviderFailure, call_hook, start_provider
from benchhand_core.providers.manifests import load_manifest
from benchhand_kernel import inspection, measure, step, sweep
from benchhand_provider import Context, HookParamsBase
from benchhand_provider.context import Request
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pln, gp_Pnt
from provider_driver import FEATURES, Result, provider
from repo_support import CHECKOUT

IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
BASE_V = 7434.513322353837  # 20 x 20 x 20 with a through bore of diameter 6: 8000 - 180 pi
ARM_V = 1858.6283305884592  # 20 x 20 x 5, 20 above the base, with a bore of diameter 6: 2000 - 45 pi
BASE, ARM = "TST-0001", "TST-0002"
MANIFESTS = CHECKOUT / "providers" / "kernel" / "manifests"


def box(low: tuple[float, float, float], size: tuple[float, float, float]) -> Any:
    return BRepPrimAPI_MakeBox(gp_Pnt(*low), *size).Shape()


def bored(shape: Any, z: float, height: float) -> Any:
    """``shape`` with a bore of diameter 6 about the z axis, from ``z`` up by ``height``."""
    bore = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, z), gp_Dir(0, 0, 1)), 3.0, height).Shape()
    return BRepAlgoAPI_Cut(shape, bore).Shape()


def base_block() -> Any:
    return bored(box((-10, -10, 0), (20, 20, 20)), -1, 22)


def swing_arm() -> Any:
    return bored(box((-10, -10, 20), (20, 20, 5)), 19, 7)


class World:
    """A project folder, a version's snapshot folder beside it, and the provider that serves both."""

    def __init__(self, base: Path) -> None:
        self.base = base
        self.project = base / "project"
        self.snapshot = base / "snapshot"
        for folder in (self.project, self.snapshot, base / "tmp"):
            folder.mkdir()
        self.runs = 0

    def part(self, pn: str, shape: Any) -> dict[str, Any]:
        """The ``PartGeometry`` of ``shape`` written into the snapshot, as the host sends it."""
        path = self.snapshot / f"{pn}.step"
        step.write_step(shape, f"{pn} part", path)
        return self.entry(pn, path)

    def entry(self, pn: str, path: Path) -> dict[str, Any]:
        glb = self.snapshot / f"{pn}.glb"
        glb.write_bytes(b"glTF")  # carried by the request; no inspection reads it
        return {
            "pn": pn,
            "step": {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()},
            "glb": {"path": str(glb), "sha256": hashlib.sha256(b"glTF").hexdigest()},
            "source": "built",
        }

    def files(self) -> dict[str, str]:
        """Every file of the project and the snapshot with its sha256: the record, as far as a test can see it."""
        found = {}
        for root in (self.project, self.snapshot):
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    found[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
        return found

    def inspect(self, request: dict[str, Any], features: tuple[str, ...] = FEATURES) -> Result:
        """One request, in a provider of its own that the host offered ``features``, with the record checked against
        change."""
        before = self.files()
        self.runs += 1
        with provider(self.base, self.base / "tmp", features) as host:
            result = host.inspect(self.base / f"out-{self.runs}", request)
        assert self.files() == before, "an inspection changed the record"
        return result

    def values(self, request: dict[str, Any], features: tuple[str, ...] = FEATURES) -> dict[str, Any]:
        output = self.inspect(request, features).result["output"]
        assert output["operation"] == request["operation"]
        assert output["kernel"]["name"] == SUITE
        return output["values"]

    @property
    def work(self) -> inspection.Work:
        """A scratch folder for a direct call of an operation, and the root beneath which it reads."""
        return inspection.Work(self.base / "tmp", self.base)

    def out(self) -> Path:
        """The out folder of the last request."""
        return self.base / f"out-{self.runs}"

    def out_path(self, name: str) -> Path:
        """``name`` in the out folder of the next request, which the host makes before it sends one."""
        folder = self.base / f"out-{self.runs + 1}"
        folder.mkdir(exist_ok=True)
        return folder / name


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


@pytest.fixture
def twoarm(world: World) -> list[dict[str, Any]]:
    return [world.part(BASE, base_block()), world.part(ARM, swing_arm())]


def test_metrics_volumes_and_mass(world: World, twoarm: list[dict[str, Any]]) -> None:
    values = world.values(
        {
            "operation": "mass_props",
            "geometry": twoarm,
            "densities": [{"pn": BASE, "gPerCm3": 1.27}, {"pn": ARM, "gPerCm3": 2.70}],
        }
    )
    base, arm = values["parts"]
    assert (base["pn"], arm["pn"]) == (BASE, ARM)
    assert base["volume_mm3"] == pytest.approx(BASE_V, abs=1e-4)
    assert arm["volume_mm3"] == pytest.approx(ARM_V, abs=1e-4)
    assert base["mass_g"] == pytest.approx(9.441831919389372, abs=1e-6)
    assert arm["mass_g"] == pytest.approx(5.01829649258884, abs=1e-6)
    assert base["centre_mm"] == pytest.approx([0.0, 0.0, 10.0], abs=1e-6)
    assert arm["centre_mm"] == pytest.approx([0.0, 0.0, 22.5], abs=1e-6)
    parts = world.values({"operation": "inspect", "geometry": twoarm})["parts"]
    assert [(each["pn"], each["solids"], each["valid"], each["faces"]) for each in parts] == [
        (BASE, 1, True, 7),
        (ARM, 1, True, 7),
    ]
    assert parts[1]["bounds_mm"]["min"] == pytest.approx([-10.0, -10.0, 20.0], abs=1e-6)
    assert parts[1]["bounds_mm"]["max"] == pytest.approx([10.0, 10.0, 25.0], abs=1e-6)


def test_a_part_without_a_density_has_no_mass(world: World, twoarm: list[dict[str, Any]]) -> None:
    values = world.values(
        {"operation": "mass_props", "geometry": twoarm, "densities": [{"pn": ARM, "gPerCm3": 2.70}]}
    )
    assert [("mass_g" in each) for each in values["parts"]] == [False, True]


def test_mass_props_of_named_parts_measures_only_those(world: World, twoarm: list[dict[str, Any]]) -> None:
    values = world.values({"operation": "mass_props", "geometry": twoarm, "parts": [ARM]})
    assert [each["pn"] for each in values["parts"]] == [ARM]


def test_mass_props_asked_for_inertia_gives_each_dense_part_its_tensor_about_its_centre(world: World) -> None:
    """A 10 x 2 x 2 mm bar turned 45 degrees about z: about its centre, along its own axes, it has m (b^2 + c^2) / 12
    lengthwise and m (a^2 + c^2) / 12 across, so in the part's axes xx = yy is their mean, and xy, the negated
    product of inertia, is half their difference: -160 mm^5 times the density. Without ``inertia`` the reply has
    none, nor does a part without a density."""
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax1, gp_Trsf

    turn = gp_Trsf()
    turn.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), math.radians(45))
    bar = BRepBuilderAPI_Transform(box((0, 0, 0), (10, 2, 2)), turn, True).Shape()
    geometry = [world.part(BASE, bar), world.part(ARM, swing_arm())]
    request = {"operation": "mass_props", "geometry": geometry, "densities": [{"pn": BASE, "gPerCm3": 1.27}]}

    asked = world.values({**request, "inertia": True})["parts"]
    plain = world.values(request)["parts"]

    per_mm3 = 1.27 / 1000
    along, across = 40 * (4 + 4) / 12, 40 * (100 + 4) / 12
    wanted = [(along + across) / 2, (along + across) / 2, across, (along - across) / 2, 0.0, 0.0]
    assert asked[0]["inertia_g_mm2"] == pytest.approx([each * per_mm3 for each in wanted], abs=1e-9)
    assert wanted[3] == pytest.approx(-160.0)
    assert "inertia_g_mm2" not in asked[1]
    assert [("inertia_g_mm2" in each) for each in plain] == [False, False]


class Counted:
    """A stand-in for a measurement that keeps each shape it was given and gives the real answer."""

    def __init__(self, real: Any) -> None:
        self.real = real
        self.shapes: list[Any] = []

    def __call__(self, shape: Any) -> Any:
        self.shapes.append(shape)
        return self.real(shape)

    @property
    def repeated(self) -> int:
        return sum(
            1 for i, one in enumerate(self.shapes) if any(one.IsSame(each) for each in self.shapes[:i])
        )


def test_check_measures_each_read_back_shape_once(
    world: World, twoarm: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The box and the volume of a read-back part are OCCT passes over the whole B-rep: an inspection that names a
    part twice reads and measures it once."""
    bounds, mass = Counted(measure.bounds_of), Counted(measure.mass_of)
    monkeypatch.setattr(measure, "bounds_of", bounds)
    monkeypatch.setattr(measure, "mass_of", mass)
    names = [BASE, ARM, BASE, ARM, BASE]
    inspection.op_inspect(
        inspection.KernelInspectPartsInput.model_validate(
            {"operation": "inspect", "geometry": twoarm, "parts": names}
        ),
        world.work,
    )
    inspection.op_mass_props(
        inspection.KernelMassPropsInput.model_validate(
            {"operation": "mass_props", "geometry": twoarm, "parts": names}
        ),
        world.work,
    )
    for counted in (bounds, mass):
        assert len(counted.shapes) == 2
        assert counted.repeated == 0


def test_two_parts_of_one_step_file_and_digest_read_it_once(
    world: World, twoarm: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    reads: list[str] = []
    real = inspection.read_verified

    def counted(ref: Any, what: str, root: Path) -> bytes:
        reads.append(ref.path)
        return real(ref, what, root)

    mass = Counted(measure.mass_of)
    monkeypatch.setattr(inspection, "read_verified", counted)
    monkeypatch.setattr(measure, "mass_of", mass)
    twin = {**twoarm[0], "pn": "TST-0003"}
    values = inspection.op_mass_props(
        inspection.KernelMassPropsInput.model_validate(
            {"operation": "mass_props", "geometry": [twoarm[0], twin]}
        ),
        world.work,
    ).values
    assert reads == [twoarm[0]["step"]["path"]]
    assert len(mass.shapes) == 1
    assert [row["volume_mm3"] for row in values["parts"]] == [pytest.approx(BASE_V, abs=1e-4)] * 2


def test_a_static_inspection_counts_each_parts_solids_once(
    world: World, twoarm: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    solids = Counted(measure.count_solids)
    monkeypatch.setattr(measure, "count_solids", solids)
    inspection.op_inspect(
        inspection.KernelInspectPartsInput.model_validate({"operation": "inspect", "geometry": twoarm}),
        world.work,
    )
    assert len(solids.shapes) == 2
    assert solids.repeated == 0


def test_two_parts_of_one_step_file_and_digest_are_inspected_statically_once(
    world: World, twoarm: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    runs: list[Any] = []
    real = measure.strict_boolean

    def counted(shape: Any, solids: int) -> Any:
        runs.append(shape)
        return real(shape, solids)

    solids = Counted(measure.count_solids)
    faces = Counted(measure.count_faces)
    valid = Counted(measure.is_valid)
    monkeypatch.setattr(measure, "strict_boolean", counted)
    monkeypatch.setattr(measure, "count_solids", solids)
    monkeypatch.setattr(measure, "count_faces", faces)
    monkeypatch.setattr(measure, "is_valid", valid)
    twin = {**twoarm[0], "pn": "TST-0003"}
    values = inspection.op_inspect(
        inspection.KernelInspectPartsInput.model_validate(
            {"operation": "inspect", "geometry": [twoarm[0], twin]}
        ),
        world.work,
    ).values
    assert [row["pn"] for row in values["parts"]] == [twoarm[0]["pn"], "TST-0003"]
    assert values["parts"][0] == {**values["parts"][1], "pn": twoarm[0]["pn"]}
    assert len(runs) == 1
    assert (len(solids.shapes), len(faces.shapes), len(valid.shapes)) == (1, 1, 1)


def test_check_reads_declarations_from_the_version_snapshot_not_hw(
    world: World, twoarm: list[dict[str, Any]]
) -> None:
    """The working tree changes after the version was sealed: its part file holds a bigger block and its
    interfaces declare the pair. The request carries the snapshot's geometry, densities and pairs, and the answers are
    the snapshot's."""
    (world.project / "parts").mkdir()
    step.write_step(
        box((-50, -50, 0), (100, 100, 100)), f"{BASE} part", world.project / "parts" / f"{BASE}.step"
    )
    (world.project / "interfaces.yaml").write_text(f"joints:\n  - pair: [{BASE}, {ARM}]\n", encoding="utf-8")
    (world.project / "materials.yaml").write_text(f"{BASE}: {{density: 9.0}}\n", encoding="utf-8")
    mass = world.values(
        {
            "operation": "mass_props",
            "geometry": twoarm,
            "parts": [BASE],
            "densities": [{"pn": BASE, "gPerCm3": 1.27}],
        }
    )["parts"][0]
    assert mass["volume_mm3"] == pytest.approx(BASE_V, abs=1e-4)
    assert mass["mass_g"] == pytest.approx(9.441831919389372, abs=1e-6)
    moved = IDENTITY.copy()
    moved[11] = 18.0  # the arm, sunk 2 mm into the base
    declared = world.values(
        {
            "operation": "interference",
            "geometry": twoarm,
            "occurrences": [
                {"occurrence": "base", "pn": BASE, "placement": IDENTITY},
                {"occurrence": "arm", "pn": ARM, "placement": moved},
            ],
            "pairs": [],
        }
    )
    assert declared == {"pairs": []}


def test_measure_gives_the_exact_distance_between_parts_faces_and_points(
    world: World, twoarm: list[dict[str, Any]]
) -> None:
    far = [world.part("TST-0003", box((30, 0, 0), (10, 10, 10)))]
    geometry = [*twoarm, *far]
    part_to_part = world.values(
        {"operation": "measure", "geometry": geometry, "from": {"pn": BASE}, "to": {"pn": "TST-0003"}}
    )
    assert part_to_part == {"distance_mm": pytest.approx(20.0, abs=1e-9), "method": "exact"}
    point = world.values(
        {
            "operation": "measure",
            "geometry": geometry,
            "from": {"pn": "TST-0003"},
            "to": {"point": [30, 0, 17]},
        }
    )
    assert point["distance_mm"] == pytest.approx(7.0, abs=1e-9)
    each_face = [
        world.values(
            {
                "operation": "measure",
                "geometry": far,
                "from": {"pn": "TST-0003", "face": face},
                "to": {"point": [35, 5, 25]},
            }
        )["distance_mm"]
        for face in range(6)
    ]
    assert sorted(each_face) == pytest.approx([15.0] + [15.811388300841896] * 4 + [25.0], abs=1e-9)


def test_a_section_gives_the_cut_area_and_perimeter_and_writes_its_drawing(
    world: World, twoarm: list[dict[str, Any]]
) -> None:
    request = {
        "operation": "section",
        "geometry": twoarm,
        "parts": [BASE],
        "plane": {"origin": [0, 0, 10], "normal": [0, 0, 1]},
        "svg": str(world.out_path("section.svg")),
    }
    result = world.inspect(request)
    values = result.result["output"]["values"]
    assert values["area_mm2"] == pytest.approx(371.72566611769184, abs=1e-6)
    assert values["perimeter_mm"] == pytest.approx(98.84955592153875, abs=1e-6)
    assert values["svg"] == request["svg"]
    text = Path(request["svg"]).read_text(encoding="utf-8")
    assert text.startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-10 -10 20 20"')
    assert text.count("<path") == 5  # the four sides of the square and the bore
    assert [(each["path"], each["role"], each["mediaType"]) for each in result.result["artifacts"]] == [
        (request["svg"], "section", "image/svg+xml")
    ]
    assert result.result["coverage"] == {"status": "pass"}


def test_a_section_through_the_real_host_returns_its_drawing_as_an_artifact_the_host_accepts(
    world: World, twoarm: list[dict[str, Any]]
) -> None:
    """The real host starts the provider from its manifest, negotiates with its own ``initialize``, which offers
    ``artifacts``, and verifies the listed drawing as it copies it (``benchhand_core.providers.artifacts``)."""
    out = world.out_path("section.svg").parent
    request = {
        "operation": "section",
        "geometry": twoarm,
        "parts": [BASE],
        "plane": {"origin": [0, 0, 10], "normal": [0, 0, 1]},
        "svg": str(out / "section.svg"),
    }
    world.runs += 1
    manifest = load_manifest(MANIFESTS / f"kernel-{SUITE}.toml")
    connection = start_provider(manifest, [sys.executable, "-m", "benchhand_kernel"], project_root=world.base)
    assert not isinstance(connection, ProviderFailure), connection
    try:
        params = {"projectRoot": str(world.base), "outDir": str(out), "input": request}
        outcome = call_hook([connection], HookRequest("kernel", "inspect", params)).result(timeout=300)
    finally:
        connection.close()
    assert outcome.failure is None, outcome.failure
    assert outcome.coverage == "pass"
    assert outcome.result is not None
    assert outcome.result["output"]["values"]["svg"] == request["svg"]
    assert [(each.name, each.media_type, each.role) for each in outcome.artifacts] == [
        ("section.svg", "image/svg+xml", "section")
    ]
    drawing = outcome.artifacts[0].data
    assert drawing == Path(request["svg"]).read_bytes()
    assert drawing.startswith(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-10 -10 20 20"')


def test_a_section_for_a_host_without_artifacts_writes_no_drawing_and_never_passes(
    world: World, twoarm: list[dict[str, Any]]
) -> None:
    """A host that doesn't offer ``artifacts`` would refuse a drawing the result doesn't list. The provider writes
    nothing, keeps the section's measurements, and says why its coverage is unknown."""
    request = {
        "operation": "section",
        "geometry": twoarm,
        "parts": [BASE],
        "plane": {"origin": [0, 0, 10], "normal": [0, 0, 1]},
        "svg": str(world.out_path("section.svg")),
    }
    result = world.inspect(request, tuple(each for each in FEATURES if each != "artifacts"))
    assert result.result["output"]["values"] == {
        "area_mm2": pytest.approx(371.72566611769184, abs=1e-6),
        "perimeter_mm": pytest.approx(98.84955592153875, abs=1e-6),
    }
    assert result.result["coverage"] == {
        "status": "unknown",
        "reason": "the section drawing was not written: the host did not negotiate the artifacts feature",
    }
    assert result.result["artifacts"] == []
    assert not Path(request["svg"]).exists()
    assert sorted(path.name for path in world.out().iterdir()) == []


def test_a_section_drawing_outside_the_out_dir_is_refused_and_never_written(
    world: World, twoarm: list[dict[str, Any]]
) -> None:
    outside = world.base / "elsewhere.svg"
    request = {
        "operation": "section",
        "geometry": twoarm,
        "plane": {"origin": [0, 0, 10], "normal": [0, 0, 1]},
        "svg": str(outside),
    }
    assert _refused(world.inspect(request), "section") == {
        "code": "kernel.query_invalid",
        "message": "the section drawing's path is not under outDir",
    }
    assert not outside.exists()


def test_a_plane_that_misses_the_parts_gives_no_area(world: World, twoarm: list[dict[str, Any]]) -> None:
    values = world.values(
        {"operation": "section", "geometry": twoarm, "plane": {"origin": [0, 0, 60], "normal": [0, 0, 1]}}
    )
    assert values == {"area_mm2": 0.0, "perimeter_mm": 0.0}


def test_interference_gives_the_overlap_volume_of_each_pair(world: World) -> None:
    cube = world.part("TST-0001", box((0, 0, 0), (10, 10, 10)))
    sunk = IDENTITY.copy()
    sunk[11] = 9.99  # a 0.01 mm sliver: 10 x 10 x 0.01 mm3
    touching = IDENTITY.copy()
    touching[11] = 10.0
    apart = IDENTITY.copy()
    apart[3] = 40.0
    occurrences = [
        {"occurrence": "one", "pn": "TST-0001", "placement": IDENTITY},
        {"occurrence": "two", "pn": "TST-0001", "placement": sunk},
        {"occurrence": "three", "pn": "TST-0001", "placement": apart},
        {"occurrence": "four", "pn": "TST-0001", "placement": touching},
    ]
    every = world.values({"operation": "interference", "geometry": [cube], "occurrences": occurrences})
    assert [(each["a"], each["b"]) for each in every["pairs"]] == [("one", "two"), ("two", "four")]
    assert every["pairs"][0]["overlap_mm3"] == pytest.approx(1.0, abs=1e-9)
    assert [each["volume_mm3"] for each in every["pairs"][0]["components"]] == pytest.approx([1.0], abs=1e-9)
    named = world.values(
        {
            "operation": "interference",
            "geometry": [cube],
            "occurrences": occurrences,
            "pairs": [{"a": "one", "b": "three"}, {"a": "one", "b": "four"}],
        }
    )
    assert named["pairs"] == [
        {"a": "one", "b": "three", "overlap_mm3": 0.0, "components": []},
        {"a": "one", "b": "four", "overlap_mm3": 0.0, "components": []},
    ]


def test_an_interference_of_half_a_block_gives_its_volume(world: World) -> None:
    cube = world.part("TST-0001", box((0, 0, 0), (10, 10, 10)))
    half = IDENTITY.copy()
    half[3] = 5.0
    values = world.values(
        {
            "operation": "interference",
            "geometry": [cube],
            "occurrences": [
                {"occurrence": "a", "pn": "TST-0001", "placement": IDENTITY},
                {"occurrence": "b", "pn": "TST-0001", "placement": half},
            ],
        }
    )
    assert values["pairs"][0]["overlap_mm3"] == pytest.approx(500.0, abs=1e-9)


@pytest.mark.parametrize("named", [False, True], ids=["implicit pairs", "a listed pair"])
def test_an_interference_with_an_operand_that_holds_no_solid_is_refused_not_cleared(
    world: World, named: bool
) -> None:
    """Review r1 of PR #1440: a shell has no material to clear, so the zero-overlap row its disjoint box gave read as
    clearance. The operand is refused before the bounding-box shortcut, so no row is returned for any pair."""
    shell = world.part("TST-0001", BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), 10.0, 10.0, 10.0).Shell())
    solid = world.part("TST-0002", box((0, 0, 0), (10, 10, 10)))
    request: dict[str, Any] = {
        "operation": "interference",
        "geometry": [shell, solid],
        "occurrences": [
            {"occurrence": "shell", "pn": "TST-0001", "placement": IDENTITY},
            {"occurrence": "solid", "pn": "TST-0002", "placement": at(40, 0, 0)},
        ],
    }
    if named:
        request["pairs"] = [{"a": "shell", "b": "solid"}]

    assert _refused(world.inspect(request), "interference") == {
        "code": "kernel.input_unreadable",
        "message": "the STEP of TST-0001 holds no solid, so shell has no material to clear or overlap",
    }


def test_an_operand_with_no_solid_through_the_real_host_gives_the_build_no_row_to_credit(
    world: World,
) -> None:
    """Review r1 of PR #1440, through the real host and the build's reading of the reply
    (``benchhand_core.kernel.interference_stage.interference_of``): the refusal leaves no output, so the build reads
    every pair ``interference.not_run``, never a pass."""
    shell = world.part("TST-0001", BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0), 10.0, 10.0, 10.0).Shell())
    solid = world.part("TST-0002", box((0, 0, 0), (10, 10, 10)))
    request = {
        "operation": "interference",
        "geometry": [shell, solid],
        "occurrences": [
            {"occurrence": "shell", "pn": "TST-0001", "placement": IDENTITY},
            {"occurrence": "solid", "pn": "TST-0002", "placement": at(40, 0, 0)},
        ],
        "pairs": [{"a": "shell", "b": "solid"}],
    }
    out = world.out_path("interference").parent
    world.runs += 1
    manifest = load_manifest(MANIFESTS / f"kernel-{SUITE}.toml")
    connection = start_provider(manifest, [sys.executable, "-m", "benchhand_kernel"], project_root=world.base)
    assert not isinstance(connection, ProviderFailure), connection
    try:
        params = {"projectRoot": str(world.base), "outDir": str(out), "input": request}
        outcome = call_hook([connection], HookRequest("kernel", "inspect", params)).result(timeout=300)
    finally:
        connection.close()

    reply = interference_of(f"kernel-{SUITE}", outcome)

    assert reply.output is None
    assert reply.finding is not None
    assert reply.finding.code == "kernel.input_unreadable"


def at(x: float, y: float, z: float) -> list[float]:
    """A placement that moves by (x, y, z) and does not rotate."""
    moved = IDENTITY.copy()
    moved[3], moved[7], moved[11] = x, y, z
    return moved


def _compound(*shapes: Any) -> Any:
    return measure.compound(list(shapes))


def _interfere(
    world: World, parts: list[dict[str, Any]], occurrences: list[dict[str, Any]], named: bool = False
) -> list[Any]:
    """The pairs of an interference: those that overlap, or every pair of the two occurrences when ``named``."""
    request: dict[str, Any] = {"operation": "interference", "geometry": parts, "occurrences": occurrences}
    if named:
        request["pairs"] = [{"a": occurrences[0]["occurrence"], "b": occurrences[1]["occurrence"]}]
    return world.values(request)["pairs"]


def test_a_pair_that_overlaps_in_two_places_gives_two_components_with_their_world_bounds(
    world: World,
) -> None:
    """Design-v8.7 §14, M3.3b: one component per disjoint overlap, largest first, each with its volume and bounds in
    the world frame, which the placement moves them into. Guards what keeps an intended press fit apart from a
    second collision between the same two parts."""
    fork = world.part("TST-0001", _compound(box((0, 0, 0), (4, 4, 4)), box((20, 0, 0), (4, 4, 4))))
    bar = world.part("TST-0002", box((2, 1, 1), (21, 2, 2)))
    [pair] = _interfere(
        world,
        [fork, bar],
        [
            {"occurrence": "fork", "pn": "TST-0001", "placement": at(0, 0, 100)},
            {"occurrence": "bar", "pn": "TST-0002", "placement": at(0, 0, 100)},
        ],
    )
    assert pair["overlap_mm3"] == pytest.approx(20.0, abs=1e-9)
    assert [each["volume_mm3"] for each in pair["components"]] == pytest.approx([12.0, 8.0], abs=1e-9)
    first, second = pair["components"]
    assert first["bbox"]["min"] == pytest.approx([20, 1, 101], abs=1e-9)
    assert first["bbox"]["max"] == pytest.approx([23, 3, 103], abs=1e-9)
    assert second["bbox"]["min"] == pytest.approx([2, 1, 101], abs=1e-9)
    assert second["bbox"]["max"] == pytest.approx([4, 3, 103], abs=1e-9)


def test_a_pair_with_more_components_than_a_result_lists_is_refused_not_cut(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cut list of components could hide an unintended one, so the pair is refused whole (fail closed)."""
    fork = world.part("TST-0001", _compound(box((0, 0, 0), (4, 4, 4)), box((20, 0, 0), (4, 4, 4))))
    bar = world.part("TST-0002", box((2, 1, 1), (21, 2, 2)))
    monkeypatch.setattr(inspection, "MAX_COMPONENTS", 1)
    request = inspection.KernelInterferenceInput.model_validate(
        {
            "operation": "interference",
            "geometry": [fork, bar],
            "occurrences": [
                {"occurrence": "fork", "pn": "TST-0001", "placement": IDENTITY},
                {"occurrence": "bar", "pn": "TST-0002", "placement": IDENTITY},
            ],
        }
    )
    with pytest.raises(inspection.Refusal) as refused:
        inspection.op_interference(request, world.work)
    assert (refused.value.code, refused.value.message) == (
        "kernel.query_invalid",
        "fork and bar overlap in 2 components, more than the 1 a pair lists",
    )


def test_a_subassembly_placed_twice_gives_no_duplicate_name_refusal(world: World) -> None:
    """Each occurrence of a subassembly placed twice has its own instance path, so no two share a name (design-v8.7
    §2). Before M3.3b the provider took only an occurrence id, which both copies would have shared."""
    ring = world.part("TST-0001", box((0, 0, 0), (10, 10, 10)))
    base = world.part("TST-0002", box((0, 0, 0), (40, 10, 10)))
    occurrences = [
        {"occurrence": "arm-l/ring", "pn": "TST-0001", "placement": at(-5, 0, 0)},
        {"occurrence": "arm-r/ring", "pn": "TST-0001", "placement": at(35, 0, 0)},
        {"occurrence": "base", "pn": "TST-0002", "placement": IDENTITY},
    ]
    pairs = _interfere(world, [ring, base], occurrences)
    assert [(each["a"], each["b"], each["overlap_mm3"]) for each in pairs] == [
        ("arm-l/ring", "base", pytest.approx(500.0)),
        ("arm-r/ring", "base", pytest.approx(500.0)),
    ]
    assert [each["bbox"] for each in pairs[1]["components"]] == [{"min": [35, 0, 0], "max": [40, 10, 10]}]
    twice = [*occurrences, {"occurrence": "arm-l/ring", "pn": "TST-0001", "placement": IDENTITY}]
    request = {"operation": "interference", "geometry": [ring, base], "occurrences": twice}
    assert _refused(world.inspect(request), "interference") == {
        "code": "kernel.query_invalid",
        "message": "the occurrences name an occurrence twice",
    }


def test_a_solid_inside_another_overlaps_by_all_its_volume_and_one_in_a_void_does_not(world: World) -> None:
    """Ports the reference's embedded and void cases (reference/skills/cad-motion/tests/test_motion.py:774-800,
    C-02): a mesh distance would say a buried pin is 1 mm clear of a face, but the exact Boolean says it is inside."""
    block = box((0, 0, 0), (20, 20, 20))
    hollow = BRepAlgoAPI_Cut(block, box((5, 5, 5), (10, 10, 10))).Shape()
    pin = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -3), gp_Dir(0, 0, 1)), 1.0, 6.0).Shape()
    parts = [world.part("TST-0001", block), world.part("TST-0002", hollow), world.part("TST-0003", pin)]
    embedded, void = (
        _interfere(
            world,
            parts,
            [
                {"occurrence": "block", "pn": block_pn, "placement": IDENTITY},
                {"occurrence": "pin", "pn": "TST-0003", "placement": at(*where)},
            ],
            named=True,
        )[0]
        for block_pn, where in (("TST-0001", (3, 10, 10)), ("TST-0002", (10, 10, 10)))
    )
    assert embedded["overlap_mm3"] == pytest.approx(6 * math.pi, abs=1e-3)  # the whole r 1 x 6 pin
    assert [each["bbox"]["min"] for each in embedded["components"]] == [pytest.approx([2, 9, 7], abs=1e-6)]
    assert [each["bbox"]["max"] for each in embedded["components"]] == [pytest.approx([4, 11, 13], abs=1e-6)]
    assert void["overlap_mm3"] == 0.0
    assert void["components"] == []


@pytest.mark.parametrize("container_is_compound", [False, True], ids=["solid", "compound"])
def test_a_cube_nested_in_a_container_gives_one_component_of_its_whole_volume(
    world: World, container_is_compound: bool
) -> None:
    """Ports the reference's nest/solid and nest/compound cases: a 2 mm cube at 4..6 in a 10 mm container, no faces
    touching, with the container a solid or a compound that also holds a box far away (C-02)."""
    container = box((0, 0, 0), (10, 10, 10))
    if container_is_compound:
        container = _compound(container, box((20, 0, 0), (1, 1, 1)))
    parts = [world.part("TST-0301", container), world.part("TST-0302", box((0, 0, 0), (2, 2, 2)))]
    [pair] = _interfere(
        world,
        parts,
        [
            {"occurrence": "container", "pn": "TST-0301", "placement": IDENTITY},
            {"occurrence": "cube", "pn": "TST-0302", "placement": at(4, 4, 4)},
        ],
    )
    assert pair["overlap_mm3"] == pytest.approx(8.0, abs=1e-9)
    assert [each["bbox"] for each in pair["components"]] == [
        {"min": pytest.approx([4, 4, 4], abs=1e-9), "max": pytest.approx([6, 6, 6], abs=1e-9)}
    ]


def test_only_pairs_whose_boxes_meet_are_ranked_and_the_rows_keep_the_request_order(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An assembly whose bounding boxes are all apart gives no row and asks the collision model for no mesh
    distance, so the implicit pairs of a large clear assembly are never held or ranked (M3.19). Where pairs meet, the
    nested cube (mesh distance 2 mm) is listed before the crossing blocks (0 mm), as the request orders them."""
    from benchhand_kernel import collision

    asked: list[Any] = []
    measured = collision.CollisionModel.mesh_distance
    monkeypatch.setattr(
        collision.CollisionModel,
        "mesh_distance",
        lambda self, *ends: asked.append(ends) or measured(self, *ends),
    )
    parts = [
        world.part("TST-0301", box((0, 0, 0), (10, 10, 10))),
        world.part("TST-0302", box((0, 0, 0), (2, 2, 2))),
    ]

    def interfere(occurrences: list[tuple[str, str, list[float]]]) -> list[tuple[str, str, float]]:
        request = inspection.KernelInterferenceInput.model_validate(
            {
                "operation": "interference",
                "geometry": parts,
                "occurrences": [{"occurrence": o, "pn": pn, "placement": p} for o, pn, p in occurrences],
            }
        )
        rows = inspection.op_interference(request, world.work).values["pairs"]
        return [(each["a"], each["b"], round(each["overlap_mm3"], 6)) for each in rows]

    clear = interfere([(f"c{n}", "TST-0302", at(10.0 * n, 0, 0)) for n in range(6)])
    assert (clear, asked) == ([], [])

    found = interfere(
        [
            ("nest", "TST-0301", IDENTITY),
            ("inner", "TST-0302", at(4, 4, 4)),
            ("a", "TST-0302", at(50, 0, 0)),
            ("b", "TST-0302", at(51, 0, 0)),
            ("far", "TST-0302", at(200, 0, 0)),
        ]
    )
    assert found == [("nest", "inner", 8.0), ("a", "b", 4.0)]
    assert len(asked) == (2 if collision.AVAILABLE else 0)


@pytest.mark.skipif(sweep.AVAILABLE, reason="this environment holds python-fcl and pin")
def test_a_joint_sweep_is_refused_where_the_environment_lacks_python_fcl_and_pin(world: World) -> None:
    """The cadquery lock holds neither library, so the sweep can't be answered there (design-v8.7 §13, Libraries):
    one finding, and no result that reads as a pass."""
    cube = world.part("TST-0001", box((0, 0, 0), (10, 10, 10)))
    request = {
        "operation": "joint_sweep",
        "geometry": [cube],
        "occurrences": [
            {"occurrence": "a", "pn": "TST-0001", "placement": IDENTITY},
            {"occurrence": "b", "pn": "TST-0001", "placement": IDENTITY},
        ],
        "joints": [
            {
                "joint": "j-001",
                "type": "revolute",
                "parent": "a",
                "child": "b",
                "axis": [1, 0, 0],
                "origin": [0, 0, 0],
                "nominal": 0,
                "range": [-10, 10],
            }
        ],
    }

    output = world.inspect(request).result["output"]

    assert output["operation"] == "joint_sweep"
    assert output["invalid"] == {"code": "kernel.query_invalid", "message": inspection.NO_SWEEP}


def test_the_provider_lists_sweep_reuse_only_where_its_environment_can_sweep(world: World) -> None:
    """``sweep-reuse`` says ``joint_sweep`` honours ``sweep`` and gives each side's ``moving``, ``engaged`` and
    ``envelope`` (provider protocol 2.38.0): the build123d environment lists it, the cadquery one, which sweeps
    nothing, doesn't."""
    with provider(world.base, world.base / "tmp", (*FEATURES, "sweep-reuse")) as host:
        optional = host.initialized.result["features"]["optional"]

    assert ("sweep-reuse" in optional) is sweep.AVAILABLE
    assert sweep.AVAILABLE is (SUITE == "build123d")


def test_an_interference_far_below_a_cubic_micron_is_reported_for_a_named_and_an_implicit_pair(
    world: World,
) -> None:
    """Two 0.01 mm cubes that overlap by 0.005 mm share 5e-7 mm3: a measured overlap, never rounded to touching."""
    speck = world.part("TST-0001", box((0, 0, 0), (0.01, 0.01, 0.01)))
    shifted = IDENTITY.copy()
    shifted[3] = 0.005
    request = {
        "operation": "interference",
        "geometry": [speck],
        "occurrences": [
            {"occurrence": "a", "pn": "TST-0001", "placement": IDENTITY},
            {"occurrence": "b", "pn": "TST-0001", "placement": shifted},
        ],
    }
    implicit = world.values(request)["pairs"]
    named = world.values({**request, "pairs": [{"a": "a", "b": "b"}]})["pairs"]
    for pairs in (implicit, named):
        assert [(each["a"], each["b"], each["overlap_mm3"]) for each in pairs] == [
            ("a", "b", pytest.approx(5e-7, abs=1e-12))
        ]


def _two_overlapping_blocks() -> Any:
    from OCP.BRep import BRep_Builder  # noqa: PLC0415
    from OCP.TopoDS import TopoDS_Compound  # noqa: PLC0415

    whole, builder = TopoDS_Compound(), BRep_Builder()
    builder.MakeCompound(whole)
    builder.Add(whole, box((0, 0, 0), (10, 10, 10)))
    builder.Add(whole, box((5, 0, 0), (10, 10, 10)))
    return whole


def _keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {key for each in value.values() for key in _keys(each)}
    if isinstance(value, list):
        return {key for each in value for key in _keys(each)}
    return set()


def test_the_strict_boolean_check_reports_a_failure_and_never_gates(
    world: World, twoarm: list[dict[str, Any]]
) -> None:
    bad = world.part("TST-0009", _two_overlapping_blocks())
    result = world.inspect({"operation": "inspect", "geometry": [*twoarm, bad]})
    output = result.result["output"]
    good, _, failed = output["values"]["parts"]
    assert good["strict_boolean"] == {"status": "pass", "failures": []}
    assert failed["strict_boolean"]["status"] == "fail"
    assert failed["strict_boolean"]["failures"][0].startswith("SelfIntersect: ")
    assert set(failed) == {"pn", "valid", "solids", "faces", "bounds_mm", "strict_boolean"}
    assert set(failed["strict_boolean"]) == {"status", "failures"}
    assert result.result["coverage"]["status"] == "pass", (
        "a failing strict check never refuses the inspection"
    )
    assert not _keys(output) & {"verdict", "passed", "ok", "blocking", "findings"}


def test_a_part_with_no_solid_gets_its_measurements_and_a_not_applicable_reason(
    world: World, twoarm: list[dict[str, Any]]
) -> None:
    sheet = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 0, 10, 0, 10).Face()
    result = world.inspect({"operation": "inspect", "geometry": [twoarm[0], world.part("TST-0008", sheet)]})
    part = result.result["output"]["values"]["parts"][1]
    assert (part["solids"], part["faces"]) == (0, 1)
    assert part["strict_boolean"] == {"status": "not_run", "failures": []}
    assert part["bounds_mm"]["max"] == pytest.approx([10.0, 10.0, 0.0], abs=1e-6)
    assert result.result["coverage"] == {
        "status": "pass",
        "reason": "the strict Boolean check is not applicable to TST-0008: no solid to check",
    }


THREADED = CHECKOUT / "providers" / "kernel" / "tests" / "fixtures" / "threaded-fdm-bd"


def test_an_inspect_that_asks_for_no_strict_boolean_check_never_runs_it_and_says_so(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The FDM process checks and the plate layout read only the bounds, and the strict check takes many minutes on
    a modelled thread (bead bhn-zoiar): a request with ``strict_boolean`` false gets each part's bounds and counts,
    and a check that is ``not_run``, never a pass, with the reason in the coverage."""
    tapped = world.snapshot / "TAP-0002.step"
    tapped.write_bytes((THREADED / "TAP-0002.step").read_bytes())
    geometry = [world.entry("TAP-0002", tapped)]
    asked = {"operation": "inspect", "geometry": geometry, "strict_boolean": False}
    result = world.inspect(asked)
    (part,) = result.result["output"]["values"]["parts"]
    assert part["strict_boolean"] == {"status": "not_run", "failures": []}
    assert (part["valid"], part["solids"], part["faces"]) == (True, 1, 49)
    assert part["bounds_mm"]["min"] == pytest.approx([-15.0, -15.0, 0.0], abs=1e-6)
    assert part["bounds_mm"]["max"] == pytest.approx([15.0, 15.0, 72.0], abs=1e-6)
    assert result.result["coverage"] == {
        "status": "pass",
        "reason": "the strict Boolean check was not run: the request didn't ask for it",
    }
    runs: list[Any] = []
    monkeypatch.setattr(measure, "strict_boolean", lambda shape, solids: runs.append(shape))
    inspection.op_inspect(inspection.KernelInspectPartsInput.model_validate(asked), world.work)
    assert runs == []


WALL = "TST-0020"
FIN = "TST-0021"
OPEN_BOX = "TST-0022"
SHEET = "TST-0023"
WASHER = "TST-0024"
GAP = "TST-0025"
FOIL = "TST-0026"
PAIR = "TST-0027"
MIXED = "TST-0028"


def hollow_box() -> Any:
    """A 30 mm cube with a closed cavity that leaves every wall 2.4 mm thick."""
    return BRepAlgoAPI_Cut(box((0, 0, 0), (30, 30, 30)), box((2.4, 2.4, 2.4), (25.2, 25.2, 25.2))).Shape()


def finned_plate() -> Any:
    """A 20 x 20 x 5 plate with a 10 x 10 fin 0.3 mm thick standing on it at y 9.85 to 10.15."""
    return BRepAlgoAPI_Fuse(box((0, 0, 0), (20, 20, 5)), box((5, 9.85, 5), (10, 0.3, 10))).Shape()


def open_box() -> Any:
    """The five faces of a 10 mm cube with the top left off: a shell with no solid, whose floor has no face above."""
    cube = box((0, 0, 0), (10, 10, 10))
    faces = [face for i in range(measure.count_faces(cube)) if (face := measure.face_at(cube, i)) is not None]
    top = max(faces, key=lambda face: measure.bounds_of(face)[0][2])
    return measure.compound([face for face in faces if not face.IsSame(top)])


def walls(world: World, shapes: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The wall rows of ``shapes`` by part number, from one request."""
    geometry = [world.part(pn, shape) for pn, shape in shapes.items()]
    values = world.values({"operation": "wall_thickness", "geometry": geometry})
    return {row["pn"]: row for row in values["parts"]}


def washer() -> Any:
    """A washer 0.3 mm thick, outer radius 20 and inner radius 19: no point of a 5 by 5 grid over an annular face's
    40 mm square lies on the 1 mm ring."""
    outer = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 20.0, 0.3).Shape()
    inner = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -1), gp_Dir(0, 0, 1)), 19.0, 2.3).Shape()
    return BRepAlgoAPI_Cut(outer, inner).Shape()


def facing_sheets(z: float = 0.0) -> Any:
    """Two loose 10 mm square faces 1 mm apart from height ``z``, the lower facing down and the upper up: a ray inward
    from each meets the other where its normal points along the ray, as if it left material, across an air gap."""
    lower, upper = (
        BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, height), gp_Dir(0, 0, 1)), 0, 10, 0, 10).Face()
        for height in (z, z + 1)
    )
    return measure.compound([lower.Reversed(), upper])


def test_a_washer_s_0_3_mm_faces_are_sampled_and_its_1_mm_ring_is_not_the_minimum(world: World) -> None:
    row = walls(world, {WASHER: washer()})[WASHER]
    assert row["status"] == "sampled"
    assert row["sampled_min_mm"] == pytest.approx(0.3, abs=0.01)


def test_an_air_gap_between_loose_faces_is_no_wall(world: World) -> None:
    found = walls(world, {GAP: facing_sheets()})
    assert found[GAP] == {"pn": GAP, "status": "indeterminate", "samples": 0, "coverage": 0.0}


def test_a_wall_thinner_than_the_first_ray_start_is_still_measured(world: World) -> None:
    row = walls(world, {FOIL: box((0, 0, 0), (10, 10, 5e-5))})[FOIL]
    assert row["status"] == "sampled"
    assert row["sampled_min_mm"] == pytest.approx(5e-5, abs=1e-6)


def _micro_cavity_slab() -> Any:
    """A 10 x 10 x 6e-5 mm closed slab with a sealed cavity from z 4e-6 to 8e-6 mm, 0.4 of the way up at its centre."""
    return BRepAlgoAPI_Cut(box((0, 0, 0), (10, 10, 6e-5)), box((2, 2, 4e-6), (6, 6, 4e-6))).Shape()


def _bottom_ray_length(slab: Any) -> float | None:
    """The length ``measure._ray_length`` credits to the ray inward from the centre of the slab's bottom face."""
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector

    caster = IntCurvesFace_ShapeIntersector()
    caster.Load(slab, 1e-6)
    return measure._ray_length(caster, BRepClass3d_SolidClassifier(slab), (5.0, 5.0, 0.0), (0.0, 0.0, -1.0))


def test_a_ray_start_is_never_taken_across_a_cavity_into_the_material_beyond(world: World) -> None:
    slab = _micro_cavity_slab()
    length = _bottom_ray_length(slab)
    assert length is None or length == pytest.approx(4e-6, abs=1e-7), (
        "the first exit is at 4e-6, not the roof's 6e-5"
    )
    row = walls(world, {FOIL: slab})[FOIL]
    assert row["sampled_min_mm"] == pytest.approx(4e-6, abs=1e-7)


def test_each_solid_of_a_disjoint_compound_is_measured_against_its_own_boundary(world: World) -> None:
    pair = measure.compound([box((0, 0, 0), (10, 10, 2)), box((0, 0, 3), (10, 10, 5))])
    mixed = measure.compound([box((0, 0, 0), (10, 10, 2)), facing_sheets(5)])
    found = walls(world, {PAIR: pair, MIXED: mixed})
    assert (found[PAIR]["status"], found[PAIR]["coverage"]) == ("sampled", 1.0)
    assert found[PAIR]["sampled_min_mm"] == pytest.approx(2.0, abs=1e-6)
    assert found[MIXED]["status"] == "indeterminate", "a loose face beside a solid is unsupported"
    assert found[MIXED]["sampled_min_mm"] == pytest.approx(2.0, abs=1e-6), (
        "the solid's own wall is still shown"
    )


def test_the_sampled_minimum_of_a_2_4_mm_box_is_within_0_05_mm_of_its_wall(world: World) -> None:
    row = walls(world, {WALL: hollow_box()})[WALL]
    assert row["status"] == "sampled"
    assert row["sampled_min_mm"] == pytest.approx(2.4, abs=0.05)
    assert (row["samples"], row["coverage"]) == (300, 1.0)


def test_a_0_3_mm_fin_is_found_and_located(world: World) -> None:
    row = walls(world, {FIN: finned_plate()})[FIN]
    assert row["status"] == "sampled"
    assert row["sampled_min_mm"] == pytest.approx(0.3, abs=0.05)
    x, y, z = row["at"]
    assert (5 <= x <= 15, 9.85 - 1e-6 <= y <= 10.15 + 1e-6, 5 <= z <= 15) == (True, True, True), (
        "the minimum is on a face of the fin"
    )


def test_a_shape_with_no_opposite_face_to_hit_gives_indeterminate_and_never_a_pass(world: World) -> None:
    sheet = BRepBuilderAPI_MakeFace(gp_Pln(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 0, 10, 0, 10).Face()
    found = walls(world, {OPEN_BOX: open_box(), SHEET: sheet})
    for pn in (OPEN_BOX, SHEET):
        assert found[pn] == {"pn": pn, "status": "indeterminate", "samples": 0, "coverage": 0.0}, (
            "a face of no closed solid casts no ray and leaves no minimum"
        )
    result = world.inspect({"operation": "wall_thickness", "geometry": [world.part(SHEET, sheet)]}).result
    assert result["coverage"]["status"] == "unknown"
    assert SHEET in result["coverage"]["reason"]


def test_no_wall_result_has_a_status_other_than_sampled_or_indeterminate(world: World) -> None:
    found = walls(world, {WALL: hollow_box(), FIN: finned_plate(), OPEN_BOX: open_box()})
    assert {row["status"] for row in found.values()} == {"sampled", "indeterminate"}
    only_sampled = world.inspect(
        {"operation": "wall_thickness", "geometry": [world.part(WALL, hollow_box())]}
    ).result
    assert only_sampled["coverage"]["status"] == "pass"


@pytest.mark.parametrize(
    ("hits", "samples", "status"),
    [(95, 100, "sampled"), (94, 100, "indeterminate"), (0, 0, "indeterminate"), (125, 125, "sampled")],
)
def test_a_wall_sample_is_read_only_when_95_percent_of_its_rays_hit(
    hits: int, samples: int, status: str
) -> None:
    assert measure.wall_status(hits, samples) == status


@pytest.mark.parametrize(("loose", "unsampled"), [(1, 0), (0, 1)])
def test_a_face_missing_from_the_sample_makes_it_indeterminate_whatever_its_coverage(
    loose: int, unsampled: int
) -> None:
    wall = measure.Wall(100, 100, 2.4, (0.0, 0.0, 0.0), loose_faces=loose, unsampled_faces=unsampled)
    assert (wall.status, wall.coverage) == ("indeterminate", 1.0)
    assert wall.problem is not None


class StepFile:
    """A synthetic STEP file outside the record: a 10 mm cube, its sha256 and its path."""

    def __init__(self, folder: Path) -> None:
        self.path = folder / "study.step"
        step.write_step(box((0, 0, 0), (10, 10, 10)), "study", self.path)
        self.ref = {"path": str(self.path), "sha256": hashlib.sha256(self.path.read_bytes()).hexdigest()}

    def query(self, select: dict[str, Any]) -> dict[str, Any]:
        return {"operation": "step_query", "step": self.ref, "select": select}


@pytest.fixture
def study(world: World) -> StepFile:
    folder = world.base / "study"
    folder.mkdir()
    return StepFile(folder)


def test_a_step_query_gives_the_files_faces(world: World, study: StepFile) -> None:
    assert world.values(study.query({"kind": "faces"})) == {"faces": 6}


def test_a_step_query_gives_the_files_bounds(world: World, study: StepFile) -> None:
    values = world.values(study.query({"kind": "bounds"}))
    assert values["bounds_mm"]["min"] == pytest.approx([0.0, 0.0, 0.0], abs=1e-6)
    assert values["bounds_mm"]["max"] == pytest.approx([10.0, 10.0, 10.0], abs=1e-6)


def test_a_step_distance_query_with_explicit_targets_returns_its_distance(
    world: World, study: StepFile
) -> None:
    between_points = world.values(
        study.query({"kind": "distance", "from": {"point": [0, 0, 0]}, "to": {"point": [3, 4, 0]}})
    )
    assert between_points == {"distance_mm": pytest.approx(5.0, abs=1e-9)}
    to_faces = sorted(
        world.values(study.query({"kind": "distance", "from": {"face": face}, "to": {"point": [5, 5, 25]}}))[
            "distance_mm"
        ]
        for face in range(6)
    )
    assert to_faces == pytest.approx([15.0, 15.811388300841896] + [15.811388300841896] * 3 + [25.0], abs=1e-9)
    face_to_face = sorted(
        world.values(study.query({"kind": "distance", "from": {"face": 0}, "to": {"face": face}}))[
            "distance_mm"
        ]
        for face in range(6)
    )
    assert face_to_face == pytest.approx([0.0, 0.0, 0.0, 0.0, 0.0, 10.0], abs=1e-9)


def _refused(result: Result, operation: str) -> dict[str, str]:
    output = result.result["output"]
    assert output["operation"] == operation
    assert set(output) == {"operation", "kernel", "invalid"}, "one finding, no value"
    assert result.result["coverage"]["status"] == "fail"
    return output["invalid"]


def test_a_malformed_query_gives_one_named_finding(world: World, study: StepFile) -> None:
    missing = _refused(
        world.inspect(study.query({"kind": "distance", "from": {"face": 6}, "to": {"face": 0}})), "step_query"
    )
    assert missing == {"code": "kernel.query_invalid", "message": "the STEP file has no face 6, it has 6"}
    zero = {"operation": "section", "geometry": [], "plane": {"origin": [0, 0, 0], "normal": [0, 0, 0]}}
    part = world.part("TST-0001", box((0, 0, 0), (1, 1, 1)))
    zero["geometry"] = [part]
    assert _refused(world.inspect(zero), "section") == {
        "code": "kernel.query_invalid",
        "message": "the plane's normal is zero",
    }
    unknown = {"operation": "mass_props", "geometry": [part], "parts": ["TST-0404"]}
    assert _refused(world.inspect(unknown), "mass_props") == {
        "code": "kernel.query_invalid",
        "message": "the request has no geometry for TST-0404",
    }
    skewed = IDENTITY.copy()
    skewed[12] = 1.0
    bad = {
        "operation": "interference",
        "geometry": [part],
        "occurrences": [
            {"occurrence": "a", "pn": "TST-0001", "placement": IDENTITY},
            {"occurrence": "b", "pn": "TST-0001", "placement": skewed},
        ],
    }
    assert _refused(world.inspect(bad), "interference") == {
        "code": "kernel.query_invalid",
        "message": "the placement of b: the last row of a placement is 0 0 0 1",
    }


class Unfinished:
    """OCCT's distance tool, stopped before it found a distance."""

    def __init__(self, *_: Any) -> None:
        pass

    def IsDone(self) -> bool:  # noqa: N802 - OCCT's name
        return False


def test_a_step_distance_occt_cannot_finish_gives_one_query_invalid(
    world: World, study: StepFile, monkeypatch: pytest.MonkeyPatch
) -> None:
    import OCP.BRepExtrema  # noqa: PLC0415

    monkeypatch.setattr(OCP.BRepExtrema, "BRepExtrema_DistShapeShape", Unfinished)
    out = world.base / "unfinished"
    out.mkdir()
    request = inspection.KernelStepQueryInput.model_validate(
        study.query({"kind": "distance", "from": {"face": 0}, "to": {"point": [5, 5, 25]}})
    )
    params = HookParamsBase.model_validate({"projectRoot": str(world.base), "outDir": str(out), "input": {}})
    ctx = Context(Request(1, out, frozenset(FEATURES), threading.Event()), lambda *_: None)
    kernel = inspection.KernelIdentity.model_validate({"name": SUITE, "version": "0"})
    result = inspection.serve_inspect(request, params, ctx, kernel)
    assert result.output["invalid"] == {
        "code": "kernel.query_invalid",
        "message": "OCCT couldn't measure the distance",
    }
    assert set(result.output) == {"operation", "kernel", "invalid"}
    assert result.coverage.status.value == "fail"


def test_a_step_that_is_not_a_regular_file_gives_its_named_finding(world: World, study: StepFile) -> None:
    folder = world.base / "a-folder.step"
    folder.mkdir()
    request = study.query({"kind": "faces"})
    request["step"] = {"path": str(folder), "sha256": study.ref["sha256"]}
    finding = _refused(world.inspect(request), "step_query")
    assert finding == {
        "code": "kernel.input_unreadable",
        "message": "the STEP file (a-folder.step) is not a regular file",
    }


def test_an_oversized_step_gives_its_named_finding(world: World, study: StepFile) -> None:
    huge = world.base / "huge.step"
    with huge.open("wb") as handle:
        handle.truncate(inspection.MAX_INPUT_BYTES + 1)  # a sparse file: no disk is used
    request = study.query({"kind": "faces"})
    request["step"] = {"path": str(huge), "sha256": "0" * 64}
    finding = _refused(world.inspect(request), "step_query")
    assert finding == {
        "code": "kernel.input_too_large",
        "message": f"the STEP file (huge.step) is over {inspection.MAX_INPUT_BYTES} bytes",
    }


def test_a_missing_step_and_a_step_that_differs_from_its_digest_give_their_named_findings(
    world: World, study: StepFile
) -> None:
    request = study.query({"kind": "faces"})
    request["step"] = {"path": str(world.base / "gone.step"), "sha256": study.ref["sha256"]}
    assert _refused(world.inspect(request), "step_query")["code"] == "kernel.input_missing"
    request["step"] = {"path": str(study.path), "sha256": "1" * 64}
    assert _refused(world.inspect(request), "step_query") == {
        "code": "kernel.geometry_mismatch",
        "message": "the STEP file (study.step) differs from its sha256",
    }


def test_a_part_whose_snapshot_file_changed_gives_a_geometry_mismatch(
    world: World, twoarm: list[dict[str, Any]]
) -> None:
    Path(twoarm[0]["step"]["path"]).write_bytes(Path(twoarm[1]["step"]["path"]).read_bytes())
    request = {"operation": "mass_props", "geometry": twoarm}
    assert world.inspect(request).result["output"]["invalid"] == {
        "code": "kernel.geometry_mismatch",
        "message": f"the STEP of {BASE} ({BASE}.step) differs from its sha256",
    }


def test_the_provider_leaves_no_scratch_in_its_out_dir(world: World, study: StepFile) -> None:
    world.values(study.query({"kind": "faces"}))
    assert sorted(path.name for path in world.out().iterdir()) == []


def test_a_step_query_reads_the_verified_bytes_and_not_the_path(
    world: World, study: StepFile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reader is given a copy under the request's scratch, never the path the request named."""
    seen: list[Path] = []
    real = step.read_shapes

    def spy(path: Path) -> Any:
        seen.append(path)
        return real(path)

    monkeypatch.setattr(step, "read_shapes", spy)
    request = inspection.KernelStepQueryInput.model_validate(study.query({"kind": "faces"}))
    out = world.base / "spy"
    with inspection.scratch(out, world.base) as work:
        inspection.op_step_query(request, work)
    assert [(path.parent.parent, path.read_bytes() if path.exists() else b"") for path in seen] == [
        (out / "scratch", b"")
    ]
    assert seen[0] != study.path


@pytest.fixture
def outside(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A folder that is not beneath the world's project root."""
    return tmp_path_factory.mktemp("outside")


def test_a_step_that_is_a_link_to_a_file_outside_the_project_is_refused_not_read(
    world: World, study: StepFile, outside: Path
) -> None:
    real = outside / "study.step"
    real.write_bytes(study.path.read_bytes())
    link = world.base / "link.step"
    link.symlink_to(real)
    request = study.query({"kind": "faces"})
    request["step"] = {"path": str(link), "sha256": study.ref["sha256"]}
    assert _refused(world.inspect(request), "step_query") == {
        "code": "kernel.input_unreadable",
        "message": "the STEP file (link.step) is, or lies behind, a symbolic link, which isn't followed",
    }


def test_a_step_behind_a_linked_folder_is_refused_not_read(
    world: World, study: StepFile, outside: Path
) -> None:
    (outside / "study.step").write_bytes(study.path.read_bytes())
    (world.base / "linked").symlink_to(outside, target_is_directory=True)
    request = study.query({"kind": "faces"})
    request["step"] = {"path": str(world.base / "linked" / "study.step"), "sha256": study.ref["sha256"]}
    assert _refused(world.inspect(request), "step_query") == {
        "code": "kernel.input_unreadable",
        "message": "the STEP file (study.step) is, or lies behind, a symbolic link, which isn't followed",
    }


def test_a_step_that_is_a_link_to_a_file_inside_the_project_is_refused_too(
    world: World, study: StepFile
) -> None:
    link = world.base / "inside.step"
    link.symlink_to(study.path)
    request = study.query({"kind": "faces"})
    request["step"] = {"path": str(link), "sha256": study.ref["sha256"]}
    assert _refused(world.inspect(request), "step_query")["message"] == (
        "the STEP file (inside.step) is, or lies behind, a symbolic link, which isn't followed"
    )


def test_a_step_outside_the_project_is_refused_not_read(world: World, study: StepFile, outside: Path) -> None:
    (outside / "study.step").write_bytes(study.path.read_bytes())
    request = study.query({"kind": "faces"})
    request["step"] = {"path": str(outside / "study.step"), "sha256": study.ref["sha256"]}
    assert _refused(world.inspect(request), "step_query") == {
        "code": "kernel.input_unreadable",
        "message": "the STEP file (study.step) isn't beneath the project root",
    }


def test_a_step_that_steps_up_out_of_the_project_is_refused_not_read(
    world: World, study: StepFile, outside: Path
) -> None:
    (outside / "study.step").write_bytes(study.path.read_bytes())
    up = Path(world.base, "..", outside.name, "study.step")
    request = study.query({"kind": "faces"})
    request["step"] = {"path": str(up), "sha256": study.ref["sha256"]}
    assert _refused(world.inspect(request), "step_query")["message"] == (
        "the STEP file (study.step) isn't beneath the project root"
    )


def _serve_step_query(world: World, study: StepFile, out: Path) -> Any:
    request = inspection.KernelStepQueryInput.model_validate(study.query({"kind": "faces"}))
    params = HookParamsBase.model_validate({"projectRoot": str(world.base), "outDir": str(out), "input": {}})
    ctx = Context(Request(1, out, frozenset(FEATURES), threading.Event()), lambda *_: None)
    kernel = inspection.KernelIdentity.model_validate({"name": SUITE, "version": "0"})
    return inspection.serve_inspect(request, params, ctx, kernel)


def test_an_out_dir_outside_the_project_gets_no_scratch_folder(
    world: World, study: StepFile, outside: Path
) -> None:
    result = _serve_step_query(world, study, outside)
    assert result.output is not None
    assert result.output["invalid"] == {
        "code": "kernel.input_unreadable",
        "message": "outDir isn't beneath the project root",
    }
    assert list(outside.iterdir()) == []


def test_a_scratch_folder_that_is_a_link_out_of_the_project_is_refused_and_leaves_the_target_empty(
    world: World, study: StepFile, outside: Path
) -> None:
    out = world.base / "linked-scratch"
    out.mkdir()
    (out / "scratch").symlink_to(outside, target_is_directory=True)
    result = _serve_step_query(world, study, out)
    assert result.output is not None
    assert result.output["invalid"] == {
        "code": "kernel.input_unreadable",
        "message": "outDir/scratch is a symbolic link, which isn't followed",
    }
    assert list(outside.iterdir()) == []


def test_an_out_dir_that_steps_up_with_dots_is_refused_and_makes_nothing_beside_the_project(
    world: World, study: StepFile
) -> None:
    """The path resolves to a folder in the project, but its missing first name would be made where the project isn't."""
    out = world.base.parent / "made-by-dots" / ".." / world.base.name / "out"
    result = _serve_step_query(world, study, out)
    assert result.output is not None
    assert result.output["invalid"] == {
        "code": "kernel.input_unreadable",
        "message": "outDir steps up with '..', which isn't followed",
    }
    assert not (world.base.parent / "made-by-dots").exists()
