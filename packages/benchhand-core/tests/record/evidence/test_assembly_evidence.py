# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The assembly step evidence rows (spec 006 FR-020, FR-021, FR-026, FR-029; research R7): `assembly.order` and
`assembly.access` for every step, `assembly.joint` for every joining step and, decided by the record, for every
`place`, and the `not_applicable` access rows of a `bench` and a tool-free `hold`.

No oracle test: prototype #337 (merge 2e840b64) has no `place`, `bench` or `hold` rows, so these cases are the
plan's own (data-model.md "Evidence rows"), written from the spec's scenarios. #337's evidence-side cases, the
`cad.product_exports` row and its fingerprint, are ported in test_evidence.py. Nothing here copies prototype data,
and no test fetches or runs prototype code (FR-057, security S5). Each test runs the production path: it edits the
lamp-arm record, builds a version and assesses it.

The second half covers the fingerprints of assembly steps (spec 006 B5, research R8 and R19): `instructions` enters
no domain (FR-027), a retaining step's change stales the placed part's evidence (FR-020), and a part a `tool_access`
entry cites as `envelope_part` joins the step's access evidence and not its order evidence (FR-053). Each judges
qualified ledger evidence and a sealed packet's outcomes against the record as it stands now.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.guidelines import with_guideline_digests
from benchhand_core.record.evidence.obligations import JOINING_KINDS
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.evidence.view import view
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record

from ..test_existing_parts import edit
from .conftest import WritePacket, build
from .test_evidence import ledger_entry, packet, write_ledger
from .test_existing_evidence import assessed
from .test_item_subjects import GOLDEN, STEP, Fingerprints, _current, _give_step, _write_bytes

BASE, LINK, PIN = "LMP-0001", "LMP-0002", "LMP-0005"
KINDS = (
    "press_fit",
    "heat_set",
    "retaining_ring",
    "insert",
    "fasten",
    "join",
    "close",
    "adjust",
    "inspect",
    "disassemble",
    "place",
    "bench",
    "hold",
)
NOT_SOURCED = "retention of the joint is not a sourced fact"


def step(ident: str, kind: str, part: str, **extra: Any) -> dict[str, Any]:
    """A step of `kind` on `part`, with the fields its kind requires."""
    required: dict[str, Any] = {"id": ident, "kind": kind, "part": part}
    if kind in (
        "press_fit",
        "heat_set",
        "retaining_ring",
        "insert",
        "fasten",
        "join",
        "place",
        "disassemble",
    ):
        required |= {"into": BASE, "direction": [0, 0, -1]}
    if kind in ("press_fit", "heat_set", "retaining_ring"):
        required["interface"] = "IF-001"
    if kind in ("press_fit", "heat_set", "retaining_ring", "insert", "fasten", "join", "place"):
        required["acceptance"] = {"kind": "seated", "features": ["seat", "face"]}
    return {**required, **extra}


def place(ident: str, part: str, **extra: Any) -> dict[str, Any]:
    return step(ident, "place", part, **extra)


def fasten(ident: str, part: str = PIN) -> dict[str, Any]:
    return step(ident, "fasten", part)


def hold(ident: str, **extra: Any) -> dict[str, Any]:
    fixture = {"fixture": "bench jig", "orientation": [0, 0, 1]}
    duration = {
        "status": "known",
        "value": {"value": 1, "units": "h"},
        "basis": "user_declared",
        "sources": [{"kind": "user", "reference": "the hold", "origin": "product owner"}],
    }
    return step(ident, "hold", BASE, duration=duration, **fixture, **extra)


def statuses(root: Path, steps: list[dict[str, Any]], spare: str | None = None) -> dict[str, dict[str, Any]]:
    """The assessment's statuses by obligation id, over the lamp arm whose steps are `steps`. `spare` adds an
    occurrence `spare` of the ring part with that role."""

    def change(document: dict[str, Any]) -> None:
        document["operations"] = steps
        if spare is not None:
            document["occurrences"].append({"id": "spare", "PN": "LMP-0011", "role": spare})
            next(g for g in document["subassemblies"] if g["id"] == "arm_sub")["occurrences"].append("@spare")

    edit(root, "assembly.yaml", change)
    build(root)
    return assessed(root)


