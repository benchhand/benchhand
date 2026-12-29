# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's named features (design-v8.7 §2 Features, §3 Build tree; bead bhn-ni4ib.29), driven over the protocol
against the real provider and the real kernel: the worker calls ``drawing_features(params, shape)`` on the shape
``build`` returned and writes the part's ``features.json``, which meshing (M3.15) and part sheets (M4.11) read.

Ported, as behaviour, from the prototype's ``test_drawing_features.py``:
``test_hook_results_are_captured_in_both_kernels_and_absent_without_a_hook`` and
``test_a_hook_returning_a_kernel_object_fails_the_part``. The result's own rules, kernel-free, are
``tests/unit/test_features.py``'s. These tests build a part through a provider each, a few seconds apiece, so they
run in the kernel suites (``provider-conformance``), not on a pull request."""

from __future__ import annotations

import json
import math
import os
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _builds import part
from benchhand_contracts.models.store.features_schema import FeaturesDocument
from benchhand_kernel import adapters, measure, step
from provider_driver import Result, provider
from repo_support import CHECKOUT

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)

FIXTURES = CHECKOUT / "tests" / "fixtures"
LAMP_LINK = FIXTURES / "lamp-link" / "parts" / "LMP-0002" / "model.py"
FEA_BEAM = FIXTURES / "fea-beam" / "parts" / "BEAM-0001"
SOLVER_FIXTURES = FIXTURES.parent.parent / "providers" / "solver-calculix" / "tests" / "fixtures"
LAMP_HEAD = FIXTURES / "lamp-fdm" / "parts" / "LMP-0004"

BEAM = {
    "cadquery": (
        "import cadquery as cq\n\nPARAMS = {}\n\n\ndef build(params):\n"
        "    return cq.Workplane('XY').box(100, 10, 10, centered=(False, True, True)).val()\n\n\n"
        "def ends(shape):\n    box = shape.BoundingBox()\n    return box.xmin, box.xmax\n"
    ),
    "build123d": (
        "import build123d as bd\n\nPARAMS = {}\n\n\ndef build(params):\n"
        "    return bd.Box(100, 10, 10, align=(bd.Align.MIN, bd.Align.CENTER, bd.Align.CENTER))\n\n\n"
        "def ends(shape):\n    box = shape.bounding_box()\n    return box.min.X, box.max.X\n"
    ),
}[SUITE]
"""A 100 by 10 by 10 mm beam along x from 0, centred on y and z, and its two end planes read from the shape."""

END_FACES = (
    "\n\ndef drawing_features(params, shape):\n"
    "    low, high = ends(shape)\n"
    "    def face(x, nx):\n"
    "        return {'support_type': 'plane', 'point_mm': (x, 0, 0), 'normal': [nx, 0, 0]}\n"
    "    return {\n"
    "        'fixed_end': {'kind': 'plane_face', 'frame': 'assembly_zero', 'patches': [face(low, -1)]},\n"
    "        'load_end': {'kind': 'plane_face', 'frame': 'assembly_zero', 'patches': [face(high, 1)],\n"
    "                     'relations': {'parallel_to': ['fixed_end']}},\n"
    "    }\n"
)
"""The hook the fea-beam fixture of M3.13 declares, written against the shape it is given: the beam's two end faces,
``fixed_end`` at x = 0 and ``load_end`` at x = 100."""


def features_request(request: dict[str, Any]) -> dict[str, Any]:
    """``request`` with the features file the host makes beside the part's other files."""
    request["outputs"]["features"] = str(Path(request["outputs"]["record"]).with_name("features.json"))
    return request


def run(
    tmp_path: Path, source: str, pn: str = "TST-0001", wanted: bool = True, name: str = "run", **fields: Any
) -> tuple[Path, Result]:
    """Build ``source`` as part ``pn``, with ``fields``, such as its ``parameters``, in its request."""
    base = tmp_path / name
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True, exist_ok=True)
    with provider(project, scratch) as host:
        request = {**part(project, out, pn, source), **fields}
        result = host.build(out, [features_request(request) if wanted else request])
    return out, result


