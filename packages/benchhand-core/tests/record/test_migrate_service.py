# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""migrate() and undo(): the dry run on a prototype hw/ record, its refusals, and the deprecated apply,
--resume and --undo, on copies of the reference records (spec 003, FR-002, owner answer 003-Q4)."""

from __future__ import annotations

import os
import re
import shutil
import signal
from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml
from benchhand_contracts.models.record.product_schema import FlowDefinition
from benchhand_core.flow.findings import ALIAS_NOT_ALLOWED, CONTRACT, NOT_YAML
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.record.migrate import Migration, MigrationStatus, migrate, undo
from benchhand_core.record.model import as_json
from benchhand_core.record.rules import stage_documents
from benchhand_core.record.rules.stage_documents import shipped_stage_outputs
from benchhand_core.record.store import load_record
from benchhand_core.record.validate import validate
from record_support import convert

from .conftest import LAMP_ARM_HW, TEMPLATE_HW

LAMP_ARM_CHANGES = 10  # the files a lamp-arm migration changes


def _tree(folder: Path) -> dict[str, bytes]:
    """Every entry under `folder` (files by content, directories as <dir>)."""
    return {
        path.relative_to(folder).as_posix(): (path.read_bytes() if path.is_file() else b"<dir>")
        for path in sorted(folder.rglob("*"))
    }


def _copy(source: Path, root: Path) -> Path:
    shutil.copytree(source, root / "hw")
    return root


def _codes(findings: tuple) -> list[str]:  # type: ignore[type-arg]
    return [finding.code for finding in findings]


def _write_changes(root: Path, plan: Migration) -> None:
    """Write the dry run's changes over the hw/ copy: a record_version 3 record under hw/, as an apply of an
    earlier release left it."""
    for change in plan.changes:
        (root / change.path).write_text(change.after, encoding="utf-8")


def _refused_deprecated(result: Migration) -> None:
    assert result.status == MigrationStatus.refused
    [refusal] = result.refusals
    assert (refusal.code, refusal.path) == ("migrate.deprecated", "hw")
    assert result.changes == ()


@pytest.mark.parametrize("source", [LAMP_ARM_HW, TEMPLATE_HW], ids=["lamp-arm", "template"])
def test_a_reference_record_migrates_and_validates_with_no_findings(source: Path, tmp_path: Path) -> None:
    root = _copy(source, tmp_path / "project")
    plan = migrate(root)
    assert plan.status == MigrationStatus.ready
    assert (plan.findings, plan.remaining) == ((), ())
    converted = tmp_path / "converted"
    convert(source, converted)
    assert validate(converted, stage_outputs=shipped_stage_outputs()) == []
    load_record(converted)


def _flow_with(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str | None) -> None:
    """Point the packaged-flow source at a temporary file holding `text`, or at none."""
    flow = tmp_path / "packaged-flow.yaml"
    if text is not None:
        flow.write_text(text, encoding="utf-8")
    monkeypatch.setattr(stage_documents, "_packaged_flow_bytes", lambda _name: flow.read_bytes())


def _shipped_text_with_null_layout_outputs() -> str:
    text = stage_documents._packaged_flow_bytes().decode("utf-8")
    flow = yaml.safe_load(text)
    flow["stages"]["layout"]["outputs"] = None
    return yaml.safe_dump(flow)


UNREADABLE_FLOWS = {
    "missing": (None, CONTRACT),
    "not_yaml": ("stages: [unclosed\n  - : :\n", NOT_YAML),
    "schema_invalid": ("stages: {}\n", CONTRACT),
    "explicit_null_outputs": (_shipped_text_with_null_layout_outputs(), CONTRACT),
    "sequence_root": ("- a\n- b\n", CONTRACT),
    "cyclic_sequence_root": ("&x [*x]\n", ALIAS_NOT_ALLOWED),
    "cyclic_mapping": ("a: &x {b: *x}\n", ALIAS_NOT_ALLOWED),
    "oversized_version_directive": ("%YAML 1." + "9" * 5000 + "\n---\na: 1\n", NOT_YAML),
}
HANG_SECONDS = 20


@pytest.fixture
def _hang_fails_the_test() -> Iterator[None]:
    """A loop that never ends fails the test instead of hanging the run (SIGALRM, main thread)."""

    def expire(_signal: int, _frame: object) -> None:
        pytest.fail(f"still running after {HANG_SECONDS} s: a hang", pytrace=False)

    previous = signal.signal(signal.SIGALRM, expire)
    signal.alarm(HANG_SECONDS)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@pytest.mark.usefixtures("_hang_fails_the_test")
@pytest.mark.parametrize(("text", "code"), UNREADABLE_FLOWS.values(), ids=UNREADABLE_FLOWS.keys())
def test_a_packaged_flow_that_does_not_read_refuses_the_dry_run_with_a_named_finding_and_writes_nothing(
    text: str | None, code: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path / "project")
    before = _tree(root)
    _flow_with(monkeypatch, tmp_path, text)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert [(f.code, f.message) for f in result.findings] == [(code, "the packaged flow does not read")]
    assert str(tmp_path) not in repr(result)  # FR-040: no host path
    assert _tree(root) == before


@pytest.mark.parametrize("resume", [False, True], ids=["apply", "apply --resume"])
def test_an_apply_refuses_as_deprecated_before_it_reads_the_packaged_flow(
    resume: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path / "project")
    before = _tree(root)
    _flow_with(monkeypatch, tmp_path, None)
    _refused_deprecated(migrate(root, apply=True, resume=resume))
    assert _tree(root) == before


def test_a_packaged_flow_that_does_not_read_refuses_a_current_record_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path / "project")
    _write_changes(root, migrate(root))
    assert migrate(root).status == MigrationStatus.current
    _flow_with(monkeypatch, tmp_path, None)
    result = migrate(root)
    assert (result.status, _codes(result.findings)) == (MigrationStatus.refused, [CONTRACT])


def test_a_prototype_part_without_a_render_default_or_a_designation_needs_no_migrate_rule(
    tmp_path: Path,
) -> None:
    # Prototype PRs #332 (part.yaml render) and #331 (purchase.designation, with identity no longer required)
    # landed after reference_commit 412b5d9. A part record written before them keeps its bytes, reads as shown,
    # and its purchases, each named by identity, still validate.
    root = _copy(LAMP_ARM_HW, tmp_path / "project")
    assert not any(change.path.startswith("hw/parts/") for change in migrate(root).changes)
    converted = tmp_path / "converted"
    convert(LAMP_ARM_HW, converted)
    assert validate(converted, stage_outputs=shipped_stage_outputs()) == []
    parts = load_record(converted).parts.values()
    assert {part.render for part in parts} == {None}
    routes = [as_json(part)["intent"]["route"] for part in parts]
    purchases = [operation["purchase"] for route in routes for operation in route if "purchase" in operation]
    assert len(purchases) == 4  # LMP-0008 to LMP-0011; the shoulder pins are made to drawing
    assert all("identity" in purchase and "designation" not in purchase for purchase in purchases)


def test_the_dry_run_writes_nothing_and_states_each_change_as_a_diff(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    before = _tree(tmp_path)
    plan = migrate(root)
    assert _tree(tmp_path) == before
    assert not (root / "design").exists()
    product = next(change for change in plan.changes if change.path == "hw/product.yaml")
    assert product.rules == ("record-version", "human-approval")
    diff = product.diff()
    assert diff.startswith("--- a/hw/product.yaml\n+++ b/hw/product.yaml\n")
    assert "-record_version: 2\n+record_version: 3\n" in diff


def test_the_dry_run_validates_the_copy_under_design(tmp_path: Path) -> None:
    """The validation copy is laid out as a future apply copies it: a rule result that breaks the record is in
    `remaining`, named at its design/ path."""
    root = _copy(LAMP_ARM_HW, tmp_path)
    (root / "hw" / "bom.csv").write_text("level,PN\n")
    plan = migrate(root)
    assert plan.status == MigrationStatus.refused
    assert plan.remaining
    assert {(finding.path or "").split("/")[0] for finding in plan.remaining} == {"design"}


@pytest.mark.parametrize(
    "call",
    [
        lambda root: migrate(root, apply=True),
        lambda root: migrate(root, apply=True, resume=True),
        lambda root: migrate(root, resume=True),
        lambda root: undo(root / ".benchhand" / "migrate-backups" / "20260101T000000Z"),
    ],
    ids=["apply", "apply-resume", "resume", "undo"],
)
def test_apply_resume_and_undo_refuse_as_deprecated_and_write_nothing(tmp_path: Path, call) -> None:  # type: ignore[no-untyped-def]
    root = _copy(LAMP_ARM_HW, tmp_path)
    before = _tree(tmp_path)
    _refused_deprecated(call(root))
    assert _tree(tmp_path) == before


def test_migrating_a_record_version_3_record_is_a_no_op_that_still_validates(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    _write_changes(root, migrate(root))
    before = _tree(tmp_path)
    result = migrate(root)
    assert result.status == MigrationStatus.current
    assert _codes(result.findings) == ["migrate.current"]
    assert result.remaining == ()
    assert _tree(tmp_path) == before
    (root / "hw" / "bom.csv").write_text("level,PN\n")
    assert migrate(root).refusals  # a broken record_version 3 record is reported, not called fine


def _current_with_gate_decision(root: Path, gate: str, stage: str, transition: dict[str, str]) -> None:
    """Migrate the record at `root` in place to record version 3, and add an approved gate decision DR-021 on v3
    for `gate` at `stage` that names `transition`."""
    _write_changes(root, migrate(root))
    front = {
        "id": "DR-021",
        "kind": "gate",
        "title": f"{gate} of v3",
        "date": "2026-12-11",
        "status": "approved",
        "gate": gate,
        "stage": stage,
        "version": "v3",
        "transition": transition,
        "evidence_sha256": "ab" * 32,
        "approval": {"channel": "chat", "by": "the user", "quote": f"Yes, approve the {gate}."},
    }
    text = f"---\n{yaml.safe_dump(front, sort_keys=False)}---\n\n# {gate} of v3\n"
    (root / "hw" / "decisions" / f"DR-021-{gate.replace('_', '-')}-of-v3.md").write_text(
        text, encoding="utf-8"
    )


def _pin_profile(root: Path, definition: object) -> None:
    """Set hw/product.yaml's flow profile pin, `flow.definition`, to `definition`."""
    product = root / "hw" / "product.yaml"
    data = yaml.safe_load(product.read_text(encoding="utf-8"))
    data["flow"]["definition"] = definition
    product.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_a_current_record_with_a_decision_on_a_packaged_edge_validates_against_the_packaged_edges(
    tmp_path: Path,
) -> None:
    # Spec 012, FR-016: the dry run validates the copy against the packaged flow's edges as well as its stage
    # outputs, so a gate decision for its layout to parts edge is no undeclared transition.
    root = _copy(LAMP_ARM_HW, tmp_path)
    _current_with_gate_decision(root, "layout_freeze", "layout", {"from": "layout", "to": "parts"})

    result = migrate(root)

    assert result.status == MigrationStatus.current
    assert _codes(result.remaining) == []


