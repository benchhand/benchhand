# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``fdm.print_readback`` over a kernel's print-file readback (design-v8.7 §6 FDM, C-12; M3.20a), and the rotation
an FDM part's hinted orientation gives its export request (M3.6's hints). The readback comes as ``kernel/export``'s
``output.readback`` holds it; the kernel suite reads real files back (``providers/kernel/tests/kernel``)."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.provider.protocol_schema import KernelPrintReadback
from benchhand_core.process.fdm import FdmPlugin
from benchhand_core.process.fdm.readback import export_rotation, print_readback
from benchhand_core.process.plugin import Part

PN = "LMP-0004"


def row(status: str, *fields: str, pn: str = PN, **more: Any) -> KernelPrintReadback:
    failures = [{"field": field, "message": f"{field} is wrong"} for field in fields]
    return KernelPrintReadback.model_validate({"pn": pn, "status": status, "failures": failures, **more})


def outcome(readback: list[KernelPrintReadback] | None) -> tuple[str, str | None, str]:
    found = print_readback(PN, readback)
    assert (found.check, found.subject, found.milestone.value) == ("fdm.print_readback", PN, "build")
    return found.status.value, found.reason, found.message


def test_a_readback_that_passed_with_no_failure_passes() -> None:
    assert outcome([row("pass")]) == (
        "pass",
        None,
        "lib3mf and trimesh read the print files back as asked for",
    )


def test_a_readback_that_failed_fails_naming_each_field() -> None:
    found = print_readback(PN, [row("fail", "3mf.unit", "stl.volume")])
    assert (found.status.value, found.reason) == ("fail", None)
    assert (
        found.message
        == "the print files read back wrong: 3mf.unit: 3mf.unit is wrong; stl.volume: stl.volume is wrong"
    )
    assert found.report == {"fields": ["3mf.unit", "stl.volume"]}


def test_a_host_without_lib3mf_gives_unknown_with_oracle_missing() -> None:
    assert outcome([row("unknown", reason="readback.oracle_missing")]) == (
        "unknown",
        "readback.oracle_missing",
        "the kernel host has no lib3mf or trimesh to read the print files back",
    )


def test_a_pass_that_names_the_missing_oracle_is_unknown_never_a_pass() -> None:
    """The contract lets a row pass with a reason; a pass with ``readback.oracle_missing`` is no evidence."""
    found = print_readback(PN, [row("pass", reason="readback.oracle_missing")])
    assert (found.status.value, found.reason) == ("unknown", "readback.oracle_missing")


def test_a_fail_that_also_names_a_reason_still_fails() -> None:
    found = print_readback(PN, [row("fail", "stl.closed", reason="readback.oracle_missing")])
    assert (found.status.value, found.reason) == ("fail", None)


@pytest.mark.parametrize(
    ("readback", "reason"),
    [
        (None, "readback.missing"),
        ([], "readback.missing"),
        ([row("pass", pn="LMP-0005")], "readback.missing"),
        ([row("unknown", reason="kernel.export_failed")], "readback.missing"),
        ([row("unknown")], "readback.missing"),
        ([row("pass", "stl.closed")], "readback.inconsistent"),
        ([row("pass", reason="kernel.export_failed")], "readback.inconsistent"),
        ([row("fail")], "readback.inconsistent"),
        ([row("unknown", "stl.closed", reason="readback.oracle_missing")], "readback.oracle_missing"),
        ([row("pass"), row("pass")], "readback.inconsistent"),
        ([row("pass"), row("fail", "stl.closed")], "readback.inconsistent"),
        ([row("unknown", reason="readback.not_compared")], "readback.not_compared"),
        ([row("pass", reason="readback.not_compared")], "readback.inconsistent"),
    ],
    ids=[
        "no readback",
        "an empty readback",
        "another part's readback",
        "unknown with another reason",
        "unknown with no reason",
        "a pass that lists a failure",
        "a pass with another reason",
        "a fail that lists none",
        "an oracle missing that lists a failure",
        "two passes for the part",
        "a pass and a fail for the part",
        "bodies the kernel couldn't compare",
        "a pass that names an uncompared body",
    ],
)
def test_a_readback_that_is_absent_or_contradicts_itself_is_unknown_never_a_pass(
    readback: list[KernelPrintReadback] | None, reason: str
) -> None:
    status, found, _ = outcome(readback)
    assert (status, found) == ("unknown", reason)


def part(**hints: Any) -> Part:
    document: dict[str, Any] = {"title": "Head", "supply": "make", "material": "petg", "process": "fdm"}
    if hints:
        document["hints"] = {"fdm": hints}
    return Part(PN, PartFile.model_validate(document))


def test_the_hinted_orientation_is_the_rotation_of_both_print_exports() -> None:
    requests = FdmPlugin().outputs(part(orientation={"axis": [1, 0, 0], "deg": 90}), None, None, {})
    assert [(each.role, export_rotation(each.arguments["orientation"])) for each in requests] == [
        ("print/LMP-0004.3mf", {"axis": [1.0, 0.0, 0.0], "deg": 90.0}),
        ("print/LMP-0004.stl", {"axis": [1.0, 0.0, 0.0], "deg": 90.0}),
    ]


def test_a_part_with_no_orientation_exports_with_no_rotation() -> None:
    requests = FdmPlugin().outputs(part(), None, None, {})
    assert [export_rotation(each.arguments["orientation"]) for each in requests] == [None, None]