def roles(built: Result) -> list[str]:
    return [each["role"] for each in built.result["artifacts"]]


def test_the_hook_s_features_are_written_in_the_step_s_coordinates_with_their_source(tmp_path: Path) -> None:
    out, built = run(tmp_path, BEAM + END_FACES)

    assert [(each["pn"], each["status"]) for each in built.parts] == [("TST-0001", "pass")]
    assert roles(built) == ["step", "glb", "features", "part-build"]
    written = json.loads((out / "parts/TST-0001/features.json").read_text(encoding="utf-8"))
    assert written == {
        "format": "benchhand.features/1",
        "parts": {
            "TST-0001": {
                "features": {
                    "fixed_end": {
                        "kind": "plane_face",
                        "source": "drawing_features",
                        "locator": {
                            "patches": [
                                {
                                    "support_type": "plane",
                                    "point_mm": [0.0, 0.0, 0.0],
                                    "normal": [-1.0, 0.0, 0.0],
                                }
                            ]
                        },
                    },
                    "load_end": {
                        "kind": "plane_face",
                        "source": "drawing_features",
                        "locator": {
                            "patches": [
                                {
                                    "support_type": "plane",
                                    "point_mm": [100.0, 0.0, 0.0],
                                    "normal": [1.0, 0.0, 0.0],
                                }
                            ]
                        },
                        "relations": {"parallel_to": ["fixed_end"]},
                    },
                }
            }
        },
    }
    FeaturesDocument.model_validate(written)


def test_a_model_without_the_hook_gets_a_valid_document_with_no_feature(tmp_path: Path) -> None:
    out, built = run(tmp_path, BEAM)

    assert built.parts[0]["status"] == "pass"
    assert roles(built) == ["step", "glb", "features", "part-build"]
    written = (out / "parts/TST-0001/features.json").read_bytes()
    assert written == b'{"format":"benchhand.features/1","parts":{"TST-0001":{"features":{}}}}\n'
    FeaturesDocument.model_validate_json(written)


def test_a_request_with_no_features_file_never_calls_the_hook(tmp_path: Path) -> None:
    raising = BEAM + "\n\ndef drawing_features(params, shape):\n    raise RuntimeError('the hook ran')\n"

    out, built = run(tmp_path, raising, wanted=False)

    assert built.parts[0]["status"] == "pass"
    assert roles(built) == ["step", "glb", "part-build"]
    assert not (out / "parts/TST-0001/features.json").exists()


