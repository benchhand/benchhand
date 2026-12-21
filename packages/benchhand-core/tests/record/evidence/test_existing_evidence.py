# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An existing part's evidence rows and fingerprint (spec 006 FR-005, FR-006; US1 scenarios 5 and 6).

Ported from prototype #333 (merge 2ef059f8), rewritten to the plan's rule (research R7, R13): where #333 gives an
existing part no obligation of its own, this record gives it five `not_applicable` rows, each with its reason.
Only reviewed case data is copied; nothing here fetches or runs prototype code.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record.evidence import assess as assess_module
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.obligations import required_checks, subject_of
from benchhand_core.record.evidence.paths import SEALED_ROOT
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.evidence.record_decided import EXISTING_FAMILIES, record_decided
from benchhand_core.record.evidence.view import view
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record

from ..test_existing_parts import MOUNT, PRODUCT, edit, with_mount
from .conftest import WritePacket, build, sha256, write_yaml
from .test_evidence import (
    current_fingerprints,
    expected,
    ledger_entry,
    packet,
    write_ledger,
    write_policy,
)

IF_ID = "IF-900"
# The five families an existing part's rows are decided in, written out so that dropping one from production
# fails here (FR-005).
FAMILIES = (
    "existing.purchase",
    "existing.route",
    "existing.process",
    "existing.form",
    "existing.manufacture",
)
ROWS = [f"{family}@{MOUNT}" for family in FAMILIES]
FIT = f"interface.fit@{IF_ID}"
POLICY = f"policy.cad_valid@{MOUNT}"
SEAT = "seat_mount"
DIMENSIONS_SOURCE = f"parts/{MOUNT}/sources/desk-datasheet.txt"
# The geometry and source digests of two parts without `existing`, as main 93a6ec61 computed them over the
# lamp-arm record (no geometry source). The existing-part code path must not move them.
MAIN_DIGESTS = {
    (PRODUCT, "geometry"): "1b51433426a717988824fd38955f89c407236f1f13209aab24e9247e9493b824",
    (PRODUCT, "source"): "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
    ("LMP-0008", "geometry"): "668f01c0aac49f515aee333377be62e490a5b147e3d9c62f16efffb7162702e5",
    ("LMP-0008", "source"): "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
}


def critical(document: dict[str, Any]) -> None:
    for item in document["interfaces"]:
        if item["id"] == IF_ID:
            item["functional"] = {
                "critical": {
                    "status": "known",
                    "value": True,
                    "basis": "user_declared",
                    "sources": [
                        {"kind": "user", "reference": "Mount carries the lamp", "origin": "product owner"}
                    ],
                },
                "functions": [{"function": "locating"}],
            }


def mounted(root: Path, end: str = MOUNT, *, carried: tuple[str, ...] = ()) -> str:
    """The lamp arm with existing equipment joined to its base plate by a critical interface, and v1 built,
    listing the checks `carried` as carried, each of which the caller seals; returns the version manifest's
    sha256."""
    with_mount(root, (PRODUCT, end), occurrence=end != MOUNT)
    edit(root, "interfaces.yaml", critical)
    return build(root, carried=carried)


def sealed_fit(root: Path, version_sha: str, write_packet: WritePacket) -> None:
    write_packet(root, "interface", packet(root, {FIT: "pass"}), version_sha)


def seat_mount(root: Path) -> None:
    """A step that presses the base plate onto the existing equipment through its interface."""

    def add(document: dict[str, Any]) -> None:
        document["operations"].append(
            {
                "id": SEAT,
                "kind": "press_fit",
                "part": PRODUCT,
                "into": MOUNT,
                "interface": IF_ID,
                "direction": [0.0, 0.0, -1.0],
                "acceptance": {"kind": "standoff", "features": ["head_underside", "hub_top_face"]},
                "tools": ["Arbor press or pin punch"],
            }
        )

    edit(root, "assembly.yaml", add)


