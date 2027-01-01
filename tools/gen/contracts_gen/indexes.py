# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The import indexes of the TypeSpec sources: ``contracts/<area>/main.tsp`` and the import block of
``contracts/main.tsp`` (bhn-nmbtp).

TypeSpec has no glob import, so each index lists its files. An area is a folder directly below ``contracts/``
with a ``.tsp`` file; its index imports every other ``.tsp`` file of the folder, in name order, and the root
imports every area's index, in name order. A file in a folder below an area, such as
``provider/protocol/kernel/build.tsp``, is a part of a contract, which the contract's own file imports. So a new
contract needs no hand import: ``task contracts`` writes the indexes before it compiles, and the drift check
fails when one is stale.
"""

from __future__ import annotations

from pathlib import Path

from .sources import GENERATED_NOTICE, TYPESPEC_SUFFIX

INDEX = "main.tsp"
_IMPORT = 'import "'
_HEADER = "// SPDX-FileCopyrightText: 2026 Sjors Robroek\n//\n// SPDX-License-Identifier: MPL-2.0\n"


class IndexSourceError(Exception):
    """The root index has hand-written lines after its import block, which a regeneration would drop."""


def _areas(contracts_dir: Path) -> dict[str, list[str]]:
    """Each area's contract files, by area name, both in name order."""
    areas: dict[str, list[str]] = {}
    for folder in sorted(p for p in contracts_dir.iterdir() if p.is_dir() and p.name != "node_modules"):
        files = sorted(p.name for p in folder.glob(f"*{TYPESPEC_SUFFIX}") if p.is_file() and p.name != INDEX)
        if files:
            areas[folder.name] = files
    return areas


def _imports(names: list[str]) -> str:
    return "".join(f'{_IMPORT}./{name}";\n' for name in names)


def render_area_index(area: str, files: list[str]) -> str:
    return (
        f"{_HEADER}\n// The {area} contracts, one file each, in name order. contracts/main.tsp imports this file.\n"
        f"// {GENERATED_NOTICE}\n\n{_imports(files)}"
    )


def _root_files(contracts_dir: Path) -> list[str]:
    """The ``.tsp`` files directly below ``contracts/`` other than the index, such as ``id-prefix.tsp``, in name
    order. They hold declarations the contracts share and are no contract of their own."""
    return sorted(
        p.name for p in contracts_dir.glob(f"*{TYPESPEC_SUFFIX}") if p.is_file() and p.name != INDEX
    )


def render_root_index(text: str, root_files: list[str], areas: list[str]) -> str:
    """``text``, the root index, with its import block replaced by one import of each root file, then of each
    area's index."""
    lines = text.splitlines(keepends=True)
    first = next((i for i, line in enumerate(lines) if line.startswith(_IMPORT)), len(lines))
    kept = [line for line in lines[first:] if line.strip() and not line.startswith(_IMPORT)]
    if kept:
        raise IndexSourceError(
            f"{INDEX}: {kept[0].strip()!r} follows the import block, which tools/gen writes"
        )
    prefix = "".join(lines[:first])
    return prefix + _imports([*root_files, *(f"{area}/{INDEX}" for area in areas)])


def expected_indexes(contracts_dir: Path) -> dict[Path, str]:
    """The text of every index, by its path relative to ``contracts_dir``."""
    areas = _areas(contracts_dir)
    expected = {Path(area) / INDEX: render_area_index(area, files) for area, files in areas.items()}
    root = (contracts_dir / INDEX).read_text(encoding="utf-8")
    expected[Path(INDEX)] = render_root_index(root, _root_files(contracts_dir), list(areas))
    return expected


def _stale_area_indexes(contracts_dir: Path, expected: dict[Path, str]) -> list[Path]:
    """Each area index whose folder holds no contract any more."""
    return sorted(
        path.relative_to(contracts_dir)
        for path in contracts_dir.glob(f"*/{INDEX}")
        if path.relative_to(contracts_dir) not in expected and path.parent.name != "node_modules"
    )


def write_indexes(contracts_dir: Path) -> None:
    """Write every index of ``contracts_dir``, and delete the index of a folder with no contract left."""
    expected = expected_indexes(contracts_dir)
    for stale in _stale_area_indexes(contracts_dir, expected):
        (contracts_dir / stale).unlink()
    for rel, text in expected.items():
        target = contracts_dir / rel
        if not target.is_file() or target.read_text(encoding="utf-8") != text:
            target.write_text(text, encoding="utf-8")


def index_drift(contracts_dir: Path, shown_as: str) -> list[str]:
    """The indexes of ``contracts_dir`` that differ from the generated ones, as ``<status> <path>`` lines with
    the paths below ``shown_as``."""
    expected = expected_indexes(contracts_dir)
    lines = [f"extra    {shown_as}/{rel.as_posix()}" for rel in _stale_area_indexes(contracts_dir, expected)]
    for rel, text in sorted(expected.items()):
        target = contracts_dir / rel
        if not target.is_file():
            lines.append(f"missing  {shown_as}/{rel.as_posix()}")
        elif target.read_text(encoding="utf-8") != text:
            lines.append(f"changed  {shown_as}/{rel.as_posix()}")
    return lines
