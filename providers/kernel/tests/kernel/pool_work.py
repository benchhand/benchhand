# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The work function of ``test_pool.py``'s pools: what a kernel provider's worker does with one part, short of the
record and the GLB (K4a): it loads the part's model through the kernel's adapter and writes its STEP file. Each
worker imports it by name, so it sits beside the tests."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from benchhand_kernel import adapters


def _export(kernel: str, shape: Any, path: Path) -> None:
    if kernel == "build123d":
        import build123d as bd

        bd.export_step(shape, str(path))
    else:
        import cadquery as cq

        cq.exporters.export(shape, str(path))


def build_part(request: dict[str, Any]) -> dict[str, Any]:
    """Build the model at ``request['model']`` and write ``request['step']``; say where it ran."""
    kernel = request["kernel"]
    shape = adapters.adapter_for(kernel).load_shape(Path(request["model"]))
    step = Path(request["step"])
    step.parent.mkdir(parents=True, exist_ok=True)
    _export(kernel, shape, step)
    return {"cwd": os.getcwd(), "step": str(step)}