@pytest.mark.parametrize("revision", [1, 2])
def test_a_hybrid_pinned_record_validates_against_the_hybrid_edges(tmp_path: Path, revision: int) -> None:
    # Spec 012, FR-016: a record pinned to hybrid revision 1 or 2 is validated against hybrid.yaml or
    # hybrid-2.yaml, whose brief gate sits on specify to concept; the legacy flow puts no gate on that edge.
    root = _copy(LAMP_ARM_HW, tmp_path)
    _current_with_gate_decision(root, "brief", "specify", {"from": "specify", "to": "concept"})
    _pin_profile(root, {"id": "hybrid", "revision": revision})

    result = migrate(root)

    assert result.status == MigrationStatus.current
    assert "decision.transition_undeclared" not in _codes(result.remaining)
    # The record's pin picks the revision: only hybrid revision 2's layout_freeze human step requires the
    # selection-currency fact (spec 013, FR-074).
    product = yaml.safe_load((root / "hw" / "product.yaml").read_text(encoding="utf-8"))
    flow = stage_documents.shipped_flow(FlowDefinition.model_validate(product["flow"]["definition"]))
    (layout_freeze,) = [gate for gate in flow.gates if gate.id == "layout_freeze"]
    human = [requirement.root for requirement in layout_freeze.requires.human or ()]
    assert (SELECTION_CURRENT_GUARD in human) is (revision == 2)


