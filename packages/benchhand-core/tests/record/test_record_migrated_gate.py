# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The store's refusal of a migrated_gate trace a save adds, changes or removes (spec 012, FR-053; bead
`bhn-tac25`): only `record migrate` writes the trace, so a save may keep it as the file has it and nothing more.

Each test saves into a copy of the converted lamp-arm record that holds record migrate's own DR-024, a design
decision with the trace, and reads the project folder back."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.record.decision_schema import DesignDecision, MigratedGate, Status1
from benchhand_core.record import documents, store
from benchhand_core.record.errors import RecordError
from benchhand_core.record.model import Decision

TRACED = "DR-024-layout-freeze-on-v4.md"
TRACE = "migrated_gate:\n  from: layout\n  to: parts\n"
PLAIN = "DR-003"  # a design decision that holds no trace
DECISIONS = documents.DECISIONS_DIR


def tree(root: Path) -> dict[str, bytes]:
    """Every file under `root` but the state folder `.benchhand/` (the lock and the transaction counter)."""
    found = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }
    return {path: data for path, data in found.items() if not path.startswith(".benchhand/")}


def decisions_of(root: Path) -> dict[str, bytes]:
    return {path: data for path, data in tree(root).items() if path.startswith(f"{DECISIONS}/")}


@pytest.fixture
def migrated(lamp_arm: Path) -> Path:
    """The lamp-arm record with a migrated decision, DR-024, as record migrate writes one: a design decision
    that is accepted and holds the trace."""
    front = DesignDecision(
        id="DR-024", kind="design", title="LAYOUT freeze on v4", date="2026-11-24", status=Status1.accepted,
        migrated_gate=MigratedGate(from_=Stage.layout, to=Stage.parts),
    )  # fmt: skip
    path, text = store.render_new_decision(
        Decision(
            slug="layout-freeze-on-v4",
            front=front,
            body="# LAYOUT freeze on v4\n\nThe human layout gate on v4.\n",
        )
    )
    assert path == f"{DECISIONS}/{TRACED}"
    (lamp_arm / path).write_text(text, encoding="utf-8")
    return lamp_arm


def traced(decision: Decision, trace: MigratedGate | None) -> Decision:
    """`decision` with `trace`, or with no trace field at all when `trace` is None."""
    fields = decision.front.model_dump(exclude={"migrated_gate"}, exclude_unset=True)
    if trace is not None:
        fields["migrated_gate"] = trace
    return dataclasses.replace(decision, front=type(decision.front).model_construct(**fields))


def refused(raised: pytest.ExceptionInfo[RecordError]) -> tuple[str, str | None, str | None]:
    [finding] = raised.value.findings()
    assert finding.action  # FR-044: the one next action
    return finding.code, finding.path, finding.pointer


def test_a_save_that_adds_a_trace_is_refused_with_one_finding_and_writes_nothing(migrated: Path) -> None:
    decision = traced(
        store.load_record(migrated).decisions[PLAIN], MigratedGate(from_=Stage.layout, to=Stage.parts)
    )
    before = tree(migrated)
    with pytest.raises(RecordError) as raised:
        store.save_decision(migrated, decision)
    assert refused(raised) == (
        "decision.migrated_gate",
        f"{DECISIONS}/{PLAIN}-{decision.slug}.md",
        "/migrated_gate",
    )
    assert decisions_of(migrated) == {p: d for p, d in before.items() if p.startswith(f"{DECISIONS}/")}
    assert "migrated_gate" not in tree(migrated)[f"{DECISIONS}/{PLAIN}-{decision.slug}.md"].decode()


