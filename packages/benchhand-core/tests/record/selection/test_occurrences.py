# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The typed-record reader and the shared occurrence resolver (spec 013 FR-014, FR-025; IR-068, IR-080).

Each test edits the lamp-arm record on disk, as a user's change would, and reads it back through `read_typed`.
The record places LMP-0011 three times, at @ring-base, @ring-elbow and @ring-head, and every other part once.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.finding import Severity
from benchhand_core.record.rules.assembly import Inventory, Occurrence
from benchhand_core.record.selection.occurrences import (
    OCCURRENCE_UNRESOLVED,
    Placement,
    RequirementParts,
    occurrence_of,
    placement,
    requirement_parts,
)
from benchhand_core.record.selection.reader import read_typed

RING = "LMP-0011"
REQUIREMENTS = "design/requirements.yaml"
INTERFACES = "design/interfaces.yaml"
ASSEMBLY = "design/assembly.yaml"
SELECTION = "design/manufacturing/selection.yaml"


def edit_yaml(path: Path, change: Callable[[Any], None]) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def requirement(root: Path, number: int, change: Callable[[dict[str, Any]], None]) -> None:
    edit_yaml(root / REQUIREMENTS, lambda data: change(data["requirements"][number]))


def parts_of(root: Path) -> RequirementParts:
    read = read_typed(root)
    assert read.record is not None, read.findings
    record = read.record
    return requirement_parts(record.requirements, record.interfaces, placement(record))


def test_a_requirement_on_an_occurrence_keeps_its_requirement(lamp_arm: Path) -> None:
    """IR-068, selection side: a subject that names a part by occurrence still puts its requirement on the part."""
    requirement(lamp_arm, 0, lambda item: item.update(subjects=[{"PN": RING, "occurrence": "@ring-elbow"}]))
    requirement(lamp_arm, 1, lambda item: item.update(subjects=[{"PN": "LMP-0002"}]))

    found = parts_of(lamp_arm)

    assert found.findings == ()
    assert found.parts["REQ-001"] == (RING,)
    assert found.parts["REQ-002"] == ("LMP-0002",)
    assert found.parts["REQ-003"] == ()


def clearance(pair: list[str]) -> dict[str, Any]:
    return {
        "id": "IF-090",
        "from": "base_sub",
        "to": "lower_link",
        "type": "clearance",
        "description": "keep the ring clear of the lower link",
        "pair": pair,
        "min_clearance_mm": 1.0,
    }


def test_a_requirement_on_an_interface_keeps_the_parts_of_its_occurrence_pair(lamp_arm: Path) -> None:
    """IR-068: an interface named by occurrence keeps its requirement, on the parts its pair resolves to."""
    edit_yaml(
        lamp_arm / INTERFACES, lambda data: data["interfaces"].append(clearance(["@ring-elbow", "LMP-0002"]))
    )
    requirement(lamp_arm, 0, lambda item: item.update(subjects=[{"interface": "IF-090"}]))

    found = parts_of(lamp_arm)

    assert found.findings == ()
    assert found.parts["REQ-001"] == ("LMP-0002", RING)


def test_an_interface_pair_that_names_no_occurrence_gives_one_finding(lamp_arm: Path) -> None:
    added = len(yaml.safe_load((lamp_arm / INTERFACES).read_text(encoding="utf-8"))["interfaces"])
    edit_yaml(
        lamp_arm / INTERFACES, lambda data: data["interfaces"].append(clearance(["@ring-gone", "LMP-0002"]))
    )
    requirement(lamp_arm, 0, lambda item: item.update(subjects=[{"interface": "IF-090"}]))
    requirement(lamp_arm, 1, lambda item: item.update(subjects=[{"interface": "IF-090"}]))

    found = parts_of(lamp_arm)

    [finding] = found.findings
    assert finding.code == "selection.occurrence_unresolved"
    assert finding.path == INTERFACES
    assert finding.pointer == f"/interfaces/{added}/pair/0"
    assert finding.subject == "@ring-gone"
    assert found.parts["REQ-001"] == ("LMP-0002",)


