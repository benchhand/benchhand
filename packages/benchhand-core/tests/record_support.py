# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A prototype record, converted for a test: the two reference records at record_version 3 under design/.

record migrate went in M5.7 slice (d), so a conversion is no longer computed. `record/converted/<name>/` holds the
files the last migrate dry run changed, frozen from its output at the slice's base. `convert` copies the prototype
`hw/` record to `design/` of the test project and lays those files over it, which gives the tree that dry run wrote.
Each tree's digest is recorded below, and a conversion whose tree differs fails the test, so an edit of a frozen
file, or of the reference record under it, shows here. Only the two reference records convert. Slices (f) and (g)
delete these trees with the v3 YAML record.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from benchhand_core.record import documents
from repo_support import CHECKOUT

CONVERTED = Path(__file__).resolve().parent / "record" / "converted"
LAMP_ARM_HW = CHECKOUT / "reference" / "examples" / "lamp-arm" / "hw"
TEMPLATE_HW = CHECKOUT / "reference" / "skills" / "cad-record" / "assets" / "project-template" / "hw"

FROZEN = {
    LAMP_ARM_HW.resolve(): ("lamp-arm", "1733043cd0ca9b22630254481f311b6fc40360194ff61de977b35cf2c1d260de"),
    TEMPLATE_HW.resolve(): (
        "project-template",
        "cc102d352fac578abd5365085ec07c29edd1d8e3cc91d919af4b651395b4dde1",
    ),
}
"""Each reference record's frozen conversion: its folder under `CONVERTED` and the digest of the tree it gives."""


def tree_digest(folder: Path) -> str:
    """One SHA-256 over every file under `folder`: its relative path and its bytes, in path order."""
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(folder).as_posix().encode("utf-8") + b"\0")
            digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


def convert(source_hw: Path, root: Path) -> Path:
    """Write the reference record at `source_hw`, converted, to `root`/design; return that folder. Any other source
    fails the test, since no conversion is computed."""
    frozen = FROZEN.get(source_hw.resolve())
    assert frozen is not None, f"{source_hw} has no frozen conversion; only the two reference records convert"
    name, expected = frozen
    design = root / documents.DESIGN
    shutil.copytree(source_hw, design)
    shutil.copytree(CONVERTED / name, design, dirs_exist_ok=True)
    assert tree_digest(design) == expected, (
        f"the converted {name} tree changed; its digest is recorded in {__file__}"
    )
    return design
