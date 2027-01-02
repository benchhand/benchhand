# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider against every case of the conformance kit, with the call inputs of real parts.

A ``cad-app/unfold`` input names its STEP and its ``dxf`` by absolute paths, so no static inputs file can be valid:
the STEPs are written at test time, with OCP, and the inputs file beside them. The kit's own ``${outDir}`` stands
for each call's fresh folder. The cases it needs inputs for are:

The run takes about 70 s, because the cancel, timeout, crash and exit cases each leave a 15 s call in flight and
wait for the provider to stop it. That is far over the 5 s a PR test may take, so it runs only in the heavy tier,
where ``task provider-flatmat`` runs (ci.yml's ``provider-conformance`` job, nightly and at a release
candidate): the contract it guards is that a cancelled call is answered within the grace, which a unit test of the
cancel hook can't show against real flatmat. The module's tests share one run, so xdist keeps them on one worker.

- ``call``: an L bracket, which must give its exact bend table and a DXF artifact, twice, and the same both times;
- ``coverage``: a part with a sharp bend, which flatmat unfolds with a warning, so the provider says ``unknown``;
- ``cancel``, ``timeout``, ``shutdown-in-flight``: a zig-zag of 24 bends whose bend-order search runs to flatmat's
  node limit, about 15 s, so a call is still running when the kit cancels it. The provider must answer a cancel
  within the grace, not when flatmat returns.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance import Timers, load_inputs, load_manifest, run_conformance
from conftest import COMMAND, MANIFEST
from parts import SLOW_SEARCH, Part, folded, write_step

pytestmark = pytest.mark.xdist_group("kit-cases")
METHOD = "cad-app/unfold"
L_PART = Part(t=2.0, width=20.0, flats=(31.0, 31.0), bends=((90.0, 2.0),))
SHARP = Part(t=2.0, width=20.0, flats=(30.0, 20.0), bends=((90.0, 0.0),))
STEEL = {
    "name": "steel",
    "rmMpa": 400.0,
    "airRadiusPct": 0.16,
    "minROverT": 0.5,
    "minROverTAlongGrain": 1.0,
    "hemAllowed": True,
}
TOOLING = {"punch": "straight_88", "die": "V12"}
GRACE = Timers(cancel_grace=5.0, shutdown=5.0, exit=5.0)


def _input(step: Path, **more: Any) -> dict[str, Any]:
    return {"step": str(step), "kFactor": 0.44, "dxf": "${outDir}/flat/part.dxf", **more}


@pytest.fixture(scope="module")
def inputs_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("kit-inputs")
    steps = {
        name: write_step(folded(part), folder / f"{name}.step")
        for name, part in {"l": L_PART, "sharp": SHARP, "zigzag": SLOW_SEARCH}.items()
    }
    expected_bend = {"id": 1, "kind": "bend", "angle": 90.0, "innerRadius": 2.0, "bendAllowance": 4.523893}
    entry = {
        "call": _input(steps["l"]),
        "expect": {
            "coverage": "pass",
            "artifacts": [{"path": "${outDir}/flat/part.dxf", "role": "dxf", "mediaType": "image/vnd.dxf"}],
            "output": {"thickness": 2.0, "bends": [expected_bend], "readback": {"agrees": True}},
        },
        "outside": _input(steps["sharp"]),
        "slow": _input(steps["zigzag"], check={"material": STEEL, "tooling": TOOLING, "sequence": True}),
    }
    path = folder / "conformance-inputs.json"
    probe = {
        "call": {"command": "probe", "args": []},
        "expect": {"coverage": "pass"},
        "outside": {"command": "probe", "args": ["--words"]},
    }
    path.write_text(json.dumps({METHOD: entry, "cli/run": probe}), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def report(inputs_file: Path):
    return run_conformance(
        COMMAND, manifest=load_manifest(MANIFEST), inputs=load_inputs(inputs_file), timers=GRACE
    )


def _status(report, name: str) -> str:
    return next(case.status for case in report.results if case.name == name)


@pytest.mark.parametrize("name", ["call", "coverage", "cancel", "timeout", "shutdown-in-flight"])
def test_the_kits_call_coverage_cancel_and_timeout_cases_pass(report, name: str) -> None:
    assert _status(report, name) == "pass", report.to_text()


def test_every_other_case_passes_or_is_not_applicable_to_a_provider_that_takes_one_request_at_a_time(
    report,
) -> None:
    statuses = {case.name: case.status for case in report.results}
    assert {name for name, status in statuses.items() if status != "pass"} == {"concurrent"}, report.to_text()
    assert statuses["concurrent"] == "not-applicable"
    assert report.exit_code == 0