def test_a_refused_inventory_maps_no_occurrence_and_returns_its_findings(lamp_arm: Path) -> None:
    """A duplicate occurrence id keeps the first definition in the inventory; the refused inventory guesses nothing."""
    edit_yaml(
        lamp_arm / ASSEMBLY, lambda data: data["occurrences"].append({"id": "ring-elbow", "PN": "LMP-0001"})
    )
    requirement(lamp_arm, 0, lambda item: item.update(subjects=[{"PN": RING, "occurrence": "@ring-elbow"}]))
    requirement(lamp_arm, 1, lambda item: item.update(subjects=[{"PN": "LMP-0002"}]))

    found = parts_of(lamp_arm)

    assert all(parts == () for parts in found.parts.values())
    [finding] = found.findings
    assert finding.code == "assembly.occurrence"
    assert finding.message == "occurrence id ring-elbow is used twice"
    assert finding.path == ASSEMBLY


def test_a_requirement_id_held_by_two_rows_maps_no_part_and_gives_one_finding(lamp_arm: Path) -> None:
    """The later row does not overwrite the earlier one, and the earlier one does not stand for both."""
    requirement(lamp_arm, 0, lambda item: item.update(subjects=[{"PN": RING}]))
    requirement(lamp_arm, 1, lambda item: item.update(id="REQ-001", subjects=[{"PN": "LMP-0002"}]))

    found = parts_of(lamp_arm)

    [finding] = found.findings
    assert finding.code == "requirements.duplicate"
    assert finding.pointer == "/requirements/1/id"
    assert finding.subject == "REQ-001"
    assert found.parts["REQ-001"] == ()


def test_a_repeated_requirement_id_still_reports_the_rows_own_unresolved_occurrence(lamp_arm: Path) -> None:
    """The duplicate does not hide the second row's `@ring-gone` (spec 013 FR-025)."""
    requirement(
        lamp_arm,
        1,
        lambda item: item.update(id="REQ-001", subjects=[{"PN": RING, "occurrence": "@ring-gone"}]),
    )

    found = parts_of(lamp_arm)

    assert {finding.code for finding in found.findings} == {"requirements.duplicate", OCCURRENCE_UNRESOLVED}
    [unresolved] = [finding for finding in found.findings if finding.code == OCCURRENCE_UNRESOLVED]
    assert unresolved.pointer == "/requirements/1/subjects/0/occurrence"
    assert unresolved.subject == "@ring-gone"
    assert found.parts["REQ-001"] == ()


def test_a_preference_id_held_by_two_rows_maps_no_part_and_gives_one_finding(lamp_arm: Path) -> None:
    def preference(*subjects: dict[str, str]) -> dict[str, Any]:
        return {
            "id": "PRF-001",
            "text": "Prefer the lighter ring",
            "source": {"kind": "user", "reference": "owner brief", "origin": "owner"},
            "weight": 1,
            "subjects": list(subjects),
        }

    rows = [preference({"PN": RING}), preference({"PN": "LMP-0002", "occurrence": "@ring-gone"})]
    edit_yaml(lamp_arm / REQUIREMENTS, lambda data: data.update(preferences=rows))

    found = parts_of(lamp_arm)

    assert found.parts["PRF-001"] == ()
    duplicate = [finding for finding in found.findings if finding.code == "requirements.duplicate"]
    [repeated] = duplicate
    assert repeated.pointer == "/preferences/1/id"
    assert repeated.subject == "PRF-001"
    [unresolved] = [finding for finding in found.findings if finding.code == OCCURRENCE_UNRESOLVED]
    assert unresolved.pointer == "/preferences/1/subjects/0/occurrence"


