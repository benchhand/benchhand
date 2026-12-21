# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The selection digest and its currency fact (spec 013 FR-001, FR-005, FR-044, FR-053, FR-067, FR-075).

Each test edits the lamp-arm record on disk, as a user's change would, and reads it back through `load_record`.
Ported from the prototype: `test_impact.py` class `Selection` (a colour change, a material profile change, a
confirmation, an assessment of other inputs) and `test_selection.py`
`a_recorded_assessment_goes_stale_when_its_inputs_change`.
"""

from __future__ import annotations

import shutil
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.finding import Severity
from benchhand_core.record.model import Record
from benchhand_core.record.selection.digest import (
    ASSESSMENT_STALE,
    DIGEST_EXCLUDED,
    DIGEST_SCOPE,
    assessment_stale,
    input_digest,
    is_current,
)
from benchhand_core.record.selection.occurrences import placement
from benchhand_core.record.store import load_record

Edit = Callable[[Path], None]
FIRST_PART = "LMP-0001"


def edit_yaml(path: Path, change: Callable[[Any], None]) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def document(root: Path, name: str, change: Callable[[Any], None]) -> None:
    edit_yaml(root / "design" / name, change)


def part(root: Path, change: Callable[[Any], None]) -> None:
    document(root, f"parts/{FIRST_PART}/part.yaml", change)


def selection_yaml(root: Path, change: Callable[[Any], None]) -> None:
    document(root, "manufacturing/selection.yaml", change)


def current_digest(root: Path) -> str:
    return input_digest(load_record(root))


def record_assessment(root: Path, *, confirmed: bool = False) -> str:
    """Record one candidate and an assessment of the record as it is now, confirmed by DR-001 when asked. The
    digest it records is the record's own, so the assessment is current."""

    def write(data: dict[str, Any]) -> None:
        data.update(
            status="confirmed" if confirmed else "assessed",
            assessment={"input_sha256": "0" * 64, "method": "selection 1", "date": "2026-12-10"},
            candidates=[
                {
                    "id": "printed",
                    "title": "Printed lamp arm",
                    "architecture": "printed PETG links",
                    "parts": [
                        {
                            "PN": FIRST_PART,
                            "material_profile": "petg",
                            "route": [{"kind": "fdm", "capability": "h2d"}],
                        }
                    ],
                    "evaluations": [],
                    "pros": ["cheap"],
                    "cons": ["creep unknown"],
                    "tradeoffs": ["speed against evidence"],
                }
            ],
        )
        if confirmed:
            data["assessment"]["decision"] = "DR-001"
            data["recommendation"] = {
                "status": "final",
                "primary": "printed",
                "reasons": ["only candidate"],
                "limits": ["no creep evidence"],
                "what_would_change": ["a stiffer material"],
            }

    selection_yaml(root, write)
    digest = current_digest(root)
    selection_yaml(root, lambda data: data["assessment"].update(input_sha256=digest))
    return digest


@pytest.fixture
def assessed(lamp_arm: Path) -> Path:
    """The lamp-arm record with an assessment recorded on its current inputs."""
    record_assessment(lamp_arm)
    return lamp_arm


@pytest.fixture
def confirmed(lamp_arm: Path) -> Path:
    """The lamp-arm record with the choice confirmed by DR-001, on its current inputs."""
    record_assessment(lamp_arm, confirmed=True)
    return lamp_arm


def test_a_recorded_assessment_is_current_on_the_inputs_it_read(assessed: Path) -> None:
    record = load_record(assessed)
    assert is_current(record) is True
    assert assessment_stale(record) is None


def test_the_currency_fact_is_absent_with_no_assessment(lamp_arm: Path) -> None:
    record = load_record(lamp_arm)
    assert record.manufacturing["selection"].status.value == "not_assessed"  # type: ignore[attr-defined]
    assert is_current(record) is None
    assert assessment_stale(record) is None


def test_the_currency_fact_is_absent_with_no_selection_document(lamp_arm: Path) -> None:
    (lamp_arm / "design/manufacturing/selection.yaml").unlink()
    record = load_record(lamp_arm)
    assert "selection" not in record.manufacturing
    assert is_current(record) is None