BAD = [
    (
        END_FACES.replace("[nx, 0, 0]", "[nx * 2, 0, 0]"),
        "drawing_features result at fixed_end.patches.0.normal: it isn't a unit vector, its length is 2",
    ),
    (
        END_FACES.replace("(x, 0, 0)", "shape.Center() if hasattr(shape, 'Center') else shape.center()"),
        "drawing_features returned a value that isn't plain JSON: Object of type",
    ),
    (
        END_FACES.replace("['fixed_end']", "['load_end']"),
        "drawing_features result at load_end.relations.parallel_to: 'load_end' isn't another feature of this part",
    ),
    ("\n\ndef drawing_features(params, shape):\n    return {}\n", "drawing_features result at the result: "),
    (
        END_FACES.replace("[face(low, -1)]", "[face(low, -1), dict(face(low, -1), region=None)]"),
        "drawing_features result at fixed_end.patches.1.region: None is not of type 'string'",
    ),
    (
        END_FACES.replace("[face(low, -1)]", "[face(low, -1), face(low + 1, -1)]"),
        "drawing_features result at fixed_end.patches.1: the witness [1.0, 0.0, 0.0] lies on no face of the part's",
    ),
    (
        END_FACES.replace("[face(high, 1)]", "[face(high, 1), dict(face(high, 1), point_mm=(high, 5, 0))]"),
        "drawing_features result at load_end.patches.1: the witness [100.0, 5.0, 0.0] lies on 2 faces",
    ),
    (
        END_FACES.replace("[face(high, 1)]", "[face(high, -1)]"),
        "drawing_features result at load_end.patches.0: the normal [-1.0, 0.0, 0.0] isn't the outward normal of "
        "face",
    ),
    (
        END_FACES.replace("[face(high, 1)]", "[dict(face(high, 1), normal=[0.9999995, 0.0016, 0])]"),
        "drawing_features result at load_end.patches.0: the normal [0.9999995, 0.0016, 0.0] isn't the outward normal "
        "of face",
    ),
]
"""Each bad result, with a part of its message. Three are each one valid witness and one bad one in the same
feature: an explicit null, which the schema refuses and nothing drops; a witness inside the beam, on no face; and one
on the edge between the end face and a side, on two. The last is a witness on its one face with the normal reversed,
a unit vector that points into the beam, which a consumer would match to no face (bhn-hdcaj.36, PR #1534 r1). And a
normal whose length is 1.00000078, within the unit tolerance, and whose direction is 0.092 degrees off the face's: its
dot product with the face's normal, 0.9999995, passes 0.999999 only when the length isn't divided out."""


@pytest.mark.parametrize(("hook", "message"), BAD)
def test_a_bad_hook_result_fails_the_part_with_kernel_features_invalid_and_leaves_nothing(
    tmp_path: Path, hook: str, message: str
) -> None:
    out, built = run(tmp_path, BEAM + hook)

    failed = built.parts[0]
    assert failed["status"] == "fail"
    assert failed["error"]["code"] == "kernel.features_invalid"
    assert message in failed["error"]["message"]
    assert failed["error"]["file"] == "parts/TST-0001/model.py"
    assert sorted(path.name for path in (out / "parts" / "TST-0001").iterdir()) == []
    assert built.result["artifacts"] == []


def test_a_hook_bound_to_no_callable_fails_the_part_before_build_runs(tmp_path: Path) -> None:
    source = BEAM.replace("    return ", "    raise RuntimeError('build ran')\n    return ", 1)

    _, built = run(tmp_path, source + "\ndrawing_features = {}\n")

    error = built.parts[0]["error"]
    assert (error["code"], error["message"].endswith("drawing_features is not callable")) == (
        "kernel.features_invalid",
        True,
    )


def test_a_hook_that_raises_fails_the_part_as_its_model_does_with_the_line(tmp_path: Path) -> None:
    source = BEAM + "\n\ndef drawing_features(params, shape):\n    raise ValueError('no witness')\n"

    _, built = run(tmp_path, source)

    error = built.parts[0]["error"]
    assert (error["code"], error["message"], error["line"]) == (
        "kernel.model_failed",
        "ValueError: no witness",
        source.splitlines().index("    raise ValueError('no witness')") + 1,
    )


def resolved(out: Path, pn: str, features: dict[str, Any]) -> dict[str, list[list[int]]]:
    """Each feature's patches as the faces of the written STEP within 1e-6 mm of their witness, by B-rep index."""
    shape = step.read_step(out / f"parts/{pn}/part.step").shape
    return {
        name: measure.faces_at(shape, [patch["point_mm"] for patch in each["locator"]["patches"]], 1e-6)
        for name, each in features.items()
    }


