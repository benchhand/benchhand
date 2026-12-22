# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Setup helpers of the CodSpeed benchmarks: edits of a record copy, made before a benchmark's measured call."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml


def edit_yaml(path: Path, change: Callable[[Any], None]) -> None:
    """Edit a record file as a person would: load it, change it and write it back."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def grow_parts(root: Path, total: int) -> None:
    """The lamp arm grown to `total` parts: LMP-0012 up are copies of the base plate, each with its own model."""
    folder = root / "design" / "parts"
    for number in range(12, total + 1):
        pn = f"LMP-{number:04d}"
        shutil.copytree(folder / "LMP-0001", folder / pn)
        edit_yaml(folder / pn / "part.yaml", lambda data, pn=pn: data.update(PN=pn))
        (folder / pn / "model.py").write_text(f"# {pn}\n", encoding="utf-8")
    edit_yaml(
        root / "design" / "assembly.yaml",
        lambda data: data["subassemblies"][0]["parts"].extend(f"LMP-{n:04d}" for n in range(12, total + 1)),
    )
