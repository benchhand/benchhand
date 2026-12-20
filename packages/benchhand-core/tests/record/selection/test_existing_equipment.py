# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Selection never assesses existing equipment (spec 006 B2; prototype PR #333, merge 2ef059f8, its
`ExistingEquipmentIsNotSelected` cases and the `selection_gate` case for a dropped candidate). A part entry that
names a part with `make_buy: existing` is dropped from each candidate before the rules read it, and a candidate left
with no other entry is dropped whole. A recorded final choice of a dropped candidate is `selection.choice_eliminated`,
which `selection.assess`, the refresh and the confirmation already carry.

The prototype's two cases for a value that is no string (a list part number, a list recommendation role) are ported
as reads: the typed contract refuses both before the rules run, so each gives a schema finding and no report."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from benchhand_contracts.models.record.selection_assessment_schema import Status13
from benchhand_core.record.finding import Severity
from benchhand_core.record.selection.assess import assess
from benchhand_core.record.selection.reader import read_typed
from benchhand_core.record.selection.rules.eligibility import CHOICE_ELIMINATED

from .support import (
    FIRST_PART,
    SECOND_PART,
    Fixture,
    approval,
    candidate,
    capability,
    confirmed,
    cpart,
    edit_yaml,
    judgement,
    material,
    requirement,
    step,
    write_record,
)

MOUNT = SECOND_PART  # the equipment the product mounts onto; FIRST_PART is the lamp arm's made base plate
MOUNT_FACE = {
    "PN": MOUNT,
    "rev": "A",
    "title": "Desk edge",
    "material": "Wood, as found",
    "process": "other",
    "finish": "As found",
    "mass_target": None,
    "make_buy": "existing",
    "existing": {
        "dimensions": {
            "status": "known",
            "value": {"lower": 18, "upper": 40, "units": "mm"},
            "basis": "user_declared",
            "sources": [{"kind": "user", "reference": "Desk thickness", "origin": "product owner"}],
        },
    },
}


def print_part(
    pn: str, *, material_id: str = "tst_polymer_g", capability_id: str = "tst_printer"
) -> dict[str, Any]:
    return cpart(pn, material_id, step("fdm", capability_id, "local"))


def fixture(*candidates: dict[str, Any], **selection: Any) -> Fixture:
    return Fixture(
        requirements=[requirement("REQ-001", priority="should")],
        materials=[material("tst_polymer_g")],
        capabilities=[capability("tst_printer", "fdm", [approval("tst_polymer_g", operations=["print"])])],
        candidates=list(candidates),
        selection=selection,
    )


def record_with_existing_mount(root: Path, setup: Fixture) -> None:
    """Write `setup`, then make the second part existing equipment, as a user's edit of its part.yaml would."""
    write_record(root, setup)

    def replace(data: dict[str, Any]) -> None:
        data.clear()
        data.update(MOUNT_FACE)

    edit_yaml(root / f"design/parts/{MOUNT}/part.yaml", replace)


def test_a_candidate_naming_existing_equipment_proposes_nothing_for_it(lamp_arm: Path) -> None:
    """Ported from #333's test_a_candidate_naming_existing_equipment_proposes_nothing_for_it (2ef059f8)."""
    setup = fixture(candidate("printed", [print_part(FIRST_PART), print_part(MOUNT)]))
    record_with_existing_mount(lamp_arm, setup)

    found = judgement(lamp_arm)

    assert [d.part for d in found.decisions] == [FIRST_PART]
    [only] = found.decisions[0].candidates
    assert (only.id, found.decisions[0].recommendation.primary) == ("printed", "printed")
    assert found.findings == []


def test_a_candidate_of_only_existing_equipment_is_never_recommended(lamp_arm: Path) -> None:
    """Ported from #333's test_a_candidate_of_only_existing_equipment_is_never_recommended (2ef059f8)."""
    setup = fixture(
        candidate("printed", [print_part(FIRST_PART)]), candidate("mount_only", [print_part(MOUNT)])
    )
    record_with_existing_mount(lamp_arm, setup)

    found = judgement(lamp_arm)

    assert [d.part for d in found.decisions] == [FIRST_PART]
    assert [c.id for c in found.decisions[0].candidates] == ["printed"]
    assert found.decisions[0].recommendation.primary == "printed"