def test_a_record_save_that_adds_a_trace_writes_none_of_its_files(migrated: Path) -> None:
    """The refusal comes before the transaction's first write: a changed product document saved in the same
    call stays as it was."""
    record = store.load_record(migrated)
    record.decisions[PLAIN] = traced(
        record.decisions[PLAIN], MigratedGate(from_=Stage.layout, to=Stage.parts)
    )
    record = dataclasses.replace(record, product=record.product.model_copy(update={"title": "Another title"}))
    before = tree(migrated)
    with pytest.raises(RecordError) as raised:
        store.save_record(migrated, record)
    assert refused(raised)[0] == "decision.migrated_gate"
    assert tree(migrated) == before


@pytest.mark.parametrize(
    "trace", [MigratedGate(from_=Stage.specify, to=Stage.concept), None], ids=["changed", "removed"]
)
def test_a_save_that_changes_or_removes_the_trace_on_disk_is_refused(
    trace: MigratedGate | None, migrated: Path
) -> None:
    record = store.load_record(migrated)
    key = TRACED.split("-layout")[0]
    decision = traced(record.decisions[key], trace)
    before = tree(migrated)
    with pytest.raises(RecordError) as raised:
        store.save_decision(migrated, decision)
    assert refused(raised) == ("decision.migrated_gate", f"{DECISIONS}/{TRACED}", "/migrated_gate")
    record.decisions[key] = decision
    with pytest.raises(RecordError) as raised:
        store.save_record(migrated, record)
    assert refused(raised)[0] == "decision.migrated_gate"
    assert tree(migrated) == before


def test_a_migrated_decision_saved_back_with_its_trace_unchanged_succeeds(migrated: Path) -> None:
    before = tree(migrated)
    store.save_record(migrated, store.load_record(migrated))
    store.save_decision(migrated, store.load_record(migrated).decisions["DR-024"])
    assert tree(migrated) == before
    assert TRACE in before[f"{DECISIONS}/{TRACED}"].decode()


def test_a_migrated_decision_changed_in_another_field_keeps_its_trace_byte_equal(migrated: Path) -> None:
    decision = store.load_record(migrated).decisions["DR-024"]
    store.save_decision(
        migrated, dataclasses.replace(decision, body=decision.body + "\nA note added later.\n")
    )
    written = (migrated / DECISIONS / TRACED).read_text(encoding="utf-8")
    assert "A note added later." in written and TRACE in written


@pytest.mark.parametrize(
    "damage",
    [
        pytest.param(lambda text: text.encode() + b"\n\xff\xfe broken\n", id="unreadable"),
        pytest.param(lambda text: b"---\n- draft\n---\n# A list, not a mapping\n", id="not-a-mapping"),
        pytest.param(lambda text: b"---\nnull\n---\n# Null front matter\n", id="null-front-matter"),
    ],
)
def test_a_save_without_a_trace_over_a_damaged_traced_file_is_refused_and_writes_nothing(
    damage, migrated: Path
) -> None:
    """A decision file that exists but can't be read, or whose front matter isn't a mapping, may hold a trace,
    so a save without one is refused rather than treating the file as new and dropping it (FR-053)."""
    key = TRACED.split("-layout")[0]
    decision = traced(store.load_record(migrated).decisions[key], None)
    target = migrated / DECISIONS / TRACED
    target.write_bytes(damage(target.read_text(encoding="utf-8")))
    before = tree(migrated)
    with pytest.raises(RecordError) as raised:
        store.save_decision(migrated, decision)
    assert refused(raised) == ("decision.migrated_gate", f"{DECISIONS}/{TRACED}", "/migrated_gate")
    assert "Repair or restore" in (raised.value.findings()[0].action or "")
    assert tree(migrated) == before


def test_a_new_decision_without_a_trace_still_saves(migrated: Path) -> None:
    decision = traced(store.load_record(migrated).decisions[PLAIN], None)
    decision = dataclasses.replace(
        decision, slug="fresh", front=decision.front.model_copy(update={"id": "DR-099", "title": "Fresh"})
    )
    store.save_decision(migrated, decision)
    assert "migrated_gate" not in (migrated / DECISIONS / "DR-099-fresh.md").read_text(encoding="utf-8")