@pytest.mark.skipif(SUITE != "cadquery", reason="the lamp's LMP-0002 is a CadQuery model")
def test_the_lamp_link_s_features_name_its_faces_and_resolve_to_the_same_faces_in_two_builds(
    tmp_path: Path,
) -> None:
    """The reference lamp's lower link (``lamp/parts/LMP-0002/model.py:237``), whose hook names every final face of
    the link by its role. Each witness lies on exactly one face of the shape the written STEP reads back as, which is
    where meshing and part sheets look for it, and a second clean build resolves every patch to the same face. About
    10 s a build, the link's fillets and Booleans: it runs in the kernel suite."""
    source = LAMP_LINK.read_text(encoding="utf-8")
    out, built = run(tmp_path, source, pn="LMP-0002")
    again, rebuilt = run(tmp_path, source, pn="LMP-0002", name="again")

    assert built.parts[0]["status"] == "pass", built.parts[0]
    document = json.loads((out / "parts/LMP-0002/features.json").read_text(encoding="utf-8"))
    features = document["parts"]["LMP-0002"]["features"]
    assert {name: (each["kind"], len(each["locator"]["patches"])) for name, each in features.items()} == {
        "bore_entry_chamfers": ("chamfer", 6),
        "cable_channel": ("surface", 9),
        "clevis": ("slot", 3),
        "elbow_bore": ("bore", 2),
        "elbow_end": ("shaft", 2),
        "far_cheek_face": ("plane_face", 1),
        "head_cheek_face": ("plane_face", 1),
        "hub": ("shaft", 1),
        "hub_bore": ("bore", 1),
        "hub_seat": ("plane_face", 1),
        "hub_top": ("plane_face", 1),
        "lightening_pocket": ("slot", 5),
        "outer_contour": ("surface", 24),
        "outline_blends": ("round", 10),
        "silhouette_rounds": ("round", 24),
    }
    assert {each["source"] for each in features.values()} == {"drawing_features"}
    assert sorted(patch["region"] for patch in features["elbow_bore"]["locator"]["patches"]) == [
        "far_cheek",
        "head_side_cheek",
    ]
    faces = resolved(out, "LMP-0002", features)
    assert {len(face) for patches in faces.values() for face in patches} == {1}
    assert rebuilt.parts[0]["status"] == "pass", rebuilt.parts[0]
    repeated = json.loads((again / "parts/LMP-0002/features.json").read_text(encoding="utf-8"))
    assert resolved(again, "LMP-0002", repeated["parts"]["LMP-0002"]["features"]) == faces
    FeaturesDocument.model_validate(document)


@pytest.mark.skipif(SUITE != "cadquery", reason="the fea-beam's BEAM-0001 is a CadQuery model")
def test_the_fea_beam_s_load_case_features_resolve_to_one_face_each_of_its_written_step(
    tmp_path: Path,
) -> None:
    """The M3.13 fixture's own model, built at its part.toml's parameters, which the request carries. Each feature its load case holds or loads has a witness on exactly one face of the STEP the build
    wrote, which is where meshing looks for it."""
    record = tomllib.loads((FEA_BEAM / "part.toml").read_text(encoding="utf-8"))
    source = (FEA_BEAM / "model.py").read_text(encoding="utf-8")

    out, built = run(tmp_path, source, pn="BEAM-0001", parameters=record["parameters"])

    assert built.parts[0]["status"] == "pass", built.parts[0]
    document = json.loads((out / "parts/BEAM-0001/features.json").read_text(encoding="utf-8"))
    FeaturesDocument.model_validate(document)
    [case] = record["load_case"]
    named = [*case["fixed"], *(force["feature"] for force in case["forces"])]
    assert named == ["fixed_end", "load_end"]
    features = document["parts"]["BEAM-0001"]["features"]
    faces = resolved(out, "BEAM-0001", {name: features[name] for name in named})
    assert {name: [len(face) for face in patches] for name, patches in faces.items()} == {
        "fixed_end": [1],
        "load_end": [1],
    }
    assert faces["fixed_end"] != faces["load_end"]


