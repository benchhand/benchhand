# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fingerprints of assembly steps (spec 006 B5, research R8 and R19): `instructions` enters no domain
(FR-027), a retaining step's change stales the placed part's evidence (FR-020), and a part a `tool_access` entry
cites as `envelope_part` joins the step's access evidence and not its order evidence (FR-053). Each through the
production assessment of the lamp-arm record: qualified ledger evidence, and a sealed packet's outcomes, judged
against the record as it stands now."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.guidelines import with_guideline_digests
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.evidence.view import view
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record

from .conftest import WritePacket, build
from .test_evidence import ledger_entry, packet, write_ledger
from .test_item_subjects import GOLDEN, STEP, Fingerprints, _current, _edit, _give_step, _write_bytes

PLACE = "op:seat_washer"
FASTEN = "op:tighten_cap"
TOOL_PART = "LMP-0003"
BOUGHT_TOOL_PART = "LMP-0010"
ORDER = "assembly.order"
ACCESS = "assembly.access"
LEVELS = {ORDER: "process_planned", ACCESS: "geometrically_manufacturable"}
# Two steps the lamp-arm record doesn't hold: a `place` of LMP-0007 into LMP-0004, and, after it, the `fasten` of
# LMP-0006 into LMP-0002 that retains it (FR-018: a retainer comes after the placement). LMP-0003 and LMP-0010
# belong to neither step, and press_head_pin names LMP-0003.
SEAT = {
    "id": "seat_washer",
    "kind": "place",
    "part": "LMP-0007",
    "into": "LMP-0004",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "seated", "features": ["washer_face", "seat_face"]},
    "retained_by": ["tighten_cap"],
}
TIGHTEN = {
    "id": "tighten_cap",
    "kind": "fasten",
    "part": "LMP-0006",
    "into": "LMP-0002",
    "direction": [1, 0, 0],
    "acceptance": {"kind": "seated", "features": ["cap_face", "boss_face"]},
}
TOOL = {"tool": "1.5 mm hex key", "approach": [1, 0, 0], "envelope_part": TOOL_PART}
BOUGHT_TOOL = {**TOOL, "envelope_part": BOUGHT_TOOL_PART}


def _add_steps(data: Any) -> None:
    data["operations"] += [SEAT, TIGHTEN]


def _step(data: Any, ident: str) -> dict[str, Any]:
    return next(op for op in data["operations"] if op["id"] == ident)


def _cite(*tools: dict[str, Any]) -> Any:
    return lambda data: _step(data, "tighten_cap").update(tool_access=list(tools))


def _grow(root: Path, pn: str) -> None:
    """The model source of `pn` changes: its geometry domain, and nothing else of it."""
    with (root / "design" / "parts" / pn / "model.py").open("a", encoding="utf-8") as model:
        model.write("\n# the part grew\n")


@pytest.fixture
def steps(built: tuple[Path, str]) -> Path:
    root, _ = built
    _edit(root, "assembly.yaml", _add_steps)
    return root


