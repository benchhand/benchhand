# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""LMP-0004, the lamp's CadQuery head housing, built by kernel-cadquery for the build123d suite's print readback
(bhn-iradr).

kernel-build123d reads the lamp's print files back, and no environment holds both kernels, so the build123d suite
reads the committed STEP under ``fixtures/lamp-fdm-cq/``. ``test_lmp_0004_builds_to_the_committed_step`` holds it to
a fresh build, and ``BENCHHAND_WRITE_FIXTURE=1`` writes it again from it. The build takes a few seconds, so it runs in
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
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "lamp-fdm-cq" / "LMP-0004.step"


def test_lmp_0004_builds_to_the_committed_step(tmp_path: Path) -> None:
    project, out, scratch = tmp_path / "project", tmp_path / "out", tmp_path / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    source = (PART / "model.py").read_text(encoding="utf-8")
    parameters = tomllib.loads((PART / "part.toml").read_text(encoding="utf-8"))["parameters"]
    with provider(project, scratch) as host:
        request = {**part(project, out, "LMP-0004", source), "parameters": parameters}
        built = host.build(out, [request])
    assert [(each["pn"], each["status"]) for each in built.parts] == [("LMP-0004", "pass")]
    step = (out / "parts" / "LMP-0004" / "part.step").read_bytes()
    if os.environ.get("BENCHHAND_WRITE_FIXTURE") == "1":
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_bytes(step)
    assert step == FIXTURE.read_bytes()