def change_range(root: Path) -> None:
    def widen(document: dict[str, Any]) -> None:
        document["existing"]["dimensions"]["value"]["upper"] = 45

    edit(root, f"parts/{MOUNT}/part.yaml", widen)


def change_source(root: Path) -> None:
    def recite(document: dict[str, Any]) -> None:
        document["existing"]["dimensions"]["sources"][0]["reference"] = "Re-measured desk thickness"

    edit(root, f"parts/{MOUNT}/part.yaml", recite)


def assessed(root: Path) -> dict[str, dict[str, Any]]:
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    result = assess(record, built, date(2026, 6, 1)).model_dump(mode="json", exclude_none=True)
    return {status["obligation"]["id"]: status for status in result["statuses"]}


def fingerprints(root: Path) -> dict[str, dict[str, str]]:
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    placed, _ = inventory(record.assembly, record.parts)
    return fp.subject_fingerprints(view(record), placed, built.current_geometry)


def test_an_existing_part_has_five_not_applicable_rows_each_naming_its_role(lamp_arm: Path) -> None:
    """Ported from #333's test_existing_equipment_carries_no_obligation_of_its_own (test_manufacturing_intent.py,
    2ef059f8), rewritten (R7): five not_applicable rows, not none. The reason names the role `context`, quotes
    no record value, and the part is owed no `intent.*` row, as in #333."""
    mounted(lamp_arm)
    found = assessed(lamp_arm)
    for row in ROWS:
        assert found[row]["result"] == "not_applicable"
        assert found[row]["sources"] == ["record"]
        assert "role `context`" in found[row]["reasons"][0]
        assert MOUNT not in found[row]["reasons"][0]
    assert [ident for ident in found if ident.endswith(f"@{MOUNT}")] == sorted(ROWS)


def test_a_ledger_pass_cannot_override_a_record_decided_row(lamp_arm: Path) -> None:
    """The record decides an existing part's five rows. A schema-valid ledger pass naming one credits nothing: the
    row stays `not_applicable` with its record reason, and only the record is its source (review round 1, P1)."""
    sha = mounted(lamp_arm)
    row = ROWS[0]
    subject = {"PN": MOUNT}
    entry = ledger_entry(
        lamp_arm,
        sha,
        id="EV-900",
        obligation=row,
        subject=subject,
        level=expected(lamp_arm)[row]["level"],
        configuration={"version": "v1", "manifest_sha256": sha},
        fingerprints=current_fingerprints(lamp_arm, subject),
    )
    write_ledger(lamp_arm, entry)
    found = assessed(lamp_arm)[row]
    assert found["result"] == "not_applicable"
    assert found["sources"] == ["record"]
    assert "role `context`" in found["reasons"][0]


def decided_entry(root: Path, **extra: Any) -> dict[str, Any]:
    """A schema-valid ledger pass naming the existing part's `existing.purchase` row."""
    return decided_row(root, mounted(root), **extra)


def decided_row(root: Path, sha: str, **extra: Any) -> dict[str, Any]:
    subject = {"PN": MOUNT}
    return ledger_entry(
        root,
        sha,
        id="EV-901",
        obligation=ROWS[0],
        subject=subject,
        level=expected(root)[ROWS[0]]["level"],
        configuration={"version": "v1", "manifest_sha256": sha},
        fingerprints=current_fingerprints(root, subject),
        **extra,
    )


# A critical producer finding failing the mount's interface fit (common.tsp `finding`).
OPEN_FIT = {
    "id": "fit_open",
    "code": "interface.fit",
    "obligation": FIT,
    "subject": {"interface": IF_ID},
    "severity": "critical",
    "outcome": "fail",
    "measured": {"text": "TST"},
    "criterion": {"status": "unknown", "reason": "TST"},
    "method": {"name": "TST"},
    "uncertainty": "TST",
    "consequence": "TST",
    "remedy": "TST",
    "recheck": {"families": ["interface.fit"], "earliest_stage": "parts"},
}


