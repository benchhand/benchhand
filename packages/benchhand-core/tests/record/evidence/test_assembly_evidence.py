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
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record.evidence.obligations import JOINING_KINDS

from ..test_existing_parts import edit
from .conftest import WritePacket, build
from .test_evidence import packet
from .test_existing_evidence import assessed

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
    sha = build(lamp_arm)
    write_packet(lamp_arm, "access", packet(lamp_arm, dict.fromkeys(rows, "pass")), sha)
    found = assessed(lamp_arm)
    assert [(found[row]["result"], found[row]["sources"]) for row in rows[:2]] == [
        ("not_applicable", ["record"]),
        ("not_applicable", ["record"]),
    ]
    assert (found[rows[2]]["result"], found[rows[2]]["sources"]) == ("pass", ["hw/checks/v1/access"])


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