def _recorded(root: Path, key: str, family: str) -> dict[str, str]:
    """The fingerprints a producer records for evidence of `family` on step `key`, as the assessment reads them."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    current = fp.with_cited_files(with_guideline_digests(view(record), built.guidelines), built.files)
    placed, _ = inventory(record.assembly, record.parts)
    subject = {"assembly_operation": key.removeprefix("op:")}
    return fp.fingerprints(current, placed, subject, built.current_geometry, family)


def _entries(root: Path, sha: str, *obligations: tuple[str, str]) -> None:
    """A qualified ledger pass of each (family, step key) of `obligations` on v1, with the fingerprints of its
    family now."""
    write_ledger(
        root,
        *(
            ledger_entry(
                root,
                sha,
                id=f"EV-{number:03d}",
                obligation=f"{family}@{key}",
                subject={"assembly_operation": key.removeprefix("op:")},
                level=LEVELS[family],
                configuration={"version": "v1", "manifest_sha256": sha},
                fingerprints=_recorded(root, key, family),
            )
            for number, (family, key) in enumerate(obligations, 1)
        ),
    )


def _assessed(root: Path) -> dict[str, tuple[str, list[str]]]:
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    result = assess(record, built, date(2026, 6, 1)).model_dump(mode="json", exclude_none=True)
    return {s["obligation"]["id"]: (s["result"], s.get("reasons", [])) for s in result["statuses"]}


def _results(root: Path, *obligations: str) -> dict[str, str]:
    found = _assessed(root)
    return {ident: found[ident][0] for ident in obligations}


@pytest.mark.parametrize("family", [ORDER, ACCESS])
def test_a_change_to_a_retaining_fasten_stales_the_placed_parts_evidence(
    steps: Path, built: tuple[Path, str], family: str
) -> None:
    """US2 scenario 5: the placed step's evidence is stale in `interface`, the retainer's own too."""
    _, sha = built
    _entries(steps, sha, (family, PLACE), (family, FASTEN))
    ids = (f"{family}@{PLACE}", f"{family}@{FASTEN}")
    assert _results(steps, *ids) == {ids[0]: "pass", ids[1]: "pass"}
    _edit(steps, "assembly.yaml", lambda data: _step(data, "tighten_cap").update(direction=[0, 1, 0]))
    found = _assessed(steps)
    assert found[ids[0]] == ("stale", ["EV-001 relied on interface that changed"])
    assert found[ids[1]] == ("stale", ["EV-002 relied on interface that changed"])


def test_a_change_to_an_unrelated_step_leaves_the_placed_parts_evidence_fresh(
    steps: Path, built: tuple[Path, str]
) -> None:
    _, sha = built
    _entries(steps, sha, (ORDER, PLACE))
    _edit(steps, "assembly.yaml", lambda data: _step(data, "ring_base").update(direction=[0, 0, -1]))
    assert _results(steps, f"{ORDER}@{PLACE}") == {f"{ORDER}@{PLACE}": "pass"}


@pytest.mark.parametrize(
    ("step", "pn"),
    [
        (FASTEN, "LMP-0006"),  # the operated part
        (FASTEN, "LMP-0002"),  # the part it goes into
        (PLACE, "LMP-0006"),  # a part only the retaining step names
        (PLACE, "LMP-0002"),  # the part only the retaining step goes into
    ],
)
def test_a_step_or_retaining_parts_geometry_stales_order_and_access_evidence(
    steps: Path, built: tuple[Path, str], step: str, pn: str
) -> None:
    """FR-020, FR-053: the geometry of a part the step, or a step that retains it, names is read by both families;
    a retainer-only endpoint proves the retaining step's parts are members of the placed step."""
    _, sha = built
    _edit(steps, "assembly.yaml", _cite(TOOL))
    before = _current(steps, item_subjects=False)
    _entries(steps, sha, (ORDER, step), (ACCESS, step))
    ids = (f"{ORDER}@{step}", f"{ACCESS}@{step}")
    assert _results(steps, *ids) == {ids[0]: "pass", ids[1]: "pass"}
    _grow(steps, pn)
    assert _current(steps, item_subjects=False)[step]["geometry"] != before[step]["geometry"]
    found = _assessed(steps)
    assert found[ids[0]] == ("stale", ["EV-001 relied on geometry that changed"])
    assert found[ids[1]] == ("stale", ["EV-002 relied on geometry that changed"])


def test_a_cited_envelope_parts_geometry_stales_the_steps_access_evidence_only(
    steps: Path, built: tuple[Path, str]
) -> None:
    """FR-053: no record edit, the order evidence of the same step stays fresh and the step's own fingerprints
    don't move."""
    _, sha = built
    _edit(steps, "assembly.yaml", _cite(TOOL))
    before = _current(steps, item_subjects=False)
    _entries(steps, sha, (ORDER, FASTEN), (ACCESS, FASTEN))
    _grow(steps, TOOL_PART)
    after = _current(steps, item_subjects=False)
    assert fp.changed_domains(before, after)[TOOL_PART] == ("geometry",)
    assert after[FASTEN] == before[FASTEN]
    found = _assessed(steps)
    assert found[f"{ORDER}@{FASTEN}"] == ("pass", ["EV-001 process_planned pass"])
    assert found[f"{ACCESS}@{FASTEN}"] == ("stale", ["EV-002 relied on geometry that changed"])