def test_a_place_retained_by_a_later_fasten_is_not_applicable_with_that_step_id(lamp_arm: Path) -> None:
    found = statuses(
        lamp_arm, [place("place-link", LINK, retained_by=["fasten-link"]), fasten("fasten-link")]
    )
    row = found["assembly.joint@op:place-link"]
    assert (row["result"], row["sources"], row["reasons"]) == (
        "not_applicable",
        ["record"],
        ["retained by fasten-link"],
    )


def test_the_retaining_fastens_coverage_names_the_placed_part(lamp_arm: Path) -> None:
    found = statuses(
        lamp_arm, [place("place-link", LINK, retained_by=["fasten-link"]), fasten("fasten-link")]
    )
    row = found["assembly.joint@op:fasten-link"]
    assert row["result"] == "unknown"
    assert row["reasons"][0].endswith("; coverage: the joint's retaining place steps hold the part")
    assert {"code": "joint.coverage", "subject": LINK} in row["causes"]
    assert NOT_SOURCED in row["reasons"][0]


@pytest.mark.parametrize("status", ["unknown", "not_applicable"])
def test_a_place_with_an_open_fact_holds_the_fact_and_its_reason_and_no_joint_covers_the_part(
    lamp_arm: Path, status: str
) -> None:
    fact = {"status": status, "reason": "the clip isn't chosen yet"}
    found = statuses(lamp_arm, [place("place-link", LINK, retained_by=fact), fasten("fasten-link")])
    row = found["assembly.joint@op:place-link"]
    assert (row["result"], row["sources"], row["reasons"]) == (
        "not_applicable",
        ["record"],
        [f"retained_by is {status}: the clip isn't chosen yet"],
    )
    assert not [r for r in found["assembly.joint@op:fasten-link"]["reasons"] if "coverage" in r or LINK in r]


@pytest.mark.parametrize(
    "steps",
    [
        pytest.param(
            [fasten("fasten-link"), place("place-link", LINK, retained_by=["fasten-link"])], id="earlier"
        ),
        pytest.param(
            [place("place-link", LINK, retained_by=["no-such-step"]), fasten("fasten-link")], id="none"
        ),
    ],
)
def test_a_place_retained_only_by_an_invalid_id_gives_no_coverage(
    lamp_arm: Path, steps: list[dict[str, Any]]
) -> None:
    found = statuses(lamp_arm, steps)
    assert not [r for r in found["assembly.joint@op:fasten-link"]["reasons"] if "coverage" in r or LINK in r]


@pytest.mark.parametrize("role", ["context", "kit", "tooling"])
def test_an_exempt_place_with_no_retainer_has_the_exempt_reason(lamp_arm: Path, role: str) -> None:
    found = statuses(lamp_arm, [place("place-spare", "@spare")], spare=role)
    row = found["assembly.joint@op:place-spare"]
    assert (row["result"], row["sources"], row["reasons"]) == (
        "not_applicable",
        ["record"],
        ["an exempt placement: the part is a context, tooling or kit part, which needs no retainer"],
    )


def test_a_product_place_with_no_retainer_stays_unknown(lamp_arm: Path) -> None:
    """Fail closed: no retainer and no exemption gives no decided row, so the joint is not a pass."""
    row = statuses(lamp_arm, [place("place-link", LINK)])["assembly.joint@op:place-link"]
    assert (row["result"], row["sources"]) == ("unknown", ["record"])
    assert row["reasons"] == ["what retains the placed part is not decided"]
    assert row["causes"] == [{"code": "joint.unretained", "subject": "place-link"}]


def test_the_access_row_of_a_bench_is_not_applicable_because_it_moves_nothing(lamp_arm: Path) -> None:
    bench = step("bench-base", "bench", BASE, sub_build="base_sub")
    row = statuses(lamp_arm, [bench])["assembly.access@op:bench-base"]
    assert (row["result"], row["sources"], row["reasons"]) == (
        "not_applicable",
        ["record"],
        ["a bench step moves nothing"],
    )