# hybrid revision 2's layout_freeze human requirement (flow/data/hybrid-2.yaml).
SELECTION_CURRENT_GUARD = "has(record.selection.current) && record.selection.current"


@pytest.mark.parametrize(
    "definition",
    [{"id": "hybrid", "revision": 3}, {"id": "other", "revision": 1}],
    ids=["another revision", "another profile"],
)
def test_an_unknown_profile_pin_declares_no_edge_and_keeps_the_legacy_stage_outputs(
    tmp_path: Path, definition: object
) -> None:
    # An unknown pin never falls back to the legacy edges: the legacy layout to parts decision is undeclared. The
    # legacy stage outputs stay, so no stage-document finding appears.
    root = _copy(LAMP_ARM_HW, tmp_path)
    _current_with_gate_decision(root, "layout_freeze", "layout", {"from": "layout", "to": "parts"})
    _pin_profile(root, definition)

    result = migrate(root)

    assert _codes(result.remaining) == ["decision.transition_undeclared"]


def test_prototype_pr_319_record_version_1_migrates_as_version_2(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    product = root / "hw" / "product.yaml"
    product.write_text(product.read_text().replace("record_version: 2", "record_version: 1", 1))
    plan = migrate(root)
    assert (plan.status, plan.from_version, plan.remaining) == (MigrationStatus.ready, 1, ())


@pytest.mark.parametrize("value", ["7", "'2'", "true", None])
def test_an_unknown_record_version_is_refused_and_nothing_changes(tmp_path: Path, value: str | None) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    product = root / "hw" / "product.yaml"
    replacement = "" if value is None else f"record_version: {value}\n"
    product.write_text(product.read_text().replace("record_version: 2\n", replacement, 1))
    before = _tree(tmp_path)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    [refusal] = result.refusals
    assert (refusal.code, refusal.path, refusal.pointer) == (
        "record.version_unsupported",
        "hw/product.yaml",
        "/record_version",
    )
    assert refusal.action
    assert _tree(tmp_path) == before


def test_a_product_file_past_the_byte_cap_or_not_a_regular_file_is_refused_unread(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    product = root / "hw" / "product.yaml"
    product.write_bytes(b"#" * (MAX_TEXT_BYTES + 1))
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert _codes(result.refusals) == ["record.too_large"]
    product.unlink()
    os.mkfifo(product)  # reading a FIFO with no writer would block
    assert _codes(migrate(root).refusals) == ["record.unreadable"]


def test_a_record_file_past_the_byte_cap_is_refused_unread_by_the_rewrite(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    (root / "hw" / "bom.csv").write_bytes(b"#" * (MAX_TEXT_BYTES + 1))
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    assert ("record.too_large", "hw/bom.csv") in [(finding.code, finding.path) for finding in result.refusals]


YAML_LIMIT = 1_048_576  # record.yaml_max_bytes by default


def _pad_past_the_yaml_limit(path: Path) -> None:
    """Pad the file at `path` by a comment to one byte past `record.yaml_max_bytes`, under the 4 MiB cap."""
    text = path.read_bytes()
    path.write_bytes(text + b"#" + b"x" * (YAML_LIMIT - len(text) - 1) + b"\n")
    assert path.stat().st_size == YAML_LIMIT + 1


def test_the_yaml_limit_is_in_force_for_the_first_read_of_the_product_file(tmp_path: Path) -> None:
    """hw/product.yaml is read bounded by `record.yaml_max_bytes` before its record version is known (bead
    bhn-kbhak); the run's raised value reads it."""
    root = _copy(LAMP_ARM_HW, tmp_path)
    _pad_past_the_yaml_limit(root / "hw" / "product.yaml")

    refused = migrate(root)
    raised = migrate(root, yaml_max_bytes=2 * YAML_LIMIT)

    assert (refused.status, refused.from_version) == (MigrationStatus.refused, None)
    assert [(f.code, f.path, f.subject) for f in refused.refusals] == [
        ("record.too_large", "hw/product.yaml", "record.yaml_max_bytes")
    ]
    assert raised.from_version == 2
    assert "record.too_large" not in _codes(raised.refusals)


def test_the_validation_copy_reads_a_yaml_file_bounded_by_the_limit(tmp_path: Path) -> None:
    """hw/assembly.yaml has no migrate rule, so only the validation copy reads it: bounded, so a file past
    `record.yaml_max_bytes` is refused at hw/ before the copy is validated."""
    root = _copy(LAMP_ARM_HW, tmp_path)
    _pad_past_the_yaml_limit(root / "hw" / "assembly.yaml")

    result = migrate(root)

    assert result.status == MigrationStatus.refused
    assert [(f.code, f.path, f.subject) for f in result.refusals] == [
        ("record.too_large", "hw/assembly.yaml", "record.yaml_max_bytes")
    ]
    assert migrate(root, yaml_max_bytes=2 * YAML_LIMIT).status == MigrationStatus.ready


def test_a_record_without_hw_is_refused(tmp_path: Path) -> None:
    shutil.copytree(LAMP_ARM_HW, tmp_path / "design")
    result = migrate(tmp_path)
    assert result.status == MigrationStatus.refused
    assert [(finding.code, finding.path) for finding in result.refusals] == [("record.missing", "hw")]


def test_a_deprecated_decision_is_refused_in_the_dry_run(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    decision = next((root / "hw" / "decisions").glob("DR-001-*.md"))
    decision.write_text(decision.read_text().replace("status: accepted", "status: deprecated", 1))
    before = _tree(tmp_path)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    [refusal] = result.refusals
    assert (refusal.code, refusal.path, refusal.pointer) == (
        "migrate.deprecated_status",
        f"hw/decisions/{decision.name}",
        "/status",
    )
    assert "accepted, rejected, or superseded" in (refusal.action or "")
    assert _tree(tmp_path) == before


def test_human_approval_key_is_reported_because_those_gates_now_ask(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    product = root / "hw" / "product.yaml"
    text = product.read_text()
    assert 'human_approval: "all"' in text
    product.write_text(text.replace('human_approval: "all"', 'human_approval: "key"', 1))
    result = migrate(root)
    assert result.status == MigrationStatus.ready
    [note] = [finding for finding in result.findings if finding.code == "migrate.gates_now_ask"]
    assert (note.severity.value, note.path, note.pointer) == (
        "info",
        "hw/product.yaml",
        "/flow/profile/human_approval",
    )
    # PolicyService reads the policy from the authored zone (spec 003 FR-001): the advice names that file, not hw/.
    for text in (note.message, note.action or ""):
        assert "design/policy.yaml" in text
        assert "hw/policy.yaml" not in text
    # record/policy 2.0.0 refuses auto on the commitment gates (FR-027): the advice excludes each of them by name,
    # and no suggestion sets one of them to auto.
    for gate in ("brief", "layout_freeze", "design_freeze", "release"):
        assert gate in (note.action or "")
        for text in (note.message, note.action or ""):
            assert not re.search(rf"\b{gate}\b\s*:\s*\{{\s*mode\s*:\s*auto", text)
    [change] = [change for change in result.changes if change.path == "hw/product.yaml"]
    assert "human_approval" not in change.after


def test_os_and_tool_junk_is_never_read_or_rewritten(tmp_path: Path) -> None:
    """Junk made unreadable would fail the run if anything read it or listed its directory."""
    root = _copy(LAMP_ARM_HW, tmp_path)
    junk = {
        "hw/.DS_Store": b"\x00\x01binary",
        "hw/decisions/._DR-001-three-link-revolute-lamp-arm-layout.md": b"\x00\x05\x16\x07AppleDouble",
        "hw/decisions/.DR-003-press-fit-pivot-pins.md.swp": b"b0VIM",
        "hw/__pycache__/x.cpython-312.pyc": b"\x00\xff",
        "hw/Thumbs.db": b"\xd0\xcf",
    }
    for path, content in junk.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(content)
    for path in junk:
        os.chmod(root / path, 0)
    os.chmod(root / "hw" / "__pycache__", 0)
    try:
        plan = migrate(root)
        assert plan.status == MigrationStatus.ready, plan.refusals
        assert len(plan.changes) == LAMP_ARM_CHANGES
    finally:
        os.chmod(root / "hw" / "__pycache__", 0o755)
        for path in junk:
            os.chmod(root / path, 0o644)
    assert {path: (root / path).read_bytes() for path in junk} == junk


def test_a_directory_that_cannot_be_listed_refuses_the_record(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    hidden = root / "hw" / "renders"
    hidden.mkdir()
    os.chmod(hidden, 0)
    try:
        result = migrate(root)
        assert result.status == MigrationStatus.refused
        assert _codes(result.refusals) == ["migrate.scan_failed"]
        assert result.refusals[0].path == "hw/renders"
    finally:
        os.chmod(hidden, 0o755)


def test_sealed_history_is_left_out_of_the_changes(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    hw = root / "hw"
    sealed = ["versions/v1/hw/product.yaml", "checks/v1/verification.csv", "releases/A/hw/bom.csv"]
    sources = ["product.yaml", "verification.csv", "bom.csv"]
    for path, source in zip(sealed, sources, strict=True):
        (hw / path).parent.mkdir(parents=True)
        shutil.copy(hw / source, hw / path)
    shutil.copytree(hw / "decisions", hw / "versions" / "v1" / "hw" / "decisions")
    history = ("versions", "checks", "releases")
    result = migrate(root)
    assert result.status == MigrationStatus.ready, result.refusals
    assert not [change for change in result.changes if change.path.split("/")[1] in history]


@pytest.mark.parametrize("ledger_converted", [False, True], ids=["ledger-changes", "no-ledger-change"])
def test_a_frozen_prototype_record_is_always_refused(tmp_path: Path, ledger_converted: bool) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    if ledger_converted:  # the verification ledger already in its version 3 form: no rule changes a ledger
        planned = next(change for change in migrate(root).changes if change.path == "hw/verification.csv")
        (root / planned.path).write_text(planned.after)
        assert "hw/verification.csv" not in [change.path for change in migrate(root).changes]
    product = root / "hw" / "product.yaml"
    text = product.read_text()
    product.write_text(text.replace("flow:\n", "flow:\n  frozen: {version: v1, evidence_sha256: abc}\n", 1))
    before = _tree(tmp_path)
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    [refusal] = result.refusals
    assert (refusal.code, refusal.pointer) == ("migrate.frozen_anchor", "/flow/frozen")
    assert "Phase 2" in (refusal.action or "")
    assert _tree(tmp_path) == before


def test_a_symlink_leaving_the_project_refuses_before_any_file_is_read(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path / "project")
    (tmp_path / "outside.md").write_text("outside\n")
    (root / "README.md").write_text("inside\n")
    (root / "hw" / "inside.md").symlink_to("../README.md")
    assert migrate(root).status == MigrationStatus.ready
    (root / "hw" / "outside.md").symlink_to(tmp_path / "outside.md")
    os.chmod(root / "hw" / "bom.csv", 0)  # a rule target that would fail the run if it were read
    try:
        result = migrate(root)
        assert result.status == MigrationStatus.refused
        [refusal] = result.refusals
        assert (refusal.code, refusal.path) == ("migrate.symlink_outside", "hw/outside.md")
    finally:
        os.chmod(root / "hw" / "bom.csv", 0o644)


def test_a_symbolic_link_to_a_directory_is_refused(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path / "project")
    (root / "docs").mkdir()
    (root / "docs" / "escape.md").symlink_to(tmp_path)  # a nested link a walk through it would meet
    (root / "hw" / "linked-docs").symlink_to("../docs")
    result = migrate(root)
    assert [(finding.code, finding.path) for finding in result.refusals] == [
        ("migrate.unsupported_layout", "hw/linked-docs")
    ]


@pytest.mark.parametrize(
    "target", ["../absent.md", "removed/../../README.md"], ids=["absent", "missing-folder"]
)
def test_a_symbolic_link_to_no_file_is_refused(tmp_path: Path, target: str) -> None:
    """The validation copy holds a linked file as a regular file with its target's bytes, so a link to nothing
    has nothing to copy and is refused, not followed by a write. A link through a folder that doesn't exist opens
    nothing either, though a lexical `..` would land on a real file."""
    root = _copy(LAMP_ARM_HW, tmp_path / "project")
    (root / "hw" / "missing.md").symlink_to(target)
    result = migrate(root)
    assert [(finding.code, finding.path) for finding in result.refusals] == [
        ("migrate.unsupported_layout", "hw/missing.md")
    ]
    assert not (root / "absent.md").exists()


def test_a_symlinked_hw_is_refused_before_anything_is_read(tmp_path: Path) -> None:
    other = _copy(LAMP_ARM_HW, tmp_path / "other")
    root = tmp_path / "project"
    root.mkdir()
    (root / "hw").symlink_to(other / "hw")
    before = _tree(other / "hw")
    result = migrate(root)
    assert _codes(result.refusals) == ["migrate.symlink_hw"]
    assert _tree(other / "hw") == before
    assert not (root / ".benchhand").exists()


def test_a_crlf_csv_keeps_its_line_endings_and_data_rows(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)
    bom = root / "hw" / "bom.csv"
    crlf = bom.read_bytes().replace(b"\n", b"\r\n")
    bom.write_bytes(crlf)
    [change] = [change for change in migrate(root).changes if change.path == "hw/bom.csv"]
    header, rest = crlf.split(b"\r\n", 1)
    migrated_header, migrated_rest = change.after.encode("utf-8").split(b"\r\n", 1)
    assert migrated_rest == rest
    assert migrated_header == header.replace(b"specification_ref", b"specification_reference").replace(
        b"specification_rev", b"specification_revision"
    )


def test_a_cleanup_failure_of_the_validation_copy_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path)

    def stuck(path: Path) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(shutil, "rmtree", stuck)
    result = migrate(root)
    assert result.status == MigrationStatus.ready
    assert "migrate.cleanup_failed" in _codes(result.findings)


def _relink(path: Path, moved: Path) -> None:
    """Move `path` to `moved` and leave a symbolic link to it in its place."""
    shutil.move(path, moved)
    path.symlink_to(moved)


def test_a_linked_product_yaml_is_refused_before_it_is_read(tmp_path: Path) -> None:
    root = _copy(LAMP_ARM_HW, tmp_path / "project")
    _relink(root / "hw" / "product.yaml", tmp_path / "product.yaml")
    os.chmod(tmp_path / "product.yaml", 0)  # reading it would refuse with record.unreadable instead
    try:
        result = migrate(root)
        assert [(f.code, f.path) for f in result.refusals] == [
            ("migrate.unsupported_layout", "hw/product.yaml")
        ]
    finally:
        os.chmod(tmp_path / "product.yaml", 0o644)
    assert not (root / ".benchhand").exists()


def _prototype_decision(extra: str) -> str:
    return f"---\nstatus: accepted\ndate: 2026-11-24\n{extra}---\n\n# LAYOUT freeze on v4\n"


TRACE = "migrated_gate:\n  from: layout\n  to: parts\n"


@pytest.mark.parametrize(
    "extra", [TRACE, f"gate:\n  from: intent\n  to: specify\n{TRACE}"], ids=["trace only", "trace and gate"]
)
def test_a_prototype_decision_that_already_holds_a_migrated_gate_refuses_the_record(
    extra: str, tmp_path: Path
) -> None:
    """Only the migration writes migrated_gate, so a prototype decision that already holds one would pass for the
    migrator's provenance: the record is refused, and the finding names the decision and quotes none of the
    key's values."""
    root = _copy(LAMP_ARM_HW, tmp_path)
    decision = root / "hw" / "decisions" / "DR-024-layout-freeze-on-v4.md"
    decision.write_text(_prototype_decision(extra), encoding="utf-8")
    before = _tree(root / "hw")
    result = migrate(root)
    assert result.status == MigrationStatus.refused
    [refusal] = result.refusals
    assert (refusal.code, refusal.path, refusal.pointer, refusal.subject) == (
        "migrate.migrated_gate_reserved",
        "hw/decisions/DR-024-layout-freeze-on-v4.md",
        "/migrated_gate",
        "DR-024",
    )
    assert not any(
        word in f"{refusal.message} {refusal.action}" for word in ("layout", "parts", "intent", "specify")
    )
    assert _tree(root / "hw") == before


def test_a_migrated_gate_the_migration_wrote_migrates_again_unchanged(tmp_path: Path) -> None:
    """The migration's own output keeps its trace: a second dry run over it changes nothing, refuses nothing."""
    root = _copy(LAMP_ARM_HW, tmp_path)
    decision = root / "hw" / "decisions" / "DR-024-layout-freeze-on-v4.md"
    decision.write_text(_prototype_decision("gate:\n  from: layout\n  to: parts\n"), encoding="utf-8")
    _write_changes(root, migrate(root))
    assert "migrated_gate:" in decision.read_text(encoding="utf-8")
    again = migrate(root)
    assert again.refusals == () and again.changes == ()


def _two_level(root: Path) -> Path:
    """A copy of the lamp-arm record whose arm subassembly nests in the base subassembly: two levels deep."""
    _copy(LAMP_ARM_HW, root)
    path = root / "hw" / "assembly.yaml"
    text = path.read_text(encoding="utf-8")
    assert "  - id: arm_sub\n" in text
    path.write_text(
        text.replace("  - id: arm_sub\n", "  - id: arm_sub\n    parent: base_sub\n"), encoding="utf-8"
    )
    return root


def test_migrate_validates_its_copy_against_the_depth_limit_it_is_given(tmp_path: Path) -> None:
    root = _two_level(tmp_path / "project")

    default = migrate(root)
    lowered = migrate(root, max_depth=1)

    assert "assembly.too_large" not in _codes(default.remaining)
    assert lowered.status == MigrationStatus.refused
    [refusal] = [item for item in lowered.remaining if item.code == "assembly.too_large"]
    assert "past the limit of 1 (assembly.max_depth)" in refusal.message


def test_migrate_validates_its_copy_against_the_quote_limit_it_is_given(tmp_path: Path) -> None:
    """A finding names an evidence path only within `record.quote_max_chars`; past it, only "the evidence path"."""
    root = _copy(LAMP_ARM_HW, tmp_path / "project")
    matrix = root / "hw" / "verification.csv"
    lines = matrix.read_text(encoding="utf-8").splitlines()
    lines[1] = 'REQ-001,T,"Measure head travel.",pass,docs/no-such-evidence.txt'
    matrix.write_text("\n".join(lines) + "\n", encoding="utf-8")

    default = migrate(root)
    lowered = migrate(root, quote_max_chars=5)

    named = [
        item.message for item in default.remaining if "evidence docs/no-such-evidence.txt" in item.message
    ]
    assert len(named) == 1, [item.message for item in default.remaining]
    [hidden] = [
        item.message
        for item in lowered.remaining
        if item.message.startswith("row 0 (line 2): the evidence path")
    ]
    assert "no-such-evidence" not in hidden