def test_a_cited_bought_parts_step_bytes_stale_the_steps_access_evidence_only(
    steps: Path, built: tuple[Path, str]
) -> None:
    """FR-053: the cited part's STEP is part of its geometry in the access projection; its bytes change with no
    record edit."""
    _, sha = built
    _give_step(steps, _write_bytes(steps, STEP, b"ISO-10303-21; lampholder A\n"))
    _edit(steps, "assembly.yaml", _cite(BOUGHT_TOOL))
    _entries(steps, sha, (ORDER, FASTEN), (ACCESS, FASTEN))
    ids = (f"{ORDER}@{FASTEN}", f"{ACCESS}@{FASTEN}")
    assert _results(steps, *ids) == {ids[0]: "pass", ids[1]: "pass"}
    _write_bytes(steps, STEP, b"ISO-10303-21; lampholder B\n")
    found = _assessed(steps)
    assert found[ids[0]] == ("pass", ["EV-001 process_planned pass"])
    assert found[ids[1]] == ("stale", ["EV-002 relied on geometry that changed"])


STALE_SINCE_BUILD = ("stale", ["its inputs changed since the version was built: geometry"])


@pytest.mark.parametrize(
    ("pn", "order", "access"),
    [
        (TOOL_PART, ("pass", ["TST"]), STALE_SINCE_BUILD),  # a cited envelope part: access only
        ("LMP-0006", STALE_SINCE_BUILD, STALE_SINCE_BUILD),  # the operated part
        ("LMP-0002", STALE_SINCE_BUILD, STALE_SINCE_BUILD),  # the part it goes into
    ],
)
def test_a_sealed_outcome_is_stale_by_the_parts_its_family_reads(
    steps: Path,
    write_packet: WritePacket,
    pn: str,
    order: tuple[str, list[str]],
    access: tuple[str, list[str]],
) -> None:
    """The build staleness path: a producer's pass of each family, sealed with the step and its tool part as built,
    is stale once a part its family reads changes: order reads the step's parts, access those and the envelope's."""
    _edit(steps, "assembly.yaml", _cite(TOOL))
    sha = build(steps)
    ids = (f"{ORDER}@{FASTEN}", f"{ACCESS}@{FASTEN}")
    write_packet(steps, "assembly", packet(steps, {ids[0]: "pass", ids[1]: "pass"}), sha)
    assert _results(steps, *ids) == {ids[0]: "pass", ids[1]: "pass"}
    _grow(steps, pn)
    found = _assessed(steps)
    assert (found[ids[0]], found[ids[1]]) == (order, access)


def test_an_instructions_only_change_changes_no_fingerprint(steps: Path) -> None:
    """US8 scenario 2 and FR-027: on every step, the retaining one included, the item subjects' too."""
    before, items = _current(steps, item_subjects=False), _current(steps, item_subjects=True)
    words = ["Hold the collar while tightening."]
    _edit(steps, "assembly.yaml", lambda data: [op.update(instructions=words) for op in data["operations"]])
    assert _current(steps, item_subjects=False) == before
    assert _current(steps, item_subjects=True) == items
    _edit(steps, "assembly.yaml", lambda data: _step(data, "tighten_cap").update(instructions=["Then stop."]))
    assert _current(steps, item_subjects=False) == before
    assert _current(steps, item_subjects=True) == items


def test_the_lamp_arm_fingerprints_are_unchanged(built: tuple[Path, str]) -> None:
    root, _ = built
    found: Fingerprints = _current(root, item_subjects=False)
    assert {key: fp.digest(domains) for key, domains in found.items()} == GOLDEN
