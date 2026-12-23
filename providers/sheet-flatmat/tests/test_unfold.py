# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``cad-app/unfold`` end to end: STEP parts written with OCP, unfolded by the provider process with real flatmat.

Each expected value is flatmat 0.2.1's own answer, checked against the exact flat length of the part (``parts.py``):
a bend adds ``|angle| * (r + k * t)``.
"""

from __future__ import annotations

import dataclasses
import hashlib
import math
from pathlib import Path
from typing import Any, get_args

import flatmat.model
import pytest
from benchhand_provider import contract
from conftest import call
from parts import Part, box, folded, sphere, stepped_plate, wedge, write_step

K = 0.44
L_PART = Part(t=2.0, width=20.0, flats=(31.0, 31.0), bends=((90.0, 2.0),))
L_OUTPUT = {
    "thickness": 2.0,
    "flatSize": {"x": 66.523893, "y": 20.0},
    "flatArea": 1330.477868,
    "bends": [
        {
            "id": 1,
            "kind": "bend",
            "direction": "up",
            "angle": 90.0,
            "innerRadius": 2.0,
            "kFactor": 0.44,
            "bendAllowance": 4.523893,
            "bendDeduction": 3.476107,
            "outsideSetback": 4.0,
        }
    ],
    "warnings": [],
    "kModel": "K=0.44",
    "readback": {"agrees": True, "problems": []},
}


def _result(message: dict[str, Any]) -> dict[str, Any]:
    assert "error" not in message, message
    return message["result"]


def _error(message: dict[str, Any]) -> tuple[str, str]:
    error = message["error"]
    return error["data"]["code"], error["message"]


def test_an_l_bracket_is_a_pass_with_its_rounded_bend_table_and_a_dxf_artifact(kit, tmp_path: Path) -> None:
    step = write_step(folded(L_PART), tmp_path / "l.step")
    message, out_dir = call(kit, {"step": str(step)})
    result = _result(message)
    assert result["coverage"] == {"status": "pass"}
    assert result["output"] == L_OUTPUT
    assert L_OUTPUT["flatSize"]["x"] == round(L_PART.flat_length(K), 6)
    assert contract.check("CadAppUnfoldOutput", result["output"]) == []
    [artifact] = result["artifacts"]
    assert (artifact["path"], artifact["role"], artifact["mediaType"]) == (
        f"{out_dir}/flat/part.dxf",
        "dxf",
        "image/vnd.dxf",
    )


def test_a_hem_has_no_bend_deduction_and_no_outside_setback(kit, tmp_path: Path) -> None:
    hem = Part(t=1.0, width=20.0, flats=(30.0, 15.0), bends=((180.0, 1.0),))
    message, _ = call(kit, {"step": str(write_step(folded(hem), tmp_path / "hem.step"))})
    result = _result(message)
    assert result["coverage"] == {"status": "pass"}
    assert result["output"]["bends"] == [
        {
            "id": 1,
            "kind": "hem",
            "direction": "up",
            "angle": 180.0,
            "innerRadius": 1.0,
            "kFactor": 0.44,
            "bendAllowance": 4.523893,
            "bendDeduction": None,
            "outsideSetback": None,
        }
    ]
    assert result["output"]["flatSize"] == {"x": 49.523893, "y": 20.0}


def test_a_sharp_bend_carries_flatmats_warning_and_is_unknown_not_a_pass(kit, tmp_path: Path) -> None:
    sharp = Part(t=2.0, width=20.0, flats=(30.0, 20.0), bends=((90.0, 0.0),))
    message, _ = call(kit, {"step": str(write_step(folded(sharp), tmp_path / "sharp.step"))})
    result = _result(message)
    assert result["coverage"] == {
        "status": "unknown",
        "reason": "flatmat warned about the flat pattern: SHARP_BEND_ASSUMED_RADIUS",
    }
    assert result["output"]["warnings"] == [
        {"code": "SHARP_BEND_ASSUMED_RADIUS", "message": "sharp bends developed with inner radius 0"}
    ]
    assert result["output"]["bends"] == [
        {
            "id": 1,
            "kind": "sharp",
            "direction": "up",
            "angle": 90.0,
            "innerRadius": 0.0,
            "kFactor": 0.44,
            "bendAllowance": 1.382301,
            "bendDeduction": 2.617699,
            "outsideSetback": 2.0,
        }
    ]
    assert [a["role"] for a in result["artifacts"]] == ["dxf"]


def test_two_opposite_bends_close_together_are_a_joggle(kit, tmp_path: Path) -> None:
    joggle = Part(t=2.0, width=20.0, flats=(30.0, 3.0, 30.0), bends=((45.0, 2.0), (-45.0, 2.0)))
    message, _ = call(kit, {"step": str(write_step(folded(joggle), tmp_path / "joggle.step"))})
    result = _result(message)
    assert result["coverage"] == {"status": "pass"}
    assert [(b["kind"], b["direction"], b["angle"]) for b in result["output"]["bends"]] == [
        ("joggle", "up", 45.0),
        ("joggle", "down", 45.0),
    ]
    assert result["output"]["flatSize"]["x"] == round(joggle.flat_length(K), 6) == 67.523893


def test_the_contracts_bend_kinds_are_flatmats_bend_kinds() -> None:
    row = L_OUTPUT["bends"][0]
    assert get_args(flatmat.model.BendKind) == ("bend", "hem", "sharp", "joggle")
    assert [
        kind
        for kind in get_args(flatmat.model.BendKind)
        if contract.check("CadAppUnfoldBend", {**row, "kind": kind})
    ] == []
    assert contract.check("CadAppUnfoldBend", {**row, "kind": "curl"}) != []


@pytest.mark.parametrize(
    ("shape", "refusal"),
    [
        (lambda: box(20.0, 20.0, 20.0), "NOT_TWO_SKINS: 1 face groups; a sheet has two skins and edge faces"),
        (lambda: sphere(10.0), "NOT_TWO_SKINS: 1 face groups; a sheet has two skins and edge faces"),
    ],
    ids=["cube", "sphere"],
)
def test_a_part_that_isnt_sheet_metal_is_a_fail_with_flatmats_refusal_and_no_output(
    kit, tmp_path: Path, shape, refusal: str
) -> None:
    message, _ = call(kit, {"step": str(write_step(shape(), tmp_path / "solid.step"))})
    assert _result(message) == {
        "coverage": {"status": "fail", "reason": f"flatmat refused the part: {refusal}"},
        "artifacts": [],
    }


def test_probe_a_part_of_two_thicknesses_is_refused_as_an_edge_feature(kit, tmp_path: Path) -> None:
    step = write_step(stepped_plate(50.0, 20.0, 2.0, 3.0), tmp_path / "stepped.step")
    assert _result(call(kit, {"step": str(step)})[0]) == {
        "coverage": {
            "status": "fail",
            "reason": "flatmat refused the part: EDGE_FEATURE: a face group between the skins touches only one "
            "skin (chamfer, formed feature?)",
        },
        "artifacts": [],
    }


def test_probe_a_tapered_plate_is_refused_with_no_thickness(kit, tmp_path: Path) -> None:
    step = write_step(wedge(100.0, 4.0, 50.0, 1.0), tmp_path / "wedge.step")
    result = _result(call(kit, {"step": str(step)})[0])
    assert result["coverage"] == {
        "status": "fail",
        "reason": "flatmat refused the part: NO_THICKNESS: no pair of opposite faces found",
    }


def test_probe_an_inch_step_unfolds_to_the_same_mm_output(kit, tmp_path: Path) -> None:
    step = write_step(folded(L_PART), tmp_path / "l-inch.step", unit="INCH")
    assert "INCH" in step.read_text(encoding="ascii")
    result = _result(call(kit, {"step": str(step)})[0])
    assert result["output"] == L_OUTPUT


def test_an_unreadable_step_is_a_fail(kit, tmp_path: Path) -> None:
    step = tmp_path / "broken.step"
    step.write_text("not a step file", encoding="ascii")
    result = _result(call(kit, {"step": str(step)})[0])
    assert result["coverage"]["status"] == "fail"
    assert result["coverage"]["reason"].startswith("flatmat refused the part: READ_FAILED: ")
    assert result["artifacts"] == []


@pytest.mark.parametrize("seeds", [("0", "4")])
def test_the_same_part_gives_the_same_dxf_bytes_whatever_the_hash_seed(
    kit, tmp_path: Path, seeds: tuple[str, str]
) -> None:
    """Seeds 0 and 4 make ezdxf 1.4 list the CLASSES section in two different orders."""
    step = write_step(folded(L_PART), tmp_path / "l.step")
    bodies = []
    for seed in seeds:
        scratch = tmp_path / f"seed-{seed}"
        scratch.mkdir()
        seeded = dataclasses.replace(kit, scratch=scratch, env={**kit.env, "PYTHONHASHSEED": seed})
        message, out_dir = call(seeded, {"step": str(step)})
        [artifact] = _result(message)["artifacts"]
        body = Path(f"{out_dir}/flat/part.dxf").read_bytes()
        assert artifact["sha256"] == hashlib.sha256(body).hexdigest()
        bodies.append(body)
    assert bodies[0] == bodies[1]
    assert (
        b"0.0 @ 2000-01-01T00:00:00.000000+00:00" in bodies[0]
    )  # ezdxf's fixed metadata, not the write's time


def test_a_request_for_a_flat_step_is_refused_with_invalid_params(kit, tmp_path: Path) -> None:
    step = write_step(folded(L_PART), tmp_path / "l.step")
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "cad-app/unfold")
        out_dir = params["outDir"]
        params["input"] = {
            "step": str(step),
            "kFactor": K,
            "dxf": f"{out_dir}/a.dxf",
            "flatStep": f"{out_dir}/a.step",
        }
        message = kit.checked_call(session, "cad-app/unfold", params).message
    code, text = _error(message)
    assert code == "invalid-params"
    assert text == (
        "this provider writes no flat STEP: flatmat 0.2.1 has no flat STEP export, and the extrusion of the "
        "pattern's outline and holes isn't built yet; leave flatStep out"
    )


@pytest.mark.parametrize("dxf", ["/elsewhere/part.dxf", "{outDir}/../part.dxf", "{outDir}/"])
def test_a_dxf_that_isnt_a_plain_path_beneath_out_dir_is_refused(kit, tmp_path: Path, dxf: str) -> None:
    step = write_step(folded(L_PART), tmp_path / "l.step")
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "cad-app/unfold")
        params["input"] = {"step": str(step), "kFactor": K, "dxf": dxf.replace("{outDir}", params["outDir"])}
        message = kit.checked_call(session, "cad-app/unfold", params).message
    assert _error(message) == (
        "invalid-params",
        "the input's dxf is not a plain path beneath the request's outDir",
    )


def test_an_input_that_breaks_cad_app_unfold_input_is_refused(kit, tmp_path: Path) -> None:
    message, _ = call(kit, {"step": str(tmp_path / "l.step"), "kFactor": 1.5})
    code, text = _error(message)
    assert code == "invalid-params"
    assert text.startswith("the input breaks CadAppUnfoldInput at /kFactor: ")


def test_the_l_brackets_flat_length_is_the_analytic_one() -> None:
    assert math.isclose(L_PART.flat_length(K), 62.0 + math.pi / 2 * (2.0 + K * 2.0))


OLDER_HOST = ("progress", "artifacts", "project-root", "cancel")
"""The features a host offers that predates the richer input: no ``rich-unfold``."""


def test_an_older_host_gets_a_scalar_k_unfold(kit, tmp_path: Path) -> None:
    """C-24: the provider needs nothing from a host that doesn't offer ``rich-unfold``; a request with only the
    fields such a host knows (``step``, ``kFactor``, ``dxf``) unfolds as before."""
    step = write_step(folded(L_PART), tmp_path / "l.step")
    with kit.ready(features=OLDER_HOST) as (session, _):
        params = kit.hook_params(session, "cad-app/unfold")
        params["input"] = {"step": str(step), "kFactor": K, "dxf": f"{params['outDir']}/flat/part.dxf"}
        result = _result(kit.checked_call(session, "cad-app/unfold", params).message)
    assert result["coverage"] == {"status": "pass"}
    assert result["output"] == L_OUTPUT


RICH_INPUTS = {
    "kTable": {"kTable": [{"rOverT": 0.5, "k": 0.30}, {"rOverT": 2.0, "k": 0.45}]},
    "kStandard": {"kStandard": "din6935"},
    "check": {
        "kFactor": K,
        "check": {
            "material": {
                "name": "steel",
                "rmMpa": 400.0,
                "airRadiusPct": 0.16,
                "minROverT": 0.5,
                "minROverTAlongGrain": 1.0,
                "hemAllowed": True,
            }
        },
    },
}
"""One valid request of each field only ``rich-unfold`` admits."""


def test_an_older_host_that_sends_a_rich_field_is_refused_and_its_scalar_k_request_still_unfolds(
    kit, tmp_path: Path
) -> None:
    """C-24: the provider lists ``rich-unfold`` as optional, so a host that didn't offer it still gets a session,
    but not the richer input: a K table, DIN 6935 or a check block it sends is refused before flatmat runs, with no
    DXF written, and the scalar-K request of the same session unfolds."""
    step = write_step(folded(L_PART), tmp_path / "l.step")
    replies, written = {}, {}
    with kit.ready(features=OLDER_HOST) as (session, _):
        for name, given in [*RICH_INPUTS.items(), ("scalar", {"kFactor": K})]:
            params = kit.hook_params(session, "cad-app/unfold")
            params["input"] = {"step": str(step), "dxf": f"{params['outDir']}/flat/part.dxf", **given}
            replies[name] = kit.checked_call(session, "cad-app/unfold", params).message
            written[name] = sorted(path.name for path in Path(params["outDir"]).rglob("*") if path.is_file())
    for name in RICH_INPUTS:
        code, text = _error(replies[name])
        assert (code, written[name]) == ("invalid-params", []), name
        assert (
            text
            == f"the input's {name} needs the feature rich-unfold, which this session's host didn't offer"
        )
    result = _result(replies["scalar"])
    assert (result["coverage"], result["output"], written["scalar"]) == (
        {"status": "pass"},
        L_OUTPUT,
        ["part.dxf"],
    )


@pytest.mark.parametrize(
    "given",
    [
        {"kTable": [{"rOverT": 2.0, "k": 0.45}, {"rOverT": 0.5, "k": 0.30}]},
        {"kFactor": K, "kTable": [{"rOverT": 0.5, "k": 0.30}, {"rOverT": 2.0, "k": 0.45}]},
    ],
    ids=["descending-rows", "with-a-scalar-k"],
)
def test_an_older_host_that_sends_an_invalid_k_table_gets_the_negotiation_refusal_not_the_tables(
    kit, tmp_path: Path, given: dict[str, Any]
) -> None:
    """An un-negotiated rich field is refused right after the schema reads the input, before the K model or the
    check block is looked at: a K table that would break its own rules gets the refusal that names the missing
    feature, not the table's error."""
    step = write_step(folded(L_PART), tmp_path / "l.step")
    with kit.ready(features=OLDER_HOST) as (session, _):
        params = kit.hook_params(session, "cad-app/unfold")
        params["input"] = {"step": str(step), "dxf": f"{params['outDir']}/flat/part.dxf", **given}
        reply = kit.checked_call(session, "cad-app/unfold", params).message
    assert _error(reply) == (
        "invalid-params",
        "the input's kTable needs the feature rich-unfold, which this session's host didn't offer",
    )
