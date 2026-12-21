# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures for the profile check: the two reference records, each with a profile recorded at every default."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from benchhand_core.record import documents
from benchhand_core.record.model import as_json, profile_digest
from benchhand_core.record.profile.questions import applicable
from benchhand_core.record.profile.recorder import Recording, record_profile
from benchhand_core.record.store import read_record


def approve_answers(root: Path) -> None:
    """Stamp the decision the profile of `root` cites with the digest of the answers the product holds now, as a
    recording of those answers would (record/decision 2.4.0, `subject_digest`). A case that edits a recorded profile
    to reach another finding judges the edited answers as approved, not as stale (`profile.decision_stale`, which
    test_check covers). A product that doesn't read, or a decision that binds no profile, stays as it is."""
    read = read_record(root)
    profile = read.product.flow.profile if read.product is not None else None
    decision = read.decisions.get(profile.decision or "") if profile is not None else None
    if decision is None or read.product is None:
        return
    file = root / documents.decision_path(decision.file_name)
    line = f'subject_digest: "{profile_digest(as_json(read.product))}"'
    text, count = re.subn(
        r"^subject_digest: .*$", line, file.read_text(encoding="utf-8"), count=1, flags=re.M
    )
    if count:
        file.write_text(text, encoding="utf-8")


def _recorded(root: Path) -> Path:
    """`root` with its profile recorded by the recorder, every applicable default accepted."""
    read = read_record(root)
    assert read.product is not None
    parts = {pn: as_json(part) for pn, part in read.parts.items()}
    fields = [
        item.pointer for question in applicable(as_json(read.product), parts) for item in question.fields
    ]
    result = record_profile(root, Recording(accepted=fields))
    assert (result.refused, result.findings) == (False, [])
    return root


@pytest.fixture(scope="session")
def recorded_projects(
    migrated_trees: dict[str, Path], tmp_path_factory: pytest.TempPathFactory
) -> dict[str, Path]:
    """Each reference record with its profile recorded, once per session; tests take a copy."""
    base = tmp_path_factory.mktemp("recorded-profile")
    projects = {}
    for name in ("lamp-arm", "template"):
        shutil.copytree(migrated_trees[name], base / name / "design")
        projects[name] = _recorded(base / name)
    return projects


@pytest.fixture
def printing(tmp_path: Path, recorded_projects: dict[str, Path]) -> Path:
    """The lamp-arm record, whose parts plan FDM, with its profile recorded at every default."""
    root = tmp_path / "lamp-arm"
    shutil.copytree(recorded_projects["lamp-arm"], root)
    return root


@pytest.fixture
def machining(tmp_path: Path, recorded_projects: dict[str, Path]) -> Path:
    """The project template, which plans no FDM, with its profile recorded at every default."""
    root = tmp_path / "template"
    shutil.copytree(recorded_projects["template"], root)
    return root