def test_a_subassembly_cycle_refuses_the_inventory_with_the_nesting_finding(lamp_arm: Path) -> None:
    """The inventory is refused for the cycle, but the cycle's finding comes from the nesting check: the
    resolver must still return it, so a refusal is never silent."""

    def nest_in_itself(data: Any) -> None:
        data["subassemblies"][0]["parent"] = data["subassemblies"][0]["id"]

    edit_yaml(lamp_arm / ASSEMBLY, nest_in_itself)
    record = read_typed(lamp_arm).record
    assert record is not None

    placed = placement(record)
    found = occurrence_of(placed, "@ring-elbow", "/x")

    assert placed.inventory.refused
    assert not isinstance(found, Occurrence)
    assert [finding.code for finding in found] == ["assembly.subassembly_cycle"]
    assert [finding.code for finding in parts_of(lamp_arm).findings] == ["assembly.subassembly_cycle"]


def test_a_refused_placement_with_no_finding_is_not_built() -> None:
    with pytest.raises(ValueError, match="no finding"):
        Placement(Inventory({}, frozenset(), refused=True), ())


def test_a_preference_on_an_occurrence_keeps_its_part(lamp_arm: Path) -> None:
    preference = {
        "id": "PRF-001",
        "text": "Prefer the lighter ring",
        "source": {"kind": "user", "reference": "owner brief", "origin": "owner"},
        "weight": 1,
        "subjects": [{"PN": RING, "occurrence": "@ring-head"}],
    }
    edit_yaml(lamp_arm / REQUIREMENTS, lambda data: data.update(preferences=[preference]))

    found = parts_of(lamp_arm)

    assert found.findings == ()
    assert found.parts["PRF-001"] == (RING,)


def test_a_visibility_binding_resolves_its_occurrences_to_parts(lamp_arm: Path) -> None:
    binding = {"view": "iso", "window": ["@ring-base"], "targets": ["LMP-0001", "@ring-head"]}
    requirement(lamp_arm, 2, lambda item: item.update(visibility=[binding]))

    found = parts_of(lamp_arm)

    assert found.findings == ()
    assert found.parts["REQ-003"] == ("LMP-0001", RING)


def test_an_unresolvable_occurrence_gives_one_named_finding(lamp_arm: Path) -> None:
    requirement(lamp_arm, 0, lambda item: item.update(subjects=[{"PN": RING, "occurrence": "@ring-gone"}]))

    found = parts_of(lamp_arm)

    [finding] = found.findings
    assert finding.code == "selection.occurrence_unresolved"
    assert finding.severity is Severity.error
    assert finding.path == REQUIREMENTS
    assert finding.pointer == "/requirements/0/subjects/0/occurrence"
    assert finding.subject == "@ring-gone"
    assert "@ring-gone" in finding.message
    assert found.parts["REQ-001"] == ()


def test_an_occurrence_of_another_part_gives_one_finding(lamp_arm: Path) -> None:
    requirement(
        lamp_arm, 0, lambda item: item.update(subjects=[{"PN": "LMP-0001", "occurrence": "@ring-elbow"}])
    )

    [finding] = parts_of(lamp_arm).findings

    assert finding.code == "selection.occurrence_unresolved"
    assert finding.message == f"@ring-elbow is an occurrence of {RING}, not LMP-0001"


def test_a_bare_part_placed_three_times_names_its_occurrences(lamp_arm: Path) -> None:
    binding = {"view": "iso", "window": [RING], "targets": ["LMP-0001"]}
    requirement(lamp_arm, 2, lambda item: item.update(visibility=[binding]))

    [finding] = parts_of(lamp_arm).findings

    assert finding.pointer == "/requirements/2/visibility/0/window/0"
    assert f"{RING} is placed 3 times" in finding.message
    assert "@ring-base" in finding.message