def test_a_recorded_assessment_goes_stale_when_its_inputs_change(assessed: Path) -> None:
    """The prototype's case: a requirement's acceptance value changes under a recorded assessment."""

    def change(data: dict[str, Any]) -> None:
        data["requirements"][0]["text"] += ", and the arm holds 55 N"

    document(assessed, "requirements.yaml", change)
    record = load_record(assessed)
    assert is_current(record) is False
    finding = assessment_stale(record)
    assert finding is not None
    assert (finding.code, finding.severity) == (ASSESSMENT_STALE, Severity.error)
    assert finding.path == "design/manufacturing/selection.yaml"
    assert finding.pointer == "/assessment/input_sha256"


def test_an_assessment_of_other_inputs_is_stale_with_no_change_since(assessed: Path) -> None:
    """A recorded digest that never matched these inputs: the oracle's `digest="0" * 64` case. The recorded
    digest is no input, so editing it alone leaves input_digest() unchanged (FR-075)."""
    before = current_digest(assessed)
    selection_yaml(assessed, lambda data: data["assessment"].update(input_sha256="0" * 64))
    record = load_record(assessed)
    assert input_digest(record) == before
    assert is_current(record) is False
    finding = assessment_stale(record)
    assert finding is not None
    assert finding.code == "selection.assessment_stale"


def to_buy(data: dict[str, Any]) -> None:
    """The part becomes bought to its drawing; its intent and route stay as they are."""
    data.update(make_buy="buy", procurement={"mode": "made_to_drawing"})


def test_a_sourcing_change_on_the_same_route_reopens_the_assessment(assessed: Path) -> None:
    """FR-067: a made part that becomes a buy changes what the recommendation proposes (the prototype's
    `make_buy becomes buy`), though its route is unchanged."""
    before = current_digest(assessed)
    part(assessed, to_buy)
    record = load_record(assessed)
    assert input_digest(record) != before
    assert is_current(record) is False


def to_catalog(data: dict[str, Any]) -> None:
    """Starting from the bought-to-drawing part: the same buy is taken as listed, with nothing else changed."""
    data.update(make_buy="buy", procurement={"mode": "catalog"})


def test_a_procurement_mode_change_alone_reopens_the_assessment(assessed: Path) -> None:
    """A catalog buy is no part made on the machining route the record keeps (FR-067): with the part already
    bought to drawing and assessed, changing only the procurement mode makes the assessment stale."""
    part(assessed, to_buy)
    selection_yaml(assessed, lambda data: data["assessment"].update(input_sha256=current_digest(assessed)))
    assert is_current(load_record(assessed)) is True
    before = current_digest(assessed)
    part(assessed, to_catalog)
    record = load_record(assessed)
    assert input_digest(record) != before
    assert is_current(record) is False


def test_a_transparency_change_reopens_the_assessment(assessed: Path) -> None:
    """FR-012: a see-through window gets a not-assessed see_through result and a translucent diffuser none, so
    changing only a part's transparency makes the recorded assessment stale."""
    before = current_digest(assessed)
    part(assessed, lambda data: data.update(transparency="translucent"))
    record = load_record(assessed)
    assert input_digest(record) != before
    assert is_current(record) is False


def test_changing_only_an_occurrence_binding_makes_the_old_assessment_not_current(assessed: Path) -> None:
    """FR-053, critique C1: the ring occurrence is bound to another part and nothing else changes."""
    before = current_digest(assessed)
    document(assessed, "assembly.yaml", lambda data: data["occurrences"][0].update(PN="LMP-0010"))
    record = load_record(assessed)
    assert input_digest(record) != before
    assert is_current(record) is False


def place_base_sub(data: dict[str, Any]) -> None:
    """base_sub, which holds the assembly_zero base plate LMP-0001, is moved 10 mm along x."""
    data["subassemblies"][0]["placement"] = {"translation_mm": [10, 0, 0]}


def nest_in_a_cycle(data: dict[str, Any]) -> None:
    """base_sub and arm_sub each name the other as their parent, and nothing else changes."""
    data["subassemblies"][0]["parent"] = "arm_sub"
    data["subassemblies"][1]["parent"] = "base_sub"