@pytest.mark.parametrize(
    ("ledger", "still_open"),
    [
        (("decided", "readback"), ["fit_open"]),
        (("readback", "decided"), ["fit_open"]),
        (("unexpected", "readback"), ["fit_open"]),
        (("readback", "unexpected"), ["fit_open"]),
        (("readback",), []),
    ],
)
def test_an_id_with_a_record_decided_row_never_resolves_a_critical_finding(
    lamp_arm: Path, write_packet: WritePacket, ledger: tuple[str, ...], still_open: list[str]
) -> None:
    """006 FR-059 and FR-060 (review r1 of ac3dd31e, P1; #195 review, P0): EV-901 names a record-decided row,
    or an obligation the record doesn't expect, and, in another row, passes cad.readback. A resolved disposition citing EV-901 as replacement evidence leaves the critical finding open
    in either row order, and the readback row keeps its own credit. With the readback row alone, the same
    disposition resolves the finding."""
    sha = mounted(lamp_arm, carried=("interface",))
    bundle = write_packet(lamp_arm, "interface", packet(lamp_arm, {FIT: "fail"}, findings=[OPEN_FIT]), sha)
    rows = {
        "decided": lambda: decided_row(lamp_arm, sha),
        "unexpected": lambda: ledger_entry(lamp_arm, sha, id="EV-901", obligation=NAMED),
        "readback": lambda: ledger_entry(lamp_arm, sha, id="EV-901"),
    }
    write_ledger(lamp_arm, *(rows[name]() for name in ledger))
    disposition = {
        "finding": "fit_open",
        "producer": {
            "bundle": ".benchhand/sealed/checks/v1/interface",
            "manifest_sha256": sha256(bundle / "manifest.json"),
        },
        "status": "resolved",
        "reason": "TST",
        "replacement_evidence": ["EV-901"],
    }
    write_yaml(lamp_arm / "design/manufacturing/findings.yaml", {"dispositions": [disposition]})
    record = load_record(lamp_arm)
    built = read_built_version(lamp_arm, record, "v1", shipped_guidelines=None, legacy_record=True)
    result = assess(record, built, date(2026, 6, 1)).model_dump(mode="json", exclude_none=True)
    assert [item["finding"] for item in result["critical"]] == still_open
    readback = {s["obligation"]["id"]: s for s in result["statuses"]}["cad.readback@LMP-0001"]
    assert readback["result"] == "pass"
    assert readback["sources"] == ["EV-901"]


@pytest.mark.parametrize(("cites_check", "still_open"), [(True, ["fit_open"]), (False, [])])
def test_a_check_backed_pass_that_targets_no_obligation_never_resolves_a_critical_finding(
    lamp_arm: Path, write_packet: WritePacket, cites_check: bool, still_open: list[str]
) -> None:
    """Audit bhn-wg954 G6 (review r1 of #562, P1): EV-901 names only a requirement, matches no obligation and
    passes by citing the check bundle. No obligation ties that pass to the packet, so it is no replacement
    evidence and the critical finding stays open. The same row citing an artifact instead resolves it."""
    sha = mounted(lamp_arm, carried=("interface",))
    bundle = write_packet(lamp_arm, "interface", packet(lamp_arm, {FIT: "fail"}, findings=[OPEN_FIT]), sha)
    producer = {
        "bundle": f"{SEALED_ROOT}/checks/v1/interface",
        "manifest_sha256": sha256(bundle / "manifest.json"),
    }
    row = ledger_entry(lamp_arm, sha, id="EV-901", requirement="REQ-001")
    del row["obligation"]
    if cites_check:
        del row["artifacts"]
        row["bundle"] = {"path": producer["bundle"], "manifest_sha256": producer["manifest_sha256"]}
    write_ledger(lamp_arm, row)
    disposition = {
        "finding": "fit_open",
        "producer": producer,
        "status": "resolved",
        "reason": "TST",
        "replacement_evidence": ["EV-901"],
    }
    write_yaml(lamp_arm / "design/manufacturing/findings.yaml", {"dispositions": [disposition]})
    record = load_record(lamp_arm)
    built = read_built_version(lamp_arm, record, "v1", shipped_guidelines=None, legacy_record=True)
    result = assess(record, built, date(2026, 6, 1)).model_dump(mode="json", exclude_none=True)
    assert [item["finding"] for item in result["critical"]] == still_open
    refused = [f["pointer"] for f in result["findings"] if f["code"] == "evidence.result_mismatch"]
    assert refused == (["/entries/0"] if cites_check else [])