def test_the_resolver_returns_the_inventory_occurrence(lamp_arm: Path) -> None:
    record = read_typed(lamp_arm).record
    assert record is not None
    placed = placement(record)

    found = occurrence_of(placed, "@ring-elbow", "/x")

    assert found == placed.inventory.resolve("@ring-elbow")
    assert isinstance(found, Occurrence)
    assert found.pn == RING


def test_the_resolver_on_a_refused_inventory_gives_its_findings_and_no_part(lamp_arm: Path) -> None:
    """The duplicate keeps the first `ring-elbow` in the inventory; the public resolver must not hand it out."""
    edit_yaml(
        lamp_arm / ASSEMBLY, lambda data: data["occurrences"].append({"id": "ring-elbow", "PN": "LMP-0001"})
    )
    record = read_typed(lamp_arm).record
    assert record is not None

    found = occurrence_of(placement(record), "@ring-elbow", "/x")

    assert not isinstance(found, Occurrence)
    [finding] = found
    assert finding.code == "assembly.occurrence"
    assert finding.message == "occurrence id ring-elbow is used twice"


@pytest.mark.parametrize("paired_first", [False, True], ids=["unpaired-first", "paired-first"])
def test_an_interface_id_held_by_two_rows_maps_no_part_and_gives_one_finding(
    lamp_arm: Path, *, paired_first: bool
) -> None:
    """Neither row is chosen by file order: the one with a pair does not stand in for the one without."""
    first = len(yaml.safe_load((lamp_arm / INTERFACES).read_text(encoding="utf-8"))["interfaces"])
    paired = clearance(["@ring-elbow", "LMP-0002"])
    unpaired = {key: value for key, value in paired.items() if key not in ("pair", "min_clearance_mm")}
    rows = [paired, unpaired] if paired_first else [unpaired, paired]

    def add(data: Any) -> None:
        data["interfaces"].extend(rows)

    edit_yaml(lamp_arm / INTERFACES, add)
    requirement(lamp_arm, 0, lambda item: item.update(subjects=[{"interface": "IF-090"}]))

    found = parts_of(lamp_arm)

    [finding] = found.findings
    assert finding.code == "selection.occurrence_unresolved"
    assert finding.path == INTERFACES
    assert finding.pointer == f"/interfaces/{first + 1}/id"
    assert finding.subject == "IF-090"
    assert finding.message == "interface IF-090 is defined more than once"
    assert found.parts["REQ-001"] == ()


def test_a_list_valued_primary_role_is_a_schema_finding_and_no_crash(lamp_arm: Path) -> None:
    """IR-080: `recommendation.primary` is one id; a list in it, beside an assessed candidate, is a finding."""

    def write(data: dict[str, Any]) -> None:
        data.update(
            status="assessed",
            assessment={"input_sha256": "0" * 64, "method": "selection 1", "date": "2026-12-10"},
            candidates=[
                {
                    "id": "printed",
                    "title": "Printed lamp arm",
                    "architecture": "printed PETG links",
                    "parts": [
                        {
                            "PN": "LMP-0001",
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
            recommendation={
                "status": "conditional",
                "primary": ["printed", "machined"],
                "reasons": ["only candidate"],
                "limits": ["no creep evidence"],
                "what_would_change": ["a stiffer material"],
            },
        )

    edit_yaml(lamp_arm / SELECTION, write)

    result = read_typed(lamp_arm)

    assert result.record is None
    [finding] = result.findings
    assert finding.code == "record.schema"
    assert finding.path == SELECTION
    assert finding.pointer == "/recommendation/primary"


def test_a_project_without_a_record_gives_a_finding(tmp_path: Path) -> None:
    result = read_typed(tmp_path)

    assert result.record is None
    assert [finding.code for finding in result.findings] == ["record.missing"]


def test_a_valid_record_reads_with_no_findings(lamp_arm: Path) -> None:
    result = read_typed(lamp_arm)

    assert result.findings == ()
    assert result.record is not None
