# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`record.write_decision` end to end in-process (spec 012, FR-013 and FR-050; bead `bhn-qnui`): the packaged
registry binds the body to its descriptor, and a call through the chain writes a design decision into the
converted lamp-arm record, or updates one, and reads it back. Each test reads the project folder afterwards."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.write_decision_schema import RecordWriteDecisionPayload
from benchhand_core.flow.boundary import WriteBoundary
from benchhand_core.middleware import (
    CallContext,
    ChainSlots,
    Envelope,
    Surface,
    ToolBody,
    ToolRegistry,
)
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.registry import REGISTRY_FOLDER
from benchhand_core.record import store
from benchhand_core.record.formats import join_front_matter
from benchhand_core.record.model import as_json
from benchhand_core.tools import record_write_decision
from benchhand_core.tools.record_write_decision import TOOL, record_write_decision_body
from flow.conftest import lamp_arm as lamp_arm  # a migrated lamp-arm project root

FLAGS_FILE = (
    Path(__file__).resolve().parents[4] / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml"
)
DAY = datetime.date(2026, 12, 3)
DECISIONS = "design/decisions"
INDEX = f"{DECISIONS}/index.md"
PINS = "DR-003-press-fit-pivot-pins.md"


def files_under(root: Path) -> dict[str, bytes]:
    """Every file of the project but the state folder and the chain's audit log, by relative path."""
    audit = f"{AUDIT_PATH.as_posix()}/"
    found = {
        path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()
    }
    return {path: data for path, data in found.items() if not path.startswith((".benchhand/", audit))}


def _stand_in(_call: object) -> Envelope:
    raise AssertionError("only record.write_decision runs in these tests")


def _bodies(body: ToolBody) -> dict[str, ToolBody]:
    shipped = json.loads((REGISTRY_FOLDER / "registry.json").read_text())["tools"]
    return {**{entry["descriptor"]["name"]: _stand_in for entry in shipped}, TOOL: body}


def call(root: Path | None, arguments: dict[str, Any]) -> Envelope:
    """One call of the tool through the chain: the arguments are validated against the shipped input schema."""
    body = record_write_decision_body(lambda: DAY)
    registry = ToolRegistry.load(
        _bodies(body), defined_flags=defined_flags(FLAGS_FILE), enabled_flags=frozenset()
    )
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    return registry.chain(ChainSlots()).call(TOOL, json.dumps(arguments).encode(), context)


def payload_of(shown: Envelope) -> dict[str, Any]:
    return shown.model_dump(mode="json")["payload"]


def test_a_new_decision_takes_the_next_number_and_is_read_back(lamp_arm: Path) -> None:
    """FR-005, FR-006, FR-012: the decision is dated by the tool, numbered after DR-010, written to its file,
    listed in the index, and the payload is what the file reads as."""
    shown = call(
        lamp_arm,
        {"title": "Use brass inserts", "status": "accepted", "body": "# Use brass inserts\n\nThey hold.\n"},
    )

    assert shown.status is EnvelopeStatus.ok, shown.findings
    assert payload_of(shown) == {
        "decision": "DR-011",
        "path": f"{DECISIONS}/DR-011-use-brass-inserts.md",
        "title": "Use brass inserts",
        "status": "accepted",
        "created": True,
        "rewritten": [],
    }
    read = store.read_decision(lamp_arm, "DR-011-use-brass-inserts.md")
    assert as_json(read.front) == {
        "id": "DR-011",
        "kind": "design",
        "title": "Use brass inserts",
        "date": "2026-12-03",
        "status": "accepted",
    }
    assert read.body == "# Use brass inserts\n\nThey hold.\n"
    assert "[DR-011](DR-011-use-brass-inserts.md)" in (lamp_arm / INDEX).read_text(encoding="utf-8")