def test_a_recorded_final_choice_of_an_existing_only_candidate_blocks(lamp_arm: Path) -> None:
    """Ported from #333's test_a_recorded_final_choice_of_an_existing_only_candidate_blocks (2ef059f8): the
    prototype's `selection.recorded_recommendation_dropped` is this repo's `selection.choice_eliminated`, with
    the dropped candidate's reason in its message."""
    setup = fixture(
        candidate("printed", [print_part(FIRST_PART)]),
        candidate("mount_only", [print_part(MOUNT)]),
        **confirmed("mount_only"),
    )
    record_with_existing_mount(lamp_arm, setup)

    [finding] = judgement(lamp_arm).findings

    assert (finding.code, finding.severity, finding.pointer, finding.subject) == (
        CHOICE_ELIMINATED,
        Severity.error,
        "/recommendation/primary",
        "mount_only",
    )
    assert finding.message == (
        "the recorded final primary mount_only is dropped from the assessment: it names only existing "
        "equipment, which the product neither makes nor buys"
    )


def test_the_assessment_reports_the_recorded_choice_of_a_dropped_candidate(lamp_arm: Path) -> None:
    """Ported from #333's test_a_recorded_recommendation_of_a_dropped_candidate_blocks_even_while_exploring
    (2ef059f8, in test_evidence.py): the finding is in the `selection.assess` report, which the refresh and the
    confirmation read, not only in the rules' judgement."""
    setup = fixture(
        candidate("printed", [print_part(FIRST_PART)]),
        candidate("mount_only", [print_part(MOUNT)]),
        **confirmed("mount_only"),
    )
    record_with_existing_mount(lamp_arm, setup)

    run = assess(lamp_arm)

    assert run.report is not None
    assert [(f.code, f.subject) for f in run.report.findings if f.code == CHOICE_ELIMINATED] == [
        (CHOICE_ELIMINATED, "mount_only")
    ]


def test_a_stale_profile_on_an_existing_equipment_row_is_ignored(lamp_arm: Path) -> None:
    """Ported from #333's test_a_stale_profile_on_an_existing_equipment_row_is_ignored (2ef059f8): a row for
    existing equipment with a retired material and capability is not read, so it holds the candidate back from
    nothing."""
    retired = print_part(MOUNT, material_id="tst_retired_profile", capability_id="tst_retired_printer")
    setup = fixture(candidate("printed", [print_part(FIRST_PART), retired]))
    record_with_existing_mount(lamp_arm, setup)

    found = judgement(lamp_arm)

    assert [d.part for d in found.decisions] == [FIRST_PART]
    [only] = found.decisions[0].candidates
    assert (only.status, found.decisions[0].recommendation.primary) == (Status13.final, "printed")
    assert found.findings == []


SELECTION_YAML = "design/manufacturing/selection.yaml"


def test_a_candidate_part_number_that_is_no_string_is_one_schema_finding_and_no_crash(lamp_arm: Path) -> None:
    """Ported from #333's RequiredChecks.test_a_non_string_candidate_part_number_is_read_without_raising (2ef059f8):
    the typed contract refuses a list part number before the rules read it, so the read gives no report and one
    finding at the entry, never an exception."""
    record_with_existing_mount(lamp_arm, fixture(candidate("printed", [print_part(FIRST_PART)])))
    edit_yaml(lamp_arm / SELECTION_YAML, lambda data: data["candidates"][0]["parts"][0].update(PN=[MOUNT]))

    run = assess(lamp_arm)

    assert run.report is None
    assert [(f.code, f.path, f.pointer) for f in run.findings] == [
        ("record.schema", SELECTION_YAML, "/candidates/0/parts/0/PN")
    ]


def test_a_recommendation_role_that_is_no_string_with_no_candidates_is_not_assessed(
    lamp_arm: Path,
) -> None:
    """Ported from #333's ExistingEquipmentIsNotSelected
    .test_a_non_string_recommendation_role_with_no_candidates_is_not_assessed (2ef059f8): the typed contract refuses
    both an empty candidate list and a list in `recommendation.primary`, so nothing is assessed and the run carries
    the loader's first finding."""
    record_with_existing_mount(
        lamp_arm, fixture(candidate("mount_only", [print_part(MOUNT)]), **confirmed("x"))
    )

    def change(data: dict[str, Any]) -> None:
        data["candidates"] = []
        data["recommendation"]["primary"] = ["mount_only"]

    edit_yaml(lamp_arm / SELECTION_YAML, change)

    read = read_typed(lamp_arm)
    run = assess(lamp_arm)

    assert read.record is None
    assert [(f.code, f.path, f.pointer) for f in read.findings] == [
        ("record.schema", SELECTION_YAML, "/candidates"),
        ("record.schema", SELECTION_YAML, "/recommendation/primary"),
    ]
    assert run.report is None
    assert run.findings == read.findings[:1]