def assert_refused_and_stale(root: Path) -> None:
    """The edit refuses the inventory, so the requirements lose their parts, and the recorded assessment that
    read the accepted inventory is stale."""
    record = load_record(root)
    assert placement(record).inventory.refused is True
    assert is_current(record) is False
    finding = assessment_stale(record)
    assert finding is not None
    assert (finding.code, finding.severity) == ("selection.assessment_stale", Severity.error)


def test_a_placement_only_edit_makes_the_assessment_stale(assessed: Path) -> None:
    """A non-identity placement on the subassembly of an assembly_zero part refuses the inventory's bindings."""
    assert placement(load_record(assessed)).inventory.refused is False
    document(assessed, "assembly.yaml", place_base_sub)
    assert_refused_and_stale(assessed)


def test_a_subassembly_parent_only_edit_makes_the_assessment_stale(assessed: Path) -> None:
    """A cycle of parent links leaves its occurrences with no composed placement, so the inventory is refused."""
    assert placement(load_record(assessed)).inventory.refused is False
    document(assessed, "assembly.yaml", nest_in_a_cycle)
    assert_refused_and_stale(assessed)


def test_a_model_frame_only_edit_makes_the_assessment_stale(assessed: Path) -> None:
    """The ring LMP-0011, placed three times, is modelled assembly_zero instead of part_local."""
    assert placement(load_record(assessed)).inventory.refused is False
    document(assessed, "parts/LMP-0011/part.yaml", lambda data: data.update(model_frame="assembly_zero"))
    assert_refused_and_stale(assessed)


def test_a_colour_change_keeps_the_assessment_current(assessed: Path) -> None:
    before = current_digest(assessed)
    part(assessed, lambda data: data["intent"].update(color="#FF8000"))
    record = load_record(assessed)
    assert input_digest(record) == before
    assert is_current(record) is True


def test_a_material_profile_change_reopens_the_assessment(assessed: Path) -> None:
    before = current_digest(assessed)
    document(assessed, "manufacturing/materials.yaml", lambda data: data["profiles"][0].update(revision=2))
    assert current_digest(assessed) != before
    assert is_current(load_record(assessed)) is False


def test_a_part_intent_material_profile_change_reopens_the_assessment(assessed: Path) -> None:
    part(assessed, lambda data: data["intent"].update(material_profile="petg_carbon"))
    assert is_current(load_record(assessed)) is False


def test_confirming_the_choice_is_no_selection_input(assessed: Path) -> None:
    """The prototype's `test_confirming_the_choice_is_no_selection_input`: the decision, the recommendation and
    the confirmed status are written over an assessed record, and the assessment stays current."""

    def confirm(data: dict[str, Any]) -> None:
        data["status"] = "confirmed"
        data["assessment"]["decision"] = "DR-001"
        data["recommendation"] = {
            "status": "final",
            "primary": "printed",
            "reasons": ["only candidate"],
            "limits": ["no creep evidence"],
            "what_would_change": ["a stiffer material"],
        }

    before = current_digest(assessed)
    selection_yaml(assessed, confirm)
    record = load_record(assessed)
    assert input_digest(record) == before
    assert is_current(record) is True