def test_every_hold_has_an_access_obligation(lamp_arm: Path) -> None:
    found = statuses(lamp_arm, [hold("hold-free"), hold("hold-tool", tools=["Pin punch"])])
    for ident in ("hold-free", "hold-tool"):
        obligation = found[f"assembly.access@op:{ident}"]["obligation"]
        assert obligation["family"] == "assembly.access"
        assert obligation["subject"] == {"assembly_operation": ident}


def test_a_hold_with_no_tool_has_a_not_applicable_access_row(lamp_arm: Path) -> None:
    row = statuses(lamp_arm, [hold("hold-free")])["assembly.access@op:hold-free"]
    assert (row["result"], row["sources"]) == ("not_applicable", ["record"])
    assert row["reasons"] == ["the hold names no tool, so nothing reaches the part"]


def test_a_hold_with_a_tool_has_an_open_access_row_with_no_record_decided_outcome(lamp_arm: Path) -> None:
    row = statuses(lamp_arm, [hold("hold-tool", tools=["Pin punch"])])["assembly.access@op:hold-tool"]
    assert (row["result"], row["sources"], row["reasons"]) == ("unknown", [], [])


@pytest.mark.parametrize("kind", sorted(JOINING_KINDS))
def test_each_joining_kind_gives_an_assembly_joint_row(lamp_arm: Path, kind: str) -> None:
    row = statuses(lamp_arm, [step("join-it", kind, PIN)])["assembly.joint@op:join-it"]
    assert row["obligation"]["subject"] == {"assembly_operation": "join-it"}
    assert (row["result"], row["sources"]) == ("unknown", ["record"])
    assert row["reasons"][0].startswith("retention of the joint is not a sourced fact")


def test_the_six_joining_kinds_are_the_specs(lamp_arm: Path) -> None:
    assert sorted(JOINING_KINDS) == ["fasten", "heat_set", "insert", "join", "press_fit", "retaining_ring"]


def test_every_step_has_an_order_and_an_access_obligation(lamp_arm: Path) -> None:
    steps = [
        step("s-" + kind.replace("_", "-"), kind, BASE, **extra)
        for kind, extra in (
            ("close", {"into": LINK, "closes": [PIN]}),
            ("adjust", {"acceptance": {"kind": "adjusted", "features": ["knob"]}}),
            ("inspect", {"acceptance": {"kind": "inspected", "features": ["face"]}}),
            ("disassemble", {}),
            ("bench", {"sub_build": "base_sub"}),
        )
    ] + [
        step(
            "s-hold", "hold", BASE, **{k: v for k, v in hold("x").items() if k not in ("id", "kind", "part")}
        )
    ]
    steps += [step("s-" + kind.replace("_", "-"), kind, PIN) for kind in sorted(JOINING_KINDS)]
    steps.append(place("s-place", LINK, retained_by=["s-fasten"]))
    found = statuses(lamp_arm, steps)
    for each in steps:
        for family in ("assembly.order", "assembly.access"):
            assert f"{family}@op:{each['id']}" in found
    assert {each["kind"] for each in steps} == set(KINDS)


def test_a_hold_naming_a_tool_only_in_tool_access_has_an_open_access_row(lamp_arm: Path) -> None:
    """The step normalizer reads a tool from `tools` and from `tool_access` alike, so the hold names a tool."""
    access = [{"tool": "Pin punch"}]
    row = statuses(lamp_arm, [hold("hold-access", tool_access=access)])["assembly.access@op:hold-access"]
    assert (row["result"], row["sources"], row["reasons"]) == ("unknown", [], [])


def test_a_place_of_a_missing_sub_build_with_a_retainer_stays_unknown(lamp_arm: Path) -> None:
    """`ghost` is a sub-build id no bench step builds: the place holds nothing, so no joint row is decided for it."""
    steps = [place("place-ghost", "ghost", retained_by=["fasten-link"]), fasten("fasten-link")]
    row = statuses(lamp_arm, steps)["assembly.joint@op:place-ghost"]
    assert (row["result"], row["sources"]) == ("unknown", ["record"])
    assert row["reasons"] == ["what retains the placed part is not decided"]
    assert row["causes"] == [{"code": "joint.unretained", "subject": "place-ghost"}]


