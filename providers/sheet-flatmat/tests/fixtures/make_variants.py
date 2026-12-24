# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Writes the STEP files of the sheet fixtures' variants that the sheet plugin's checks fail (M3.25), from the models
of ``tests/fixtures/sheet-bracket`` and ``tests/fixtures/sheet-box`` as CadQuery builds them.

Run it in a CadQuery kernel environment (``task kernel-env -- cadquery`` prints its folder): ``<folder>/bin/python
make_variants.py``. It writes each file beside itself. ``BRK-0001.step``, the bracket as it is, was written the same way
and isn't rewritten; ``test_plugin_recordings.py`` unfolds each file with the request the plugin gives it."""

from __future__ import annotations

import importlib.util
import tomllib
from pathlib import Path
from typing import Any

import cadquery as cq

HERE = Path(__file__).resolve().parent
FIXTURES = HERE.parents[3] / "tests" / "fixtures"
VARIANTS: dict[str, tuple[str, dict[str, Any]]] = {
    "BRK-0001-flange4": ("sheet-bracket/parts/BRK-0001", {"flange_height": 4.0}),
    "BRK-0001-hole1": ("sheet-bracket/parts/BRK-0001", {"hole_x": 8.0}),
    "BRK-0001-norelief": ("sheet-bracket/parts/BRK-0001", {"relief_into_base": False}),
    "BOX-0001": ("sheet-box/parts/BOX-0001", {}),
}


def build(folder: str, changed: dict[str, Any]) -> cq.Shape:
    part = FIXTURES / folder
    spec = importlib.util.spec_from_file_location("model", part / "model.py")
    assert spec is not None and spec.loader is not None
    model = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(model)
    parameters = tomllib.loads((part / "part.toml").read_text(encoding="utf-8"))["parameters"]
    return model.build({**parameters, **changed})


def main() -> None:
    for name, (folder, changed) in VARIANTS.items():
        cq.exporters.export(cq.Workplane().add(build(folder, changed)), str(HERE / f"{name}.step"))


if __name__ == "__main__":
    main()
