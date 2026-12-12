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
from benchhand_core.record import documents
from benchhand_core.record.finding import Severity
from benchhand_core.record.model import Interfaces, Part
from benchhand_core.record.rules import interfaces as rule
from benchhand_core.record.rules.assembly import Inventory, Occurrence
from benchhand_core.record.rules.stage_documents import shipped_stage_outputs
from benchhand_core.record.validate import validate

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


def codes(root: Path) -> list[str]:
    return [finding.code for finding in validate(root) if finding.code.startswith("existing.")]


def test_interface_missing_existing_equipment_on_a_product_interface_passes(lamp_arm: Path) -> None:
    """Ported from #333's test_existing_equipment_on_a_product_interface_passes (2ef059f8)."""
    assert codes(with_mount(lamp_arm, (PRODUCT, MOUNT))) == []


def test_interface_missing_existing_equipment_with_no_interface_is_one_finding_naming_its_part(
    lamp_arm: Path,
) -> None:
    """Ported from #333's test_existing_equipment_needs_an_interface_with_a_product_part, "no interface"
    subtest (2ef059f8); the finding's path, subject and fixed message are this repo's (FR-009)."""
    findings = [item for item in validate(with_mount(lamp_arm)) if item.code == CODE]
    assert [(item.severity, item.path, item.subject) for item in findings] == [
        (Severity.error, f"design/parts/{MOUNT}/part.yaml", MOUNT)
    ]
    assert findings[0].message == rule.EXISTING_MESSAGE
    assert MOUNT not in findings[0].message


def test_interface_missing_existing_equipment_joined_only_to_other_equipment_is_missing_on_both(
    lamp_arm: Path,
) -> None:
    """Ported from #333's test_existing_equipment_needs_an_interface_with_a_product_part, "only other
    equipment" subtest (2ef059f8): two existing parts joined to each other each lack a product interface."""
    add_part(lamp_arm, TRIPOD)
    edit(lamp_arm, "assembly.yaml", lambda document: document["subassemblies"][0]["parts"].append(TRIPOD))
    with_mount(lamp_arm, (TRIPOD, MOUNT))
    findings = [item for item in validate(lamp_arm) if item.code == CODE]
    assert sorted(item.subject or "" for item in findings) == [TRIPOD, MOUNT]


def test_interface_missing_existing_equipment_named_by_its_occurrence(lamp_arm: Path) -> None:
    """Ported from #333's test_existing_equipment_named_by_its_occurrence, its `placed` half (2ef059f8): an
    `@occurrence` end counts as its occurrence's part number. Its `installed` half is the test after the next."""
    assert codes(with_mount(lamp_arm, (PRODUCT, "@mount"), occurrence=True)) == []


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


@pytest.mark.parametrize(
    ("part", "into", "expected"),
    [
        pytest.param(PRODUCT, MOUNT, [], id="receives a part"),
        pytest.param(MOUNT, PRODUCT, ["existing.installed"], id="installed"),
    ],
)
def test_existing_installed_equipment_receives_a_part_but_is_never_installed(
    lamp_arm: Path, part: str, into: str, expected: list[str]
) -> None:
    """Ported from #333's test_existing_equipment_receives_a_part_but_is_never_installed (2ef059f8): existing
    equipment may be a step's receiver, and a press fit of it is `existing.installed` (FR-008, narrowed: a place or
    a disassemble may move it)."""
    with_mount(lamp_arm, (PRODUCT, MOUNT))
    edit(lamp_arm, "assembly.yaml", press(part, into))
    assert codes(lamp_arm) == expected


def test_existing_installed_equipment_named_by_its_occurrence(lamp_arm: Path) -> None:
    """Ported from #333's test_existing_equipment_named_by_its_occurrence, its `installed` half (2ef059f8): a press
    fit of the `@mount` occurrence is `existing.installed`, at its step, naming no record value."""
    with_mount(lamp_arm, (PRODUCT, "@mount"), occurrence=True)
    edit(lamp_arm, "assembly.yaml", press("@mount", PRODUCT))
    assert codes(lamp_arm) == ["existing.installed"]
    [found] = [item for item in validate(lamp_arm) if item.code == "existing.installed"]
    assert (found.severity, found.path, found.subject) == (Severity.error, documents.ASSEMBLY.path, "mount")
    assert "mount" not in found.message
    assert MOUNT not in found.message


