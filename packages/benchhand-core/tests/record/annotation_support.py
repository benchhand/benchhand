# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lamp-arm record as the annotation fixture (annotation_fixtures/annotations.yaml) names it, with spec 006's
sourcing on it: the shoulder pins and retaining rings state their purchased-part class, and existing equipment
sits in base_sub, mounted on the base plate by an interface (spec 005, B10 swap)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

MOUNT = "LMP-0090"  # existing equipment: the desk edge the base plate clamps to
CLASSES = {
    "LMP-0005": "bearings_and_shafts",
    "LMP-0006": "bearings_and_shafts",
    "LMP-0007": "bearings_and_shafts",
    "LMP-0011": "retaining",
}
_MOUNT_PART = {
    "PN": MOUNT,
    "rev": "A",
    "title": "Desk edge",
    "material": "Wood",
    "process": "other",
    "finish": "As found",
    "mass_target": None,
    "make_buy": "existing",
    "existing": {
        "dimensions": {
            "status": "known",
            "value": {"lower": 18, "upper": 40, "units": "mm"},
            "basis": "user_declared",
            "sources": [{"kind": "user", "reference": "Desk thickness", "origin": "product owner"}],
        }
    },
}
_MOUNT_INTERFACE = {
    "id": "IF-901",
    "from": "LMP-0001",
    "to": MOUNT,
    "type": "mounting",
    "description": "The base plate clamps to the desk edge",
}


def _edit(path: Path, change: Any) -> None:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _place_mount(document: dict[str, Any]) -> None:
    next(sub for sub in document["subassemblies"] if sub["id"] == "base_sub")["parts"].append(MOUNT)


def sourced(root: Path) -> Path:
    """`root`, a copy of the lamp arm, with each part of CLASSES stating its class and MOUNT placed in base_sub."""
    design = root / "design"
    for pn, purchased in CLASSES.items():
        _edit(
            design / "parts" / pn / "part.yaml",
            lambda part, purchased=purchased: part.update(purchased_class=purchased),
        )
    folder = design / "parts" / MOUNT
    folder.mkdir()
    (folder / "part.yaml").write_text(yaml.safe_dump(_MOUNT_PART, sort_keys=False), encoding="utf-8")
    _edit(design / "assembly.yaml", _place_mount)
    _edit(design / "interfaces.yaml", lambda document: document["interfaces"].append(_MOUNT_INTERFACE))
    return root