@pytest.mark.skipif(SUITE != "cadquery", reason="the FEA fixtures' beams are CadQuery models")
@pytest.mark.parametrize(
    ("fixture", "pn", "named"),
    [
        ("fea-beam-span", "BEAM-0002", ["fixed_left", "fixed_right", "load_strip"]),
        ("fea-beam-neck", "BEAM-0003", ["fixed_root", "couple_down", "couple_up"]),
    ],
)
def test_an_fea_fixture_s_load_case_features_resolve_to_one_face_each_and_are_the_ones_the_solver_fixture_holds(
    tmp_path: Path, fixture: str, pn: str, named: list[str]
) -> None:
    """The bead bhn-mvteh fixtures' own models at their part.toml's parameters: each held and loaded feature has a
    witness on exactly one face of the written STEP, a face of its own, and the features file is the one the solver
    provider's fixture (``providers/solver-calculix/tests/fixtures/<fixture>``) holds."""
    folder = FIXTURES / fixture / "parts" / pn
    record = tomllib.loads((folder / "part.toml").read_text(encoding="utf-8"))
    source = (folder / "model.py").read_text(encoding="utf-8")

    out, built = run(tmp_path, source, pn=pn, parameters=record["parameters"])

    assert built.parts[0]["status"] == "pass", built.parts[0]
    written = (out / f"parts/{pn}/features.json").read_text(encoding="utf-8")
    assert json.loads(written) == json.loads(
        (SOLVER_FIXTURES / fixture / "features.json").read_text(encoding="utf-8")
    )
    [case] = record["load_case"]
    assert [*case["fixed"], *(force["feature"] for force in case["forces"])] == named
    features = json.loads(written)["parts"][pn]["features"]
    faces = resolved(out, pn, {name: features[name] for name in named})
    assert {name: [len(face) for face in patches] for name, patches in faces.items()} == {
        name: [1] for name in named
    }
    assert len({face for patches in faces.values() for [face] in patches}) == 3


@pytest.mark.skipif(SUITE != "cadquery", reason="the rim is revolved with CadQuery")
def test_a_point_on_a_rim_round_whose_arc_starts_past_300_degrees_is_on_its_face_of_the_read_back_step(
    tmp_path: Path,
) -> None:
    """A half round of 2 mm radius revolved about the y axis, whose arc starts 300 degrees round its tube (the shade
    rim of the lamp's LMP-0004 does). Its torus face reads back from the STEP with the plain bounding box short of
    the face, so a point on it was out of that box and on no face; the optimal box holds it."""
    import cadquery as cq  # noqa: PLC0415 - the build123d suite has no cadquery

    angle = math.radians(300.0)
    centre, radius = (44.0, 1.0), 2.0
    start = (centre[0] + radius * math.cos(angle), centre[1] + radius * math.sin(angle))
    end = (2 * centre[0] - start[0], 2 * centre[1] - start[1])
    middle = (centre[0] - radius * math.sin(angle), centre[1] + radius * math.cos(angle))
    rim = (
        cq.Workplane("XY")
        .moveTo(*start)
        .threePointArc(middle, end)
        .close()
        .revolve(360.0, (0, 0, 0), (0, 1, 0))
    )
    path = tmp_path / "rim.step"
    cq.exporters.export(rim, str(path))
    shape = step.read_step(path).shape
    turn = math.radians(45.0)
    on_the_arc = [middle[0] * math.cos(turn), middle[1], -middle[0] * math.sin(turn)]

    (faces,) = measure.faces_at(shape, [on_the_arc], 1e-6)

    assert len(faces) == 1