def test_interface_missing_an_occurrence_end_of_existing_equipment_alone_does_not_make_the_interface(
    lamp_arm: Path,
) -> None:
    """The `@` end resolves to existing equipment, so it joins no product part, as in #333."""
    add_part(lamp_arm, TRIPOD)
    edit(lamp_arm, "assembly.yaml", lambda document: document["subassemblies"][0]["parts"].append(TRIPOD))
    with_mount(lamp_arm, (TRIPOD, "@mount"), occurrence=True)
    assert codes(lamp_arm) == [CODE, CODE]


def test_interface_missing_an_end_naming_no_occurrence_does_not_leave_the_part_unjudged(
    lamp_arm: Path,
) -> None:
    """Ported from #333's one-interface case, with its expectation changed (FR-009): `@ghost` resolves to
    nothing, so it establishes no product connection. interface.reference reports it, and MOUNT, joined to
    nothing else, is still missing its interface."""
    findings = validate(with_mount(lamp_arm, ("@ghost", MOUNT)))
    assert {item.code for item in findings if item.code in {CODE, "interface.reference"}} == {
        CODE,
        "interface.reference",
    }


def test_interface_missing_an_unresolved_end_elsewhere_judges_every_existing_part_by_its_own_interfaces(
    lamp_arm: Path,
) -> None:
    """One unresolved `@` end on a third interface suppresses nothing: A (MOUNT) is joined to a product part
    and passes, B (TRIPOD) has no interface and is missing one, and interface.reference is still reported."""
    add_part(lamp_arm, TRIPOD)
    edit(lamp_arm, "assembly.yaml", lambda document: document["subassemblies"][0]["parts"].append(TRIPOD))
    findings = validate(with_mount(lamp_arm, (PRODUCT, MOUNT), (PRODUCT, "@ghost")))
    assert [item.subject for item in findings if item.code == CODE] == [TRIPOD]
    assert any(item.code == "interface.reference" for item in findings)


def interfaces_due_before_assembly() -> Stage:
    """A stage where the shipped flow has produced interfaces.yaml but not assembly.yaml."""
    outputs = shipped_stage_outputs()
    stages = list(Stage)
    due = stages.index(outputs[Path(documents.INTERFACES.path).name])
    assembly = stages.index(outputs[Path(documents.ASSEMBLY.path).name])
    assert due < assembly
    return stages[due]


def test_interface_missing_an_at_end_with_no_inventory_blocks_the_record_before_the_assembly_is_due(
    lamp_arm: Path,
) -> None:
    """Spec 006 is silent on an `@` end when assembly.yaml is not yet due, so there is no inventory to resolve
    it. The fail-closed reading: it establishes no product connection, so the existing part's only interface
    does not satisfy FR-009 and existing.interface_missing, an error, blocks the record. No new code."""
    with_mount(lamp_arm, (PRODUCT, "@mount"), occurrence=True)
    (lamp_arm / documents.ASSEMBLY.path).unlink()
    stage = interfaces_due_before_assembly()
    edit(
        lamp_arm, Path(documents.PRODUCT.path).name, lambda product: product["flow"].update(stage=stage.value)
    )
    findings = validate(lamp_arm, stage_outputs=shipped_stage_outputs())
    assert [(item.severity, item.subject) for item in findings if item.code == CODE] == [
        (Severity.error, MOUNT)
    ]


def test_interface_missing_the_product_part_is_any_part_that_is_not_existing(lamp_arm: Path) -> None:
    """#333's meaning kept: a made part ends the search, whatever role its occurrence resolves to. The
    occurrence is placed so that `@p` resolves (FR-009: an end that resolves to nothing establishes none)."""

    def place(document: dict[str, Any]) -> None:
        document["occurrences"].append({"id": "p", "PN": PRODUCT})
        group = next(item for item in document["subassemblies"] if item["id"] == "base_sub")
        group.setdefault("occurrences", []).append("@p")

    edit(lamp_arm, "assembly.yaml", place)
    assert codes(with_mount(lamp_arm, ("@p", MOUNT))) == []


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


def test_interface_missing_validate_gives_the_code_for_the_failing_case_and_nothing_for_the_passing_one(
    lamp_arm: Path,
) -> None:
    bare = with_mount(lamp_arm)
    assert [item.code for item in validate(bare) if item.code.startswith("existing.")] == [CODE]
    edit(
        bare,
        "interfaces.yaml",
        lambda document: document["interfaces"].append(interface("IF-950", PRODUCT, MOUNT)),
    )
    assert codes(bare) == []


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
