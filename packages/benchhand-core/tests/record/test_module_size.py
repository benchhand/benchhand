# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Code health C (bhn-43eli): the record modules that were split along their sections stay split.

assembly_steps.py (3,062 lines), fingerprints.py (1,622) and evidence/reader.py (1,398) kept their public names
and gave their sections to the modules of `rules/steps/`, `evidence/fingerprinting/` and `evidence/reading/`.
"""

from __future__ import annotations

from pathlib import Path

RECORD = Path(__file__).resolve().parents[2] / "src" / "benchhand_core" / "record"
MAX_LINES = 600

SPLIT = {
    "rules/assembly_steps.py": "rules/steps",
    "evidence/fingerprints.py": "evidence/fingerprinting",
    "evidence/reader.py": "evidence/reading",
}


def _modules() -> list[Path]:
    found: list[Path] = []
    for facade, folder in SPLIT.items():
        found.append(RECORD / facade)
        found.extend(sorted((RECORD / folder).glob("*.py")))
    return found


def test_each_split_module_is_under_the_size_limit() -> None:
    lines = {
        path.relative_to(RECORD).as_posix(): len(path.read_text("utf-8").splitlines()) for path in _modules()
    }
    assert {name: count for name, count in lines.items() if count >= MAX_LINES} == {}