def test_the_payload_is_built_with_the_generated_model(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0017: the output is the contract's payload model, which checks each field, not a mapping built by hand."""
    built: list[dict[str, Any]] = []

    class Spy(RecordWriteDecisionPayload):
        def __init__(self, **fields: Any) -> None:
            super().__init__(**fields)
            built.append(fields)

    monkeypatch.setattr(record_write_decision, "RecordWriteDecisionPayload", Spy)

    shown = call(lamp_arm, {"decision_id": "DR-002", "status": "superseded", "superseded_by": ["DR-004"]})

    assert shown.status is EnvelopeStatus.ok, shown.findings
    assert [fields["decision"] for fields in built] == ["DR-002"]
    assert payload_of(shown) == RecordWriteDecisionPayload(**built[0]).model_dump(
        mode="json", exclude_none=True
    )


def test_a_retitle_renames_the_file_rewrites_the_links_and_reads_back(lamp_arm: Path) -> None:
    """FR-013, IR-214: the title and the file name change, the id stays, and the index cites the new file name."""
    with (lamp_arm / "design/parts/LMP-0001/part.yaml").open("a", encoding="utf-8") as note:
        note.write(f"# pins: [DR-003](../../decisions/{PINS})\n")
    new_name = "DR-003-press-fit-pivot-pins-with-a-shoulder.md"

    shown = call(lamp_arm, {"decision_id": "DR-003", "title": "Press-fit pivot pins, with a shoulder"})

    assert shown.status is EnvelopeStatus.ok, shown.findings
    assert payload_of(shown) == {
        "decision": "DR-003",
        "path": f"{DECISIONS}/{new_name}",
        "title": "Press-fit pivot pins, with a shoulder",
        "status": "superseded",
        "superseded_by": ["DR-004"],
        "created": False,
        "rewritten": [INDEX, "design/parts/LMP-0001/part.yaml"],
    }
    after = files_under(lamp_arm)
    assert f"{DECISIONS}/{PINS}" not in after and f"{DECISIONS}/{new_name}" in after
    assert f"../../decisions/{new_name})" in after["design/parts/LMP-0001/part.yaml"].decode()
    assert PINS not in after[INDEX].decode()
    assert store.read_decision(lamp_arm, new_name).front.title == "Press-fit pivot pins, with a shoulder"


def test_a_supersede_writes_superseded_by_and_keeps_the_file_name(lamp_arm: Path) -> None:
    shown = call(lamp_arm, {"decision_id": "DR-002", "status": "superseded", "superseded_by": ["DR-004"]})

    assert shown.status is EnvelopeStatus.ok, shown.findings
    assert payload_of(shown) == {
        "decision": "DR-002",
        "path": f"{DECISIONS}/DR-002-rebaseline-part-mass-targets-from-f3-references.md",
        "title": "Rebaseline part mass targets from F3 references",
        "status": "superseded",
        "superseded_by": ["DR-004"],
        "created": False,
        "rewritten": [],
    }
    read = store.read_decision(lamp_arm, "DR-002-rebaseline-part-mass-targets-from-f3-references.md")
    assert as_json(read.front)["superseded_by"] == ["DR-004"]
    assert as_json(read.front)["status"] == "superseded"
    store.load_record(lamp_arm)  # every decision still reads


def test_a_supersede_naming_no_existing_decision_is_refused_and_writes_nothing(lamp_arm: Path) -> None:
    before = files_under(lamp_arm)

    shown = call(lamp_arm, {"decision_id": "DR-002", "status": "superseded", "superseded_by": ["DR-099"]})

    assert shown.status is EnvelopeStatus.refused
    assert [finding.code for finding in shown.findings] == ["decision.reference"]
    assert files_under(lamp_arm) == before


def test_an_update_of_a_hand_edited_decision_the_contract_refuses_writes_nothing(lamp_arm: Path) -> None:
    """The edge of spec 012: a decision edited by hand into a shape the contract refuses is reported by validate,
    and the writer refuses to update it until it reads."""
    path = lamp_arm / DECISIONS / PINS
    edited = path.read_text(encoding="utf-8").replace("status: superseded", "status: mostly-superseded")
    path.write_text(edited, encoding="utf-8")
    before = files_under(lamp_arm)

    shown = call(lamp_arm, {"decision_id": "DR-003", "title": "Press-fit pivot pins, again"})

    assert shown.status is EnvelopeStatus.refused
    assert [(finding.code, finding.path) for finding in shown.findings] == [
        ("record.schema", f"{DECISIONS}/{PINS}")
    ]
    assert files_under(lamp_arm) == before


def test_an_update_of_an_unknown_decision_is_refused(lamp_arm: Path) -> None:
    before = files_under(lamp_arm)

    shown = call(lamp_arm, {"decision_id": "DR-077", "title": "Nothing to retitle"})

    assert shown.status is EnvelopeStatus.refused
    assert [finding.code for finding in shown.findings] == ["flow.decision.unknown"]
    assert files_under(lamp_arm) == before


def test_an_update_of_a_gate_decision_is_refused_because_flow_transition_writes_those(lamp_arm: Path) -> None:
    front = {
        "id": "DR-011",
        "kind": "gate",
        "title": "Provisional layout freeze of v3",
        "date": "2026-11-22",
        "status": "provisional",
        "gate": "layout_freeze",
        "stage": "layout",
        "approval": {"channel": "auto"},
    }
    gate = lamp_arm / DECISIONS / "DR-011-provisional-layout-freeze-of-v3.md"
    gate.write_text(join_front_matter(front, "# Provisional\n"), encoding="utf-8")
    before = files_under(lamp_arm)

    shown = call(lamp_arm, {"decision_id": "DR-011", "title": "Layout freeze, retitled"})

    assert shown.status is EnvelopeStatus.refused
    assert [(finding.code, finding.path) for finding in shown.findings] == [
        ("decision.not_design", f"{DECISIONS}/DR-011-provisional-layout-freeze-of-v3.md")
    ]
    assert [action.tool for action in shown.next_actions or []] == ["flow.transition"]
    assert files_under(lamp_arm) == before


def test_a_decision_that_becomes_a_gate_decision_before_the_lock_is_refused_on_the_locked_read(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kind is judged on the decision as the update reads it under the lock, not on an earlier look: a file that
    is a design decision when the call starts and a gate decision when the boundary takes its lock is refused."""
    gate = {
        "id": "DR-003",
        "kind": "gate",
        "title": "Press-fit pivot pins",
        "date": "2026-11-22",
        "status": "provisional",
        "gate": "layout_freeze",
        "stage": "layout",
        "approval": {"channel": "auto"},
    }
    swapped: dict[str, bytes] = {}

    class SwapsBeforeTheLock(WriteBoundary):
        def write(self, *args: Any, **kwargs: Any) -> Any:
            (lamp_arm / DECISIONS / PINS).write_text(join_front_matter(gate, "# Gate\n"), encoding="utf-8")
            swapped.update(files_under(lamp_arm))
            return super().write(*args, **kwargs)

    monkeypatch.setattr(record_write_decision, "WriteBoundary", SwapsBeforeTheLock)

    shown = call(lamp_arm, {"decision_id": "DR-003", "title": "Press-fit pivot pins, retitled"})

    assert shown.status is EnvelopeStatus.refused
    assert [(finding.code, finding.path) for finding in shown.findings] == [
        ("decision.not_design", f"{DECISIONS}/{PINS}")
    ]
    assert swapped and files_under(lamp_arm) == swapped


@pytest.mark.parametrize(
    ("arguments", "schema_path"),
    [
        pytest.param({"status": "accepted"}, "/else/required", id="a new decision with no title"),
        pytest.param({"title": "Use brass"}, "/else/required", id="a new decision with no status"),
        pytest.param(
            {"title": "Use brass", "status": "superseded"},
            "/else/properties/status/enum",
            id="a new decision already superseded",
        ),
        pytest.param({"decision_id": "DR-003"}, "/then/anyOf", id="an update that changes nothing"),
        pytest.param(
            {"title": "Use brass", "status": "accepted", "slug": "brass"},
            "/else/not",
            id="a new decision's slug",
        ),
    ],
)
def test_arguments_the_contract_refuses_never_reach_the_writer(
    lamp_arm: Path, arguments: dict[str, Any], schema_path: str
) -> None:
    before = files_under(lamp_arm)

    shown = call(lamp_arm, arguments)

    assert shown.status is EnvelopeStatus.error
    [finding] = shown.findings
    assert finding.code == "chain.validation.argument_invalid"
    assert finding.argument is not None
    assert finding.argument.schema_path.endswith(f"write-decision.schema.json#{schema_path}")
    assert files_under(lamp_arm) == before


def test_a_call_with_no_project_is_an_error() -> None:
    shown = call(None, {"title": "Use brass", "status": "accepted"})

    assert shown.status is EnvelopeStatus.error
    assert [finding.code for finding in shown.findings] == ["flow.migration.no_project"]