# Each edit changes the one DIGEST_SCOPE path it is keyed by, and no other.
SCOPE_EDITS: dict[str, Edit] = {
    "product.use_case": lambda root: document(
        root, "product.yaml", lambda d: d["use_case"].update(status="draft")
    ),
    "requirements": lambda root: document(
        root, "requirements.yaml", lambda d: d["requirements"][0].update(text="changed")
    ),
    "interfaces": lambda root: document(
        root, "interfaces.yaml", lambda d: d["interfaces"][0].update(description="changed")
    ),
    "manufacturing.capabilities": lambda root: document(
        root, "manufacturing/capabilities.yaml", lambda d: d["profiles"][0].update(title="changed")
    ),
    "manufacturing.materials": lambda root: document(
        root, "manufacturing/materials.yaml", lambda d: d["profiles"][0].update(revision=2)
    ),
    "manufacturing.selection": lambda root: selection_yaml(
        root, lambda d: d["candidates"][0].update(title="changed")
    ),
    "parts.*.material": lambda root: part(root, lambda d: d.update(material="changed")),
    "parts.*.intent": lambda root: part(root, lambda d: d["intent"].update(material_profile="changed")),
    "parts.*.make_buy": lambda root: part(root, to_buy),
    "parts.*.procurement.mode": lambda root: part(root, to_catalog),
    "parts.*.transparency": lambda root: part(root, lambda d: d.update(transparency="translucent")),
    "parts.*.model_frame": lambda root: part(root, lambda d: d.update(model_frame="part_local")),
    "assembly.occurrences.*.id": lambda root: document(
        root, "assembly.yaml", lambda d: d["occurrences"][0].update(id="ring-changed")
    ),
    "assembly.occurrences.*.PN": lambda root: document(
        root, "assembly.yaml", lambda d: d["occurrences"][0].update(PN="LMP-0010")
    ),
    "assembly.occurrences.*.placement": lambda root: document(
        root, "assembly.yaml", lambda d: d["occurrences"][0]["placement"].update(translation_mm=[0, 0, 22])
    ),
    "assembly.subassemblies.*.id": lambda root: document(
        root, "assembly.yaml", lambda d: d["subassemblies"][0].update(id="changed_sub")
    ),
    "assembly.subassemblies.*.parts": lambda root: document(
        root, "assembly.yaml", lambda d: d["subassemblies"][0]["parts"].pop()
    ),
    "assembly.subassemblies.*.occurrences": lambda root: document(
        root, "assembly.yaml", lambda d: d["subassemblies"][1]["occurrences"].pop()
    ),
    "assembly.subassemblies.*.parent": lambda root: document(
        root, "assembly.yaml", lambda d: d["subassemblies"][1].update(parent="base_sub")
    ),
    "assembly.subassemblies.*.placement": lambda root: document(root, "assembly.yaml", place_base_sub),
}

# Each edit changes the one field DIGEST_EXCLUDED names, on a confirmed choice, and nothing else.
EXCLUDED_EDITS: dict[str, Edit] = {
    "parts.*.intent.color": lambda root: part(root, lambda d: d["intent"].update(color="#FF8000")),
    "manufacturing.selection.status": lambda root: selection_yaml(
        root, lambda d: d.update(status="assessed")
    ),
    "manufacturing.selection.recommendation": lambda root: selection_yaml(
        root, lambda d: d["recommendation"].update(reasons=["a changed reason"])
    ),
    "manufacturing.selection.assessment": lambda root: selection_yaml(
        root, lambda d: d["assessment"].update(method="selection 2", date="2026-12-11", decision="DR-002")
    ),
}


def test_every_scope_path_has_an_edit_that_changes_the_digest(confirmed: Path, tmp_path: Path) -> None:
    """FR-067's rules layer: the list and the edits agree, so a path added to DIGEST_SCOPE needs its case."""
    assert set(SCOPE_EDITS) == set(DIGEST_SCOPE)
    before = current_digest(confirmed)
    for path, edit in SCOPE_EDITS.items():
        root = tmp_path / path
        shutil.copytree(confirmed / "design", root / "design")
        edit(root)
        assert current_digest(root) != before, f"{path} does not change the digest"


def test_every_excluded_field_has_an_edit_that_leaves_the_digest_unchanged(confirmed: Path) -> None:
    assert set(EXCLUDED_EDITS) == set(DIGEST_EXCLUDED)
    before = current_digest(confirmed)
    for path, edit in EXCLUDED_EDITS.items():
        edit(confirmed)
        assert current_digest(confirmed) == before, f"{path} changes the digest"


def test_the_digest_and_the_currency_fact_run_under_50_ms(confirmed: Path, record_property: Any) -> None:
    record: Record = load_record(confirmed)
    elapsed = []
    for _ in range(5):
        start = time.perf_counter()
        input_digest(record)
        is_current(record)
        elapsed.append(time.perf_counter() - start)
    best = min(elapsed)
    record_property("digest_and_is_current_ms", round(best * 1000, 2))
    print(f"input_digest + is_current: best of 5 = {best * 1000:.2f} ms")
    assert best < 0.05
