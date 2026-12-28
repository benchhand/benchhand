# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""LMP-0004, the lamp's CadQuery head housing, built by kernel-cadquery for the build123d suite's print readback
(bhn-iradr).

kernel-build123d reads the lamp's print files back, and no environment holds both kernels, so the build123d suite
reads the committed STEPs under ``fixtures/lamp-fdm-cq/``: the fixture's 2.4 mm shade wall, and the 3.0 mm the rc9
smoke's build C sets (bhn-l0vrv). ``test_lmp_0004_builds_to_the_committed_step`` holds each to a fresh build, and
``BENCHHAND_WRITE_FIXTURE=1`` writes them again from it. The build takes a few seconds, so it runs in
the kernel suites (``provider-conformance``), not on a pull request."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

import pytest
from _builds import part
from benchhand_kernel import adapters
from provider_driver import provider
from repo_support import CHECKOUT

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
if SUITE != "cadquery":
    pytest.skip(
        "LMP-0004 is a CadQuery part; the build123d suite reads it back in test_print_readback.py",
        allow_module_level=True,
    )

PART = CHECKOUT / "tests" / "fixtures" / "lamp-fdm" / "parts" / "LMP-0004"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "lamp-fdm-cq"


@pytest.mark.parametrize(
    ("wall", "name"), [(None, "LMP-0004.step"), (3.0, "LMP-0004-wall-3.0.step")], ids=["fixture", "wall-3.0"]
)
def test_lmp_0004_builds_to_the_committed_step(tmp_path: Path, wall: float | None, name: str) -> None:
    project, out, scratch = tmp_path / "project", tmp_path / "out", tmp_path / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    source = (PART / "model.py").read_text(encoding="utf-8")
    parameters = tomllib.loads((PART / "part.toml").read_text(encoding="utf-8"))["parameters"]
    if wall is not None:
        parameters["shade_wall"] = wall
    with provider(project, scratch) as host:
        request = {**part(project, out, "LMP-0004", source), "parameters": parameters}
        built = host.build(out, [request])
    assert [(each["pn"], each["status"]) for each in built.parts] == [("LMP-0004", "pass")]
    step = (out / "parts" / "LMP-0004" / "part.step").read_bytes()
    if os.environ.get("BENCHHAND_WRITE_FIXTURE") == "1":
        FIXTURES.mkdir(parents=True, exist_ok=True)
        (FIXTURES / name).write_bytes(step)
    assert step == (FIXTURES / name).read_bytes()