@pytest.mark.skipif(SUITE != "cadquery", reason="the lamp head's LMP-0004 is a CadQuery model")
def test_the_lamp_head_builds_with_every_feature_witnessed_on_one_face_of_its_written_step(
    tmp_path: Path,
) -> None:
    """The lamp-fdm fixture's LMP-0004 at its part.toml's parameters builds, and each witness of each feature its hook
    names, the shade's ``rim_round`` included, is on exactly one face of the STEP the build wrote. The protocol's
    float64 parameters hand the model ``grip_flutes`` as 20.0, a defect of the contract (a separate bead), so the
    flute count is read through ``int``."""
    record = tomllib.loads((LAMP_HEAD / "part.toml").read_text(encoding="utf-8"))
    source = (LAMP_HEAD / "model.py").read_text(encoding="utf-8")
    flutes = 'p["grip_flutes"]'
    assert source.count(flutes) == 2
    source = source.replace(flutes, f"int({flutes})")

    out, built = run(tmp_path, source, pn="LMP-0004", parameters=record["parameters"])

    assert built.parts[0]["status"] == "pass", built.parts[0]
    document = json.loads((out / "parts/LMP-0004/features.json").read_text(encoding="utf-8"))
    FeaturesDocument.model_validate(document)
    features = document["parts"]["LMP-0004"]["features"]
    assert features["rim_round"]["kind"] == "round"
    faces = resolved(out, "LMP-0004", features)
    assert {len(face) for patches in faces.values() for face in patches} == {1}


def close_to(expected: Any, found: Any, *, abs_tol: float = 1e-9) -> bool:
    """Whether ``found`` is ``expected`` with each float within ``abs_tol`` and everything else equal: the same keys,
    the same list lengths, the same strings. A CadQuery face centre carries rounding noise (-7.77e-16 on one
    platform, 1.11e-16 on another) that nothing downstream reads: the part key hashes the model's sources, not the
    features it writes, and a witness is resolved to its face within ``WITNESS_TOLERANCE_MM``."""
    if isinstance(expected, dict):
        return (
            isinstance(found, dict)
            and expected.keys() == found.keys()
            and all(close_to(value, found[key], abs_tol=abs_tol) for key, value in expected.items())
        )
    if isinstance(expected, list):
        return (
            isinstance(found, list)
            and len(expected) == len(found)
            and all(close_to(want, got, abs_tol=abs_tol) for want, got in zip(expected, found, strict=True))
        )
    if isinstance(expected, float) and isinstance(found, (int, float)) and not isinstance(found, bool):
        return math.isclose(expected, found, rel_tol=0.0, abs_tol=abs_tol)
    return bool(type(expected) is type(found) and expected == found)


@pytest.mark.skipif(SUITE != "cadquery", reason="the Kirsch plate is a CadQuery model")
def test_the_kirsch_plate_s_features_are_the_solver_fixture_s_and_resolve_to_its_two_end_faces(
    tmp_path: Path,
) -> None:
    """fea-kirsch's KRS-0001 at its part.toml's parameters (M3.18): the features file it writes is the one the solver
    provider's fixture holds (``providers/solver-calculix/tests/fixtures/fea-kirsch``), and its held and its pulled end
    each have a witness on one face of the written STEP, two faces apart."""
    folder = FIXTURES / "fea-kirsch" / "parts" / "KRS-0001"
    record = tomllib.loads((folder / "part.toml").read_text(encoding="utf-8"))
    solver = FIXTURES.parents[1] / "providers" / "solver-calculix" / "tests" / "fixtures" / "fea-kirsch"

    out, built = run(
        tmp_path,
        (folder / "model.py").read_text(encoding="utf-8"),
        pn="KRS-0001",
        parameters=record["parameters"],
    )

    assert built.parts[0]["status"] == "pass", built.parts[0]
    written = json.loads((out / "parts/KRS-0001/features.json").read_text(encoding="utf-8"))
    held = json.loads((solver / "features.json").read_text(encoding="utf-8"))
    assert close_to(held, written), (
        f"the written features differ from the solver fixture's beyond 1e-9: {written}"
    )
    [case] = record["load_case"]
    assert [*case["fixed"], *(force["feature"] for force in case["forces"])] == ["fixed_end", "load_end"]
    faces = resolved(out, "KRS-0001", written["parts"]["KRS-0001"]["features"])
    assert {name: [len(face) for face in patches] for name, patches in faces.items()} == {
        "fixed_end": [1],
        "load_end": [1],
    }
    assert faces["fixed_end"] != faces["load_end"]
