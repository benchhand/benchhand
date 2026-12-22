# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Helpers the kernel suites share for a ``parts`` request: a project folder with models, the request for each part
and one build through the real provider (``provider_driver.py``)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import adapters
from provider_driver import Result, provider

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)

IMPORTS = {"cadquery": "import cadquery as cq\n", "build123d": "from build123d import Box\n"}
SHAPES = {"cadquery": "cq.Workplane('XY').box(10, 20, 30)", "build123d": "Box(10, 20, 30)"}


def model_source(statements: str = "", imports: str = "") -> str:
    """A ``model.py`` whose ``build`` runs ``statements`` and returns a 10 by 20 by 30 box."""
    body = "".join(f"    {line}\n" for line in statements.splitlines())
    return f"{IMPORTS[SUITE]}{imports}\nPARAMS = {{}}\n\n\ndef build(params):\n{body}    return {SHAPES[SUITE]}\n"


def part(project: Path, out: Path, pn: str, source: str) -> dict[str, Any]:
    """A ``KernelPartRequest`` for ``source`` as ``project/parts/<pn>/model.py``, with its files under
    ``out/parts/<pn>/`` as the host makes them."""
    model = project / "parts" / pn / "model.py"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_text(source, encoding="utf-8")
    folder = out / "parts" / pn
    folder.mkdir(parents=True, exist_ok=True)
    return {
        "pn": pn,
        "model": str(model),
        "kernel": SUITE,
        "outputs": {
            "step": str(folder / "part.step"),
            "glb": str(folder / "part.glb"),
            "record": str(folder / "build.json"),
        },
        "expectedSolids": 1,
    }


def build(base: Path, sources: dict[str, str], workers: int = 1) -> tuple[Path, Result, bytes]:
    """Build ``sources`` (part number to model source) in one provider, under ``base``: the out folder, the result
    of the request and everything the provider wrote to standard error."""
    project, out, scratch = base / "project", base / "out", base / "tmp"
    for folder in (project, scratch):
        folder.mkdir(parents=True)
    with provider(project, scratch) as host:
        result = host.build(out, [part(project, out, pn, text) for pn, text in sources.items()], workers)
    return out, result, host.stderr