@pytest.mark.parametrize("results", [("pass", "fail"), ("fail", "pass")], ids=["pass-first", "fail-first"])
def test_a_repeated_id_with_a_failing_row_never_resolves_a_critical_finding(
    lamp_arm: Path, write_packet: WritePacket, results: tuple[str, str]
) -> None:
    """The contract allows a repeated evidence id. One id on a passing row and a failing row is no passing
    replacement evidence in either row order: a resolved disposition citing it leaves the finding open."""
    sha = mounted(lamp_arm, carried=("interface",))
    bundle = write_packet(lamp_arm, "interface", packet(lamp_arm, {FIT: "fail"}, findings=[OPEN_FIT]), sha)
    write_ledger(lamp_arm, *(ledger_entry(lamp_arm, sha, id="EV-901", result=result) for result in results))
    disposition = {
        "finding": "fit_open",
        "producer": {
            "bundle": f"{SEALED_ROOT}/checks/v1/interface",
            "manifest_sha256": sha256(bundle / "manifest.json"),
        },
        "status": "resolved",
        "reason": "TST",
        "replacement_evidence": ["EV-901"],
    }
    write_yaml(lamp_arm / "design/manufacturing/findings.yaml", {"dispositions": [disposition]})
    record = load_record(lamp_arm)
    built = read_built_version(lamp_arm, record, "v1", shipped_guidelines=None, legacy_record=True)
    result = assess(record, built, date(2026, 6, 1)).model_dump(mode="json", exclude_none=True)
    assert [item["finding"] for item in result["critical"]] == ["fit_open"]


def assessed_state(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, Any], Any]:
    """The assessment and the internal state its ledger step left (entry results, untargeted)."""
    seen: list[Any] = []
    original = assess_module._ledger_sources

    def spy(state: Any) -> None:
        original(state)
        seen.append(state)

    monkeypatch.setattr(assess_module, "_ledger_sources", spy)
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    result = assess(record, built, date(2026, 6, 1)).model_dump(mode="json", exclude_none=True)
    return result, seen[0]