def test_a_sealed_packet_cannot_override_a_record_decided_bench_or_tool_free_hold_row(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """A producer's pass for a row the record decides is ignored with a warning; its pass for an open access row
    (a hold that names a tool) still counts."""
    steps = [
        step("bench-base", "bench", BASE, sub_build="base_sub"),
        hold("hold-free"),
        hold("hold-tool", tools=["Pin punch"]),
    ]
    rows = ("assembly.access@op:bench-base", "assembly.access@op:hold-free", "assembly.access@op:hold-tool")
    edit(lamp_arm, "assembly.yaml", lambda document: document.update(operations=steps))
    sha = build(lamp_arm, carried=("access",))
    write_packet(lamp_arm, "access", packet(lamp_arm, dict.fromkeys(rows, "pass")), sha)
    found = assessed(lamp_arm)
    assert [(found[row]["result"], found[row]["sources"]) for row in rows[:2]] == [
        ("not_applicable", ["record"]),
        ("not_applicable", ["record"]),
    ]
    assert (found[rows[2]]["result"], found[rows[2]]["sources"]) == (
        "pass",
        [".benchhand/sealed/checks/v1/access"],
    )


def test_no_joint_reason_quotes_a_record_value_apart_from_the_decided_place_rows(lamp_arm: Path) -> None:
    """The fixed-text guarantee: no operation id or part number in a joint reason. Skipped: the place rows the
    record decides, which spec 006 FR-020 requires to name the retaining step ids and the authored reason."""
    steps = [
        place("place-link", LINK),
        place("place-ghost", "ghost", retained_by=["fasten-link"]),
        place("place-kept", PIN, retained_by=["fasten-link"]),
        fasten("fasten-link"),
    ]
    found = statuses(lamp_arm, steps)
    scanned = 0
    for ident, row in found.items():
        if not ident.startswith("assembly.joint@op:"):
            continue
        if row["result"] == "not_applicable":  # FR-020: a decided place row names its retaining steps
            continue
        for reason in row["reasons"]:
            assert not any(word in reason for word in ("place-", "fasten-", LINK, PIN)), reason
            scanned += 1
    assert scanned >= 2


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
    edit(root, "assembly.yaml", _add_steps)
    return root


def _entries(root: Path, sha: str, *obligations: tuple[str, str]) -> None:
    """A qualified ledger pass of each (family, step key) of `obligations` on v1, with the fingerprints of its
    family now. The record and the built version are read once for all of them."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    current = fp.with_cited_files(with_guideline_digests(view(record), built.guidelines), built.files)
    placed, _ = inventory(record.assembly, record.parts)

    def recorded(key: str, family: str) -> dict[str, str]:
        """The fingerprints a producer records for evidence of `family` on step `key`, as the assessment reads
        them."""
        subject = {"assembly_operation": key.removeprefix("op:")}
        return fp.fingerprints(current, placed, subject, built.current_geometry, family)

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
                fingerprints=recorded(key, family),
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
    edit(steps, "assembly.yaml", lambda data: _step(data, "tighten_cap").update(direction=[0, 1, 0]))
    found = _assessed(steps)
    assert found[ids[0]] == ("stale", ["EV-001 relied on interface that changed"])
    assert found[ids[1]] == ("stale", ["EV-002 relied on interface that changed"])


def test_a_change_to_an_unrelated_step_leaves_the_placed_parts_access_evidence_fresh_and_stales_its_order(
    steps: Path, built: tuple[Path, str]
) -> None:
    """The access check of the place reads no other step's entry; the order rule reads the whole sequence
    (bhn-mol-592.13), so its row holds every step."""
    _, sha = built
    _entries(steps, sha, (ACCESS, PLACE), (ORDER, PLACE))
    edit(steps, "assembly.yaml", lambda data: _step(data, "ring_base").update(direction=[0, 0, -1]))
    assert _results(steps, f"{ACCESS}@{PLACE}", f"{ORDER}@{PLACE}") == {
        f"{ACCESS}@{PLACE}": "pass",
        f"{ORDER}@{PLACE}": "stale",
    }


def _joint(data: Any, ident: str) -> dict[str, Any]:
    return next(joint for joint in data["joints"] if joint["id"] == ident)


@pytest.mark.parametrize("family", [ORDER, ACCESS])
def test_a_change_to_only_the_joint_a_retaining_step_names_stales_the_placed_parts_evidence(
    steps: Path, built: tuple[Path, str], family: str
) -> None:
    """FR-020: the retaining step names J-005 in `verify_joint`; the held placement relies on that joint record."""
    _, sha = built
    edit(steps, "assembly.yaml", lambda data: _step(data, "tighten_cap").update(verify_joint="J-005"))
    _entries(steps, sha, (family, PLACE))
    ident = f"{family}@{PLACE}"
    assert _results(steps, ident) == {ident: "pass"}
    edit(steps, "assembly.yaml", lambda data: _joint(data, "J-005").update(origin=[161, 0, 40]))
    assert _assessed(steps)[ident] == ("stale", ["EV-001 relied on interface that changed"])


@pytest.mark.parametrize("family", [ORDER, ACCESS])
def test_a_change_to_an_unrelated_joint_leaves_the_placed_parts_evidence_fresh(
    steps: Path, built: tuple[Path, str], family: str
) -> None:
    _, sha = built
    edit(steps, "assembly.yaml", lambda data: _step(data, "tighten_cap").update(verify_joint="J-005"))
    _entries(steps, sha, (family, PLACE))
    ident = f"{family}@{PLACE}"
    edit(steps, "assembly.yaml", lambda data: _joint(data, "J-008").update(origin=[361, 0, 40]))
    assert _results(steps, ident) == {ident: "pass"}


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
    edit(steps, "assembly.yaml", _cite(TOOL))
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
    edit(steps, "assembly.yaml", _cite(TOOL))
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
    edit(steps, "assembly.yaml", _cite(BOUGHT_TOOL))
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
    edit(steps, "assembly.yaml", _cite(TOOL))
    sha = build(steps, carried=("assembly",))
    ids = (f"{ORDER}@{FASTEN}", f"{ACCESS}@{FASTEN}")
    write_packet(steps, "assembly", packet(steps, {ids[0]: "pass", ids[1]: "pass"}), sha)
    assert _results(steps, *ids) == {ids[0]: "pass", ids[1]: "pass"}
    _grow(steps, pn)
    found = _assessed(steps)
    assert (found[ids[0]], found[ids[1]]) == (order, access)


def _subject_and_item_fingerprints(root: Path) -> tuple[Fingerprints, Fingerprints]:
    """`_current` of the subjects and of the item subjects, from one read of the record."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    record_view = fp.with_cited_files(with_guideline_digests(view(record), built.guidelines), built.files)
    placed, _ = inventory(record.assembly, record.parts)
    return (
        fp.subject_fingerprints(record_view, placed, built.current_geometry),
        fp.item_subject_fingerprints(record_view, placed, built.current_geometry),
    )


def test_an_instructions_only_change_changes_no_fingerprint(steps: Path) -> None:
    """US8 scenario 2 and FR-027: on every step, the retaining one included, the item subjects' too."""
    before = _subject_and_item_fingerprints(steps)
    words = ["Hold the collar while tightening."]
    edit(steps, "assembly.yaml", lambda data: [op.update(instructions=words) for op in data["operations"]])
    assert _subject_and_item_fingerprints(steps) == before
    edit(steps, "assembly.yaml", lambda data: _step(data, "tighten_cap").update(instructions=["Then stop."]))
    assert _subject_and_item_fingerprints(steps) == before


def test_the_lamp_arm_fingerprints_are_unchanged(built: tuple[Path, str]) -> None:
    root, _ = built
    found: Fingerprints = _current(root, item_subjects=False)
    assert {key: fp.digest(domains) for key, domains in found.items()} == GOLDEN
