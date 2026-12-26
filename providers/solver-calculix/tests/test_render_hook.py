# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``solver/solve`` keeping ccx's results file and ``solver/render`` drawing it (design-v8.8 §M6.8; M6.8b, bead
bhn-bn3w.9.23), on the stand-in ccx and meshes of ``solve_cases.py``.

Where the render backend is missing, the cases that draw skip, and fail where ``CI`` is set, as ``test_render.py``'s."""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance.cases import Kit
from benchhand_solver_calculix import solving
from benchhand_solver_calculix.inputs import InputError
from benchhand_solver_calculix.solving import Ccx, Solved, prepare
from solve_cases import ccx_stand_in, solve_input
from test_render import _backend, backend_problem  # noqa: F401 - the backend guard, as a fixture

LABEL = "homogeneous solid model; infill and orientation not modelled"


def _chunks(png: bytes) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    at = 8
    while at < len(png):
        (size,) = struct.unpack(">I", png[at : at + 4])
        found.setdefault(png[at + 4 : at + 8].decode("ascii"), png[at + 8 : at + 8 + size])
        at += 12 + size
    return found


def _solved(
    kit: Kit, work: Path, *, results: str | None = "results.frd"
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The reply of one solve that keeps its results at ``results`` below the request's ``outDir``, and its input."""
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "solver/solve")
        out = params["outDir"]
        found = solve_input(work, **({} if results is None else {"results": f"{out}/{results}"}))
        params["input"] = found
        return kit.checked_call(session, "solver/solve", params).message["result"], found


def test_a_solve_with_a_results_path_lists_ccx_s_results_file_as_an_artifact_of_the_role_results(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    ccx_stand_in(path)

    result, _ = _solved(kit, work)

    [artifact] = result["artifacts"]
    assert artifact["role"] == "results"
    assert artifact["path"].endswith("/results.frd")
    assert artifact["bytes"] > 0
    assert "code" not in result["output"]


def test_a_solve_without_a_results_path_lists_no_artifact(setup: tuple[Kit, Path, Path]) -> None:
    kit, work, path = setup
    ccx_stand_in(path)

    result, _ = _solved(kit, work, results=None)

    assert result["artifacts"] == []


def test_a_solve_whose_loads_do_not_check_keeps_no_results_file(setup: tuple[Kit, Path, Path]) -> None:
    kit, work, path = setup
    ccx_stand_in(path, totals={"HELD": [0.0, 0.0, 10.0], "LOAD2": [0.0, 0.0, 0.0]})

    result, _ = _solved(kit, work)

    assert result["output"]["code"] == "fea.load_mismatch"
    assert result["artifacts"] == []


def test_a_render_draws_the_kept_results_and_says_its_level_convergence_scale_and_label(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    ccx_stand_in(path)
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "solver/solve")
        out = params["outDir"]
        solve = solve_input(work, results=f"{out}/results.frd")
        params["input"] = solve
        solved = kit.checked_call(session, "solver/solve", params).message["result"]
        frd = Path(out) / "results.frd"
        render = kit.hook_params(session, "solver/render")
        render["input"] = {
            "solve": {name: value for name, value in solve.items() if name != "results"},
            "results": str(frd),
            "resultsSha256": hashlib.sha256(frd.read_bytes()).hexdigest(),
            "image": f"{render['outDir']}/tip.png",
            "level": 3,
            "converged": False,
            "label": LABEL,
        }
        reply = kit.checked_call(session, "solver/render", render).message["result"]

    output = reply["output"]
    assert output["solvedSha256"] == solved["output"]["solvedSha256"]
    assert output["caption"][:2] == ["mesh level 3", "not converged"]
    assert output["caption"][3] == LABEL
    assert output["caption"][2] == f"displacement scale x{output['scaleFactor']:.4g}"
    [artifact] = reply["artifacts"]
    assert artifact["role"] == "image"
    assert artifact["path"].endswith("/tip.png")
    png = (Path(render["outDir"]) / "tip.png").read_bytes()
    assert json.loads(_chunks(png)["tEXt"].split(b"\0", 1)[1]) == output["caption"]


def test_a_render_of_results_that_are_not_the_requests_is_invalid_params(
    setup: tuple[Kit, Path, Path],
) -> None:
    kit, work, path = setup
    ccx_stand_in(path)
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "solver/solve")
        solve = solve_input(work, results=f"{params['outDir']}/results.frd")
        params["input"] = solve
        kit.checked_call(session, "solver/solve", params)
        frd = Path(params["outDir"]) / "results.frd"
        render = kit.hook_params(session, "solver/render")
        render["input"] = {
            "solve": solve,
            "results": str(frd),
            "resultsSha256": "0" * 64,
            "image": f"{render['outDir']}/tip.png",
            "level": 1,
            "converged": True,
            "label": LABEL,
        }
        reply = kit.checked_call(session, "solver/render", render).message
    assert reply["error"]["data"]["code"] == "invalid-params"
    assert "resultsSha256" in reply["error"]["message"]
    assert not (Path(render["outDir"]) / "tip.png").exists()


def test_a_results_file_that_cant_be_read_again_for_the_picture_leaves_the_solve_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The picture is optional: ccx's file was read and judged once, so a second read that fails for the copy to keep
    omits the copy and changes no number the solve gave."""
    work, path = tmp_path / "work", tmp_path / "bin"
    work.mkdir()
    ccx_stand_in(path)
    problem = prepare(solve_input(work))
    ccx = Ccx(path / "ccx", {}, lambda: None)
    out = tmp_path / "out"
    out.mkdir()
    plain = solving.solve(problem, ccx, out)
    kept = solving.solve(problem, ccx, out, keep=True)

    def gone(*_: Any, **__: Any) -> bytes:
        raise InputError("ccx's .frd file is gone")

    monkeypatch.setattr(solving, "read_regular", gone)
    lost = solving.solve(problem, ccx, out, keep=True)

    assert all(isinstance(each, Solved) for each in (plain, kept, lost))
    assert kept.frd is not None  # type: ignore[union-attr]
    assert lost.frd is None  # type: ignore[union-attr]
    assert lost.output == plain.output == kept.output  # type: ignore[union-attr]
