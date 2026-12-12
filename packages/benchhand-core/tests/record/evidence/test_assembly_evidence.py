# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fingerprints of assembly steps (spec 006 B5, research R8 and R19): `instructions` enters no domain
(FR-027), a retaining step's change stales the placed part's evidence (FR-020), and a part a `tool_access` entry
cites as `envelope_part` joins the step's access evidence and not its order evidence (FR-053). Each through the
production fingerprints and staleness rules, on the lamp-arm record as the evidence assessment reads it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record.evidence import fingerprints as fp

from .test_item_subjects import GOLDEN, Fingerprints, _current, _edit

PLACE = "op:seat_washer"
FASTEN = "op:tighten_cap"
TOOL_PART = "LMP-0003"
# Two steps the lamp-arm record doesn't hold: a `fasten` of LMP-0006 into LMP-0002, and a `place` of LMP-0007 into
# LMP-0004 that the fasten retains. LMP-0003 belongs to neither, and press_head_pin names it.
TIGHTEN = {
    "id": "tighten_cap",
    "kind": "fasten",
    "part": "LMP-0006",
    "into": "LMP-0002",
    "direction": [1, 0, 0],
    "acceptance": {"kind": "seated", "features": ["cap_face", "boss_face"]},
}
SEAT = {
    "id": "seat_washer",
    "kind": "place",
    "part": "LMP-0007",
    "into": "LMP-0004",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "seated", "features": ["washer_face", "seat_face"]},
    "retained_by": ["tighten_cap"],
}
TOOL = {"tool": "1.5 mm hex key", "approach": [1, 0, 0], "envelope_part": TOOL_PART}


def _add_steps(data: Any) -> None:
    data["operations"] += [TIGHTEN, SEAT]


def _step(data: Any, ident: str) -> dict[str, Any]:
    return next(op for op in data["operations"] if op["id"] == ident)


def _staleness(family: str, key: str, before: Fingerprints, after: Fingerprints) -> tuple[str, ...]:
    """The domains in which evidence of `family` is stale against `after`, when it recorded the domains the family
    declares of the subject as it stood in `before`."""
    declared = fp.family_domains(family)
    entry = {
        "obligation": f"{family}@{key}",
        "fingerprints": {d: v for d, v in before[key].items() if d in declared},
    }
    return fp.evidence_staleness(entry, after[key])


def _changed_steps(before: Fingerprints, after: Fingerprints) -> dict[str, tuple[str, ...]]:
    return {k: v for k, v in fp.changed_domains(before, after).items() if k.startswith("op:")}


@pytest.fixture
def steps(built: tuple[Path, str]) -> Path:
    root, _ = built
    _edit(root, "assembly.yaml", _add_steps)
    return root


@pytest.mark.parametrize("family", ["assembly.order", "assembly.access"])
def test_a_change_to_a_retaining_fasten_stales_the_placed_parts_evidence(steps: Path, family: str) -> None:
    """US2 scenario 5."""
    before = _current(steps, item_subjects=False)
    _edit(steps, "assembly.yaml", lambda data: _step(data, "tighten_cap").update(direction=[0, 1, 0]))
    after = _current(steps, item_subjects=False)
    assert _staleness(family, PLACE, before, after) == ("interface",)
    assert _staleness(family, FASTEN, before, after) == ("interface",)


def test_a_change_to_an_unrelated_step_leaves_the_placed_parts_evidence_fresh(steps: Path) -> None:
    before = _current(steps, item_subjects=False)
    _edit(steps, "assembly.yaml", lambda data: _step(data, "ring_base").update(direction=[0, 0, -1]))
    after = _current(steps, item_subjects=False)
    assert after["op:ring_base"] != before["op:ring_base"]
    assert after[PLACE] == before[PLACE]


def test_an_instructions_only_change_changes_no_fingerprint(steps: Path) -> None:
    """US8 scenario 2 and FR-027: on every step, the retaining one included."""
    before = _current(steps, item_subjects=False)
    words = ["Hold the collar while tightening."]
    _edit(steps, "assembly.yaml", lambda data: [op.update(instructions=words) for op in data["operations"]])
    assert _current(steps, item_subjects=False) == before
    assert _current(steps, item_subjects=True) == _current(steps, item_subjects=True)
    _edit(steps, "assembly.yaml", lambda data: _step(data, "tighten_cap").update(instructions=["Then stop."]))
    assert _current(steps, item_subjects=False) == before


def _cite_tool_part(data: Any) -> None:
    _step(data, "tighten_cap")["tool_access"] = [TOOL]


def _change_tool_geometry(root: Path) -> None:
    """The tool part's model source changes: its geometry domain, and nothing else of it."""
    with (root / "design" / "parts" / TOOL_PART / "model.py").open("a", encoding="utf-8") as model:
        model.write("\n# the tool grew\n")


def test_a_cited_tool_parts_geometry_stales_the_steps_access_evidence_only(steps: Path) -> None:
    """FR-053: no record edit, and the order evidence of the same step stays fresh."""
    _edit(steps, "assembly.yaml", _cite_tool_part)
    before = _current(steps, item_subjects=False)
    _change_tool_geometry(steps)
    after = _current(steps, item_subjects=False)
    changed = _changed_steps(before, after)
    assert changed[FASTEN] == ("geometry",)
    assert PLACE not in changed
    assert _staleness("assembly.access", FASTEN, before, after) == ("geometry",)
    assert _staleness("assembly.order", FASTEN, before, after) == ()


def test_the_lamp_arm_fingerprints_are_unchanged(built: tuple[Path, str]) -> None:
    root, _ = built
    found = _current(root, item_subjects=False)
    assert {key: fp.digest(domains) for key, domains in found.items()} == GOLDEN
