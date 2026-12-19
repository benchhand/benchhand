# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures for the profile check: the two reference records, each with a profile recorded at every default."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.record.model import as_json
from benchhand_core.record.profile.questions import applicable
from benchhand_core.record.profile.recorder import Recording, record_profile
from benchhand_core.record.store import read_record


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


@pytest.fixture
def printing(lamp_arm: Path) -> Path:
    """The lamp-arm record, whose parts plan FDM, with its profile recorded at every default."""
    return _recorded(lamp_arm)


@pytest.fixture
def machining(template: Path) -> Path:
    """The project template, which plans no FDM, with its profile recorded at every default."""
    return _recorded(template)