def test_an_entry_naming_a_record_decided_row_is_refused_and_unknown(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """006 FR-059: one `evidence.record_decided` warning on the entry's obligation, the row keeps its record
    result, and the entry's own result is unknown so it cannot stand as replacement evidence (review round 2, P1).
    The disposition path reads `entry_results`; building a resolved disposition of a producer finding needs a
    sealed packet and well over 30 lines, so the result is asserted directly."""
    write_ledger(lamp_arm, decided_entry(lamp_arm))
    result, state = assessed_state(lamp_arm, monkeypatch)
    refusals = [f for f in result["findings"] if f["code"] == "evidence.record_decided"]
    assert len(refusals) == 1
    assert refusals[0]["severity"] == "warning"
    assert refusals[0]["pointer"] == "/evidence/0/obligation"
    assert refusals[0]["subject"] == "EV-901"
    assert state.entry_results["EV-901"] == "unknown"
    row = {s["obligation"]["id"]: s for s in result["statuses"]}[ROWS[0]]
    assert row["result"] == "not_applicable"
    assert row["sources"] == ["record"]


def test_a_record_decided_entry_naming_a_requirement_adds_nothing_untargeted(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_ledger(lamp_arm, decided_entry(lamp_arm, requirement="REQ-001"))
    _, state = assessed_state(lamp_arm, monkeypatch)
    assert state.untargeted == {}
    assert state.entry_results["EV-901"] == "unknown"


def test_the_record_decided_message_quotes_no_record_value(lamp_arm: Path) -> None:
    write_ledger(lamp_arm, decided_entry(lamp_arm))
    result = assess(
        load_record(lamp_arm),
        read_built_version(
            lamp_arm, load_record(lamp_arm), "v1", shipped_guidelines=None, legacy_record=True
        ),
        date(2026, 6, 1),
    ).model_dump(mode="json", exclude_none=True)
    (message,) = [f["message"] for f in result["findings"] if f["code"] == "evidence.record_decided"]
    assert MOUNT not in message
    assert ROWS[0] not in message
    assert "EV-901" not in message


NAMED = "cad.readback@ZZZ-4711"


def unexpected_entry(root: Path, **extra: Any) -> dict[str, Any]:
    """A schema-valid ledger pass naming an obligation the record does not expect."""
    return ledger_entry(root, build(root), id="EV-902", obligation=NAMED, **extra)


def test_an_entry_naming_an_unexpected_obligation_is_refused_and_unknown(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """006 FR-060: one `evidence.unexpected_obligation` warning on the entry's obligation, and the entry's own
    result is unknown so it cannot stand as replacement evidence. The disposition path reads `entry_results`
    (`_dispose`); building a resolved disposition of a producer finding needs a sealed packet and well over 30
    lines, so the result is asserted directly."""
    write_ledger(lamp_arm, unexpected_entry(lamp_arm))
    result, state = assessed_state(lamp_arm, monkeypatch)
    refusals = [f for f in result["findings"] if f["code"] == "evidence.unexpected_obligation"]
    assert len(refusals) == 1
    assert refusals[0]["severity"] == "warning"
    assert refusals[0]["pointer"] == "/evidence/0/obligation"
    assert refusals[0]["subject"] == "EV-902"
    assert state.entry_results["EV-902"] == "unknown"
    assert not [f for f in result["findings"] if f["code"] == "evidence.record_decided"]


def test_an_unexpected_obligation_entry_naming_a_requirement_adds_nothing_untargeted(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_ledger(lamp_arm, unexpected_entry(lamp_arm, requirement="REQ-001"))
    _, state = assessed_state(lamp_arm, monkeypatch)
    assert state.untargeted == {}
    assert state.entry_results["EV-902"] == "unknown"


def test_the_unexpected_obligation_message_quotes_no_obligation_or_part(lamp_arm: Path) -> None:
    write_ledger(lamp_arm, unexpected_entry(lamp_arm))
    record = load_record(lamp_arm)
    built = read_built_version(lamp_arm, record, "v1", shipped_guidelines=None, legacy_record=True)
    result = assess(record, built, date(2026, 6, 1)).model_dump(mode="json", exclude_none=True)
    (message,) = [f["message"] for f in result["findings"] if f["code"] == "evidence.unexpected_obligation"]
    for value in (NAMED, "ZZZ-4711", "EV-902", "LMP-0001"):
        assert value not in message


def test_a_record_decided_entry_gets_only_the_record_decided_code(lamp_arm: Path) -> None:
    write_ledger(lamp_arm, decided_entry(lamp_arm))
    record = load_record(lamp_arm)
    built = read_built_version(lamp_arm, record, "v1", shipped_guidelines=None, legacy_record=True)
    result = assess(record, built, date(2026, 6, 1)).model_dump(mode="json", exclude_none=True)
    codes = [f["code"] for f in result["findings"]]
    assert codes.count("evidence.record_decided") == 1
    assert "evidence.unexpected_obligation" not in codes


def test_an_entry_without_an_obligation_is_not_refused_as_unexpected(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Targeting by requirement and level is unchanged, even when it matches nothing: the entry keeps its judged
    result and joins the untargeted fallback."""
    entry = unexpected_entry(lamp_arm, requirement="REQ-001")
    del entry["obligation"]
    write_ledger(lamp_arm, entry)
    result, state = assessed_state(lamp_arm, monkeypatch)
    assert not [f for f in result["findings"] if f["code"] == "evidence.unexpected_obligation"]
    assert state.entry_results["EV-902"] == "pass"
    assert state.untargeted == {("REQ-001", "cad_valid"): ["pass"]}


def test_an_existing_part_keeps_its_interface_and_assembly_obligations(lamp_arm: Path) -> None:
    """Ported from #333's test_existing_equipment_carries_no_obligation_of_its_own (2ef059f8), rewritten: the
    interface the part mounts through is still checked, open until a producer shows it, and the assembly steps
    still give order and access rows. The clearance and sweep producers are Phase 4's: no row names them yet."""
    mounted(lamp_arm)
    seat_mount(lamp_arm)
    found = assessed(lamp_arm)
    assert found[FIT]["result"] == "unknown"
    access = found[f"assembly.access@op:{SEAT}"]
    assert access["obligation"]["subject"] == {"assembly_operation": SEAT}
    assert access["result"] == "unknown"


def test_a_record_without_existing_parts_decides_nothing(lamp_arm: Path) -> None:
    """No existing part, no decided row and no existing obligation (FR-005)."""
    record = view(load_record(lamp_arm))
    assert record_decided(record) == {}
    assert not [o for o in required_checks(record).obligations if o.family in EXISTING_FAMILIES]


def test_a_changed_range_stales_geometry_and_interface_evidence_but_not_the_rows(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """Ported from #333's ExistingEquipmentStaleness.test_a_changed_range_stales_cad_and_interface_evidence_and_no_
    purchase_check (test_impact.py, 2ef059f8). US1 scenario 6: the range joins the part's geometry, so evidence of
    the interface it mounts through is stale, and the five rows, purchase among them, never are."""
    mounted(lamp_arm)
    # the part's own geometry-domain evidence: a ledger pass of its cad_valid policy row (review r1, P1)
    version_sha = write_policy(lamp_arm, {"PN": MOUNT}, carried=("interface",))
    sealed_fit(lamp_arm, version_sha, write_packet)
    subject = {"PN": MOUNT}
    configuration = {"version": "v1", "manifest_sha256": version_sha}
    entry = ledger_entry(
        lamp_arm,
        version_sha,
        id="EV-902",
        obligation=POLICY,
        subject=subject,
        configuration=configuration,
        fingerprints=current_fingerprints(lamp_arm, subject),
    )
    write_ledger(lamp_arm, entry)
    found = assessed(lamp_arm)
    assert (found[FIT]["result"], found[POLICY]["result"]) == ("pass", "pass")
    before = fingerprints(lamp_arm)
    change_range(lamp_arm)
    changed = fp.changed_domains(before, fingerprints(lamp_arm))
    assert changed[MOUNT] == ("geometry",)
    assert "geometry" in changed[IF_ID]
    found = assessed(lamp_arm)
    assert found[FIT]["result"] == "stale"
    assert "geometry" in found[FIT]["reasons"][0]
    assert found[POLICY]["result"] == "stale"
    assert found[POLICY]["reasons"][0] == "EV-902 relied on geometry that changed"
    assert [found[row]["result"] for row in ROWS] == ["not_applicable"] * 5
    assert not [row for row in ROWS if "changed since" in " ".join(found[row]["reasons"])]
    obligations = required_checks(view(load_record(lamp_arm))).obligations
    stale = fp.stale_obligations([fp.SubjectOf(o, subject_of(o)) for o in obligations], changed)
    assert FIT in stale
    assert not set(ROWS) & set(stale)


def test_a_changed_range_stales_an_interface_that_names_the_part_by_occurrence(lamp_arm: Path) -> None:
    """Ported from #333's ExistingEquipmentStaleness.test_a_changed_range_stales_an_interface_that_names_the_part_
    by_occurrence (test_impact.py, 2ef059f8): an `@mount` end is the part its occurrence places."""
    mounted(lamp_arm, "@mount")
    before = fingerprints(lamp_arm)
    change_range(lamp_arm)
    assert "geometry" in fp.changed_domains(before, fingerprints(lamp_arm))[IF_ID]


def test_a_changed_cited_source_changes_only_the_source_digest(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """Ported from #333's ExistingEquipmentStaleness.test_a_changed_range_source_artifact_is_a_source_change
    (test_impact.py, 2ef059f8), narrowed by FR-006: the cited source joins `source` and not `geometry`, so the
    geometry digest and the rows hold, and a pass of the interface is stale for its source alone."""
    version_sha = mounted(lamp_arm, carried=("interface",))
    sealed_fit(lamp_arm, version_sha, write_packet)
    before = fingerprints(lamp_arm)
    change_source(lamp_arm)
    after = fingerprints(lamp_arm)
    assert fp.changed_domains(before, after)[MOUNT] == ("source",)
    assert before[MOUNT]["geometry"] == after[MOUNT]["geometry"]
    assert before[MOUNT]["source"] != after[MOUNT]["source"]
    found = assessed(lamp_arm)
    assert [found[row]["result"] for row in ROWS] == ["not_applicable"] * 5
    assert found[FIT]["result"] == "stale"


def cite_a_dimensions_file(root: Path) -> Path:
    """Cite a file, by artifact and its sha256, for the existing part's dimension range."""
    cited = root / "design" / DIMENSIONS_SOURCE
    cited.parent.mkdir(parents=True, exist_ok=True)
    cited.write_text("Desk thickness 18-40 mm\n", encoding="utf-8")

    def cite(document: dict[str, Any]) -> None:
        document["existing"]["dimensions"]["sources"] = [
            {
                "kind": "supplier",
                "reference": "Desk datasheet",
                "artifact": DIMENSIONS_SOURCE,
                "sha256": sha256(cited),
            }
        ]

    edit(root, f"parts/{MOUNT}/part.yaml", cite)
    return cited


@pytest.mark.parametrize("change", ["removed", "changed"])
def test_a_cited_dimensions_file_edited_alone_makes_the_interface_evidence_stale(
    lamp_arm: Path, write_packet: WritePacket, change: str
) -> None:
    """Lead note on bhn-iabc (after bhn-mol-592.1): `existing.dimensions` sources join `source`, which takes the
    cited file as read now. The file removed or changed with no record edit makes the sealed pass of the
    interface the existing part mounts through stale in `source`; the five record-decided rows hold."""
    with_mount(lamp_arm, (PRODUCT, MOUNT))
    edit(lamp_arm, "interfaces.yaml", critical)
    cited = cite_a_dimensions_file(lamp_arm)
    version_sha = build(lamp_arm, carried=("interface",))
    sealed_fit(lamp_arm, version_sha, write_packet)
    assert assessed(lamp_arm)[FIT]["result"] == "pass"
    if change == "removed":
        cited.unlink()
    else:
        cited.write_text(cited.read_text(encoding="utf-8") + "revised\n", encoding="utf-8")
    found = assessed(lamp_arm)
    assert found[FIT]["result"] == "stale"
    assert found[FIT]["reasons"][0] == "its inputs changed since the version was built: source"
    assert [found[row]["result"] for row in ROWS] == ["not_applicable"] * 5


def test_a_part_without_existing_keeps_its_digest(lamp_arm: Path) -> None:
    """A part without `existing` has the digests main 93a6ec61 gave it, by value (pinned above)."""
    record = load_record(lamp_arm)
    placed, _ = inventory(record.assembly, record.parts)
    found = fp.subject_fingerprints(view(record), placed, {})
    assert {key: found[key[0]][key[1]] for key in MAIN_DIGESTS} == MAIN_DIGESTS
