# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""existing.interface_missing (spec 006 FR-009), ported from prototype #333 (merge 2ef059f8): existing equipment
is what the product mounts onto, so an interface joins each existing part to a product part. The half that
refuses an operation installing existing equipment (`existing.installed`, FR-008) is ported too, from the same
merge, narrowed to the plan: a place or a disassemble may move existing equipment."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import Finding
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.record.model import Interfaces, Part
from benchhand_core.record.rules import interfaces as rule
from benchhand_core.record.rules.assembly import Inventory, Occurrence

CODE = "existing.interface_missing"
MOUNT, TRIPOD = "LMP-0090", "LMP-0089"  # existing equipment; LMP-0001 is the lamp arm's made base plate
PRODUCT = "LMP-0001"
DIMENSIONS = {
    "status": "known",
    "value": {"lower": 18, "upper": 40, "units": "mm"},
    "basis": "user_declared",
    "sources": [{"kind": "user", "reference": "Desk thickness", "origin": "product owner"}],
}


def part_document(pn: str, make_buy: str) -> dict[str, Any]:
    document: dict[str, Any] = {
        "PN": pn,
        "rev": "A",
        "title": "Synthetic part",
        "material": "PETG",
        "process": "other",
        "finish": "As printed",
        "mass_target": None,
        "make_buy": make_buy,
    }
    if make_buy == "existing":
        document["existing"] = {"dimensions": DIMENSIONS}
    return document


def interface(ident: str, from_: str, to: str) -> dict[str, Any]:
    return {"id": ident, "from": from_, "to": to, "type": "mounting", "description": "Synthetic mount"}


def add_part(root: Path, pn: str) -> None:
    folder = root / "design/parts" / pn
    folder.mkdir()
    (folder / "part.yaml").write_text(yaml.safe_dump(part_document(pn, "existing")), encoding="utf-8")


def edit(root: Path, name: str, change: Any) -> None:
    file = root / "design" / name
    document = yaml.safe_load(file.read_text(encoding="utf-8"))
    change(document)
    file.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def with_mount(root: Path, *ends: tuple[str, str], occurrence: bool = False) -> Path:
    """The lamp arm plus existing equipment MOUNT (placed in base_sub, or as the occurrence `mount`), with one
    interface per (from, to) in `ends`."""
    add_part(root, MOUNT)

    def place(document: dict[str, Any]) -> None:
        group = next(item for item in document["subassemblies"] if item["id"] == "base_sub")
        if occurrence:
            document["occurrences"].append({"id": "mount", "PN": MOUNT})
            group.setdefault("occurrences", []).append("@mount")
        else:
            group["parts"].append(MOUNT)

    def join(document: dict[str, Any]) -> None:
        document["interfaces"] += [interface(f"IF-9{n:02}", *pair) for n, pair in enumerate(ends)]

    edit(root, "assembly.yaml", place)
    edit(root, "interfaces.yaml", join)
    return root


def press(part: str, into: str) -> Any:
    """#333's `mount` step: a press fit of `part` into `into` across the mount interface IF-900, appended."""
    step = {
        "id": "mount",
        "kind": "press_fit",
        "part": part,
        "into": into,
        "interface": "IF-900",
        "direction": [0, 0, -1],
        "acceptance": {"kind": "seated", "features": ["bearing_face", "seat_floor"]},
    }
    return lambda document: document["operations"].append(step)


# A stage where the shipped flow has produced interfaces.yaml (specify) but not assembly.yaml (layout).
INTERFACES_DUE_BEFORE_ASSEMBLY = Stage.specify


# --- an inventory that resolves nothing, and a refused part record, are never read as "no interface" -----------

LAMP = Part.model_validate(part_document("LMP-0001", "make"))
EXISTING = Part.model_validate(part_document(MOUNT, "existing"))


def too_large() -> Inventory:
    refusal = Finding.model_validate(
        {
            "code": "assembly.too_large",
            "severity": "error",
            "path": "design/assembly.yaml",
            "message": "too big",
        }
    )
    return Inventory(occurrences={}, part_numbers=frozenset(), refused=True, size_refusal=refusal)


def interfaces_of(*ends: tuple[str, str]) -> Interfaces:
    return Interfaces.model_validate(
        {"interfaces": [interface(f"IF-{n + 1:03}", *pair) for n, pair in enumerate(ends)]}
    )


def test_interface_missing_an_inventory_past_the_size_budget_resolves_no_at_end_so_it_joins_nothing() -> None:
    """Changed from #333's port (FR-009 fail-closed): `@mount` resolves to nothing under a too-large inventory,
    so it establishes no connection. assembly.too_large is itself an error, so the record is blocked anyway."""
    document = interfaces_of((PRODUCT, "@mount"))
    [missing] = rule.existing_check(document, {PRODUCT: LAMP, MOUNT: EXISTING}, set(), too_large())
    assert missing.subject == MOUNT


def test_interface_missing_an_inventory_past_the_size_budget_still_reads_the_plain_part_number_ends() -> None:
    parts = {PRODUCT: LAMP, MOUNT: EXISTING}
    assert rule.existing_check(interfaces_of((PRODUCT, MOUNT)), parts, set(), too_large()) == []
    [missing] = rule.existing_check(interfaces_of((MOUNT, "desk")), parts, set(), too_large())
    assert missing.subject == MOUNT


def test_interface_missing_an_end_naming_a_refused_part_record_leaves_the_part_unjudged() -> None:
    document = interfaces_of((PRODUCT, MOUNT))
    assert rule.existing_check(document, {MOUNT: EXISTING}, {PRODUCT}, None) == []
    other = {MOUNT: EXISTING, TRIPOD: Part.model_validate(part_document(TRIPOD, "existing"))}
    scoped = rule.existing_check(document, other, {PRODUCT}, None)
    assert [item.subject for item in scoped] == [TRIPOD]  # the refusal covers only its own interface
    assert [item.subject for item in rule.existing_check(document, {MOUNT: EXISTING}, set(), None)] == [MOUNT]


def test_interface_missing_an_occurrence_is_an_occurrence_of_its_part() -> None:
    occurrence = Occurrence(id="mount", pn=MOUNT, explicit=True)
    placed = Inventory(occurrences={"mount": occurrence}, part_numbers=frozenset({MOUNT}))
    assert (
        rule.existing_check(
            interfaces_of((PRODUCT, "@mount")), {PRODUCT: LAMP, MOUNT: EXISTING}, set(), placed
        )
        == []
    )
    assert [
        i.subject
        for i in rule.existing_check(interfaces_of(("@mount", "desk")), {MOUNT: EXISTING}, set(), placed)
    ] == [MOUNT]


@pytest.mark.parametrize("make_buy", ["make", "buy"])
def test_interface_missing_a_made_or_bought_part_needs_no_interface(make_buy: str) -> None:
    part = Part.model_validate(part_document("LMP-0005", make_buy))
    assert rule.existing_check(interfaces_of(("a", "b")), {"LMP-0005": part}, set(), None) == []
