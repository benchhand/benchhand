# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The surface of the opt-in migration (spec 001, FR-075): the preview in the shape of the contract flow/migration,
the digest that binds it, and an apply that runs only on the preview the digest names, on a copy of the lamp-arm
record with legacy gate decisions added."""

from __future__ import annotations

import dataclasses
import shutil
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import violations
from benchhand_contracts.models.flow.migration_schema import PreviewStatus as ContractPreviewStatus
from benchhand_core.flow import migration as migration_module
from benchhand_core.flow import migration_surface as surface_module
from benchhand_core.flow.definition import Flow
from benchhand_core.flow.findings import NOT_REGULAR
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.migration import HYBRID, PREVIEW_CHANGED, SECTION_NOT_AVAILABLE, PreviewStatus
from benchhand_core.flow.migration_surface import (
    NO_FACTS,
    RESULT_SCHEMA_ID,
    MigrationArguments,
    MigrationTarget,
    run_migration,
)
from benchhand_core.record import documents
from benchhand_core.record.store import save_decision

from .conftest import PROTOTYPE_FLOW, SyntaxOnlyCel, verified_bundles
from .test_migration import (
    LEGACY_GATES,
    TODAY,
    Facts,
    facts_of,
    files_under,
    killed_record_writer,
    listings,
    stopped_record_writer,
    unlisted_decisions,
)

PREVIEW = MigrationArguments()


def _apply(digest: str) -> MigrationArguments:
    return MigrationArguments.model_validate({"apply": True, "preview_sha256": digest})


@pytest.fixture(scope="module")
def hybrid() -> Flow:
    source = (files("benchhand_core.flow") / "data" / "hybrid.yaml").read_bytes()
    load = load_flow(source, cel=SyntaxOnlyCel(), rule_lists=verified_bundles(PROTOTYPE_FLOW))
    assert load.flow is not None, load.issues
    return load.flow.flow


@pytest.fixture
def legacy(lamp_arm: Path) -> Path:
    for decision in LEGACY_GATES:
        save_decision(lamp_arm, decision)
    return lamp_arm


def _target(root: Path, flow: Flow) -> MigrationTarget:
    return MigrationTarget(flow, facts_of(root))


def _profile(root: Path) -> dict:
    return yaml.safe_load((root / documents.PRODUCT.path).read_text(encoding="utf-8"))["flow"]["definition"]


def test_the_engines_statuses_are_the_contracts() -> None:
    assert {status.value for status in PreviewStatus} == {status.value for status in ContractPreviewStatus}


def test_a_preview_is_the_contracts_result_and_writes_nothing(legacy: Path, hybrid: Flow) -> None:
    before = files_under(legacy)
    call = run_migration(legacy, PREVIEW, _target(legacy, hybrid), today=TODAY)
    assert files_under(legacy) == before
    wire = call.result.to_wire()
    assert violations(RESULT_SCHEMA_ID, wire) == []
    shown = wire["preview"]
    assert wire["applied"] is False and not call.refused
    assert shown["status"] == "ready" and shown["phase"]["value"]["id"] == "choose"
    commitments = shown["commitments"]["value"]
    assert [(c["kind"], c["decision"], c["migrated_from"]) for c in commitments] == [
        ("approach", "DR-013", "DR-013"),
        ("freeze", "DR-015", "DR-015"),
    ]
    assert [state["unconfirmed"] for state in shown["states"]["value"]["states"]] == [True, True]
    assert shown["failed_versions"] == {"available": True, "value": ["v1"]}
    assert shown["expected_checks"] == {"available": True, "value": ["sweep.full"]}
    assert shown["kept"][0] == {"decision": "DR-011", "gate": "intent"}


def test_a_section_the_facts_cant_supply_has_no_value_and_the_apply_refuses(
    legacy: Path, hybrid: Flow
) -> None:
    target = MigrationTarget(hybrid, NO_FACTS)
    shown = run_migration(legacy, PREVIEW, target, today=TODAY).result.preview
    wire = shown.model_dump(mode="json", exclude_none=True)
    assert shown.status.value == "incomplete"
    for section in ("phase", "states", "failed_versions", "expected_checks"):
        assert wire[section] == {"available": False}, section  # never an empty list
    before = files_under(legacy)
    applied = run_migration(legacy, _apply(shown.preview_sha256), target, today=TODAY)
    assert applied.refused and not applied.result.applied
    assert SECTION_NOT_AVAILABLE in {finding.code for finding in applied.findings}
    assert files_under(legacy) == before


def test_an_apply_of_the_shown_digest_makes_the_move_once(legacy: Path, hybrid: Flow) -> None:
    target = _target(legacy, hybrid)
    digest = run_migration(legacy, PREVIEW, target, today=TODAY).result.preview.preview_sha256
    applied = run_migration(legacy, _apply(digest), target, today=TODAY)
    assert applied.result.applied and not applied.refused and applied.findings == ()
    assert _profile(legacy) == {"id": HYBRID.id, "revision": HYBRID.revision}
    before = files_under(legacy)
    again = run_migration(legacy, _apply(digest), _target(legacy, hybrid), today=TODAY)
    assert again.refused and PREVIEW_CHANGED in {finding.code for finding in again.findings}
    shown = run_migration(legacy, PREVIEW, _target(legacy, hybrid), today=TODAY).result.preview
    rerun = run_migration(legacy, _apply(shown.preview_sha256), _target(legacy, hybrid), today=TODAY)
    assert shown.status.value == "migrated" and not rerun.refused and not rerun.result.applied
    assert files_under(legacy) == before


def test_an_apply_of_another_digest_refuses_with_the_new_preview_and_writes_nothing(
    legacy: Path, hybrid: Flow
) -> None:
    target = _target(legacy, hybrid)
    shown = run_migration(legacy, PREVIEW, target, today=TODAY).result.preview.preview_sha256
    before = files_under(legacy)
    refused = run_migration(legacy, _apply("0" * 64), target, today=TODAY)
    assert refused.refused and [finding.code for finding in refused.findings] == [PREVIEW_CHANGED]
    assert refused.result.preview.preview_sha256 == shown
    assert files_under(legacy) == before


def test_the_digest_binds_the_record_and_the_project_folder(
    legacy: Path, hybrid: Flow, tmp_path: Path
) -> None:
    digest = run_migration(
        legacy, PREVIEW, _target(legacy, hybrid), today=TODAY
    ).result.preview.preview_sha256
    assert (
        run_migration(legacy, PREVIEW, _target(legacy, hybrid), today=TODAY).result.preview.preview_sha256
        == digest
    )
    copy = tmp_path / "copy"
    shutil.copytree(legacy, copy)
    shown_copy = run_migration(copy, PREVIEW, _target(copy, hybrid), today=TODAY).result.preview
    assert (
        shown_copy.status.value == "ready" and shown_copy.preview_sha256 != digest
    )  # same record, other folder
    parts = LEGACY_GATES[3]  # a gate decision that gives no commitment, kept as it is
    save_decision(legacy, dataclasses.replace(parts, front=parts.front.model_copy(update={"id": "DR-018"})))
    changed = run_migration(legacy, PREVIEW, _target(legacy, hybrid), today=TODAY).result.preview
    assert changed.preview_sha256 != digest


# --- PR #184 round 4: an apply previews and lists only after the record journal settled ------------------------


@pytest.mark.parametrize("listing", ["plain", "would-refuse"])
def test_an_apply_that_meets_a_live_record_writer_gives_one_storage_busy_before_any_preview_or_listing(
    legacy: Path, hybrid: Flow, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, listing: str
) -> None:
    """PR #184 review r4, P1 (spec 001 FR-075, spec 005 FR-081): an apply previewed before its write session
    settled the record journal, so it refused with something other than storage.busy. A child holds a record
    transaction of assembly.yaml mid-way with the project lock. An apply of the digest shown before it waits out
    the lock's bound, here shortened, and gives exactly one storage.busy, and neither previews, judges nor lists a decision file first; `would-refuse` makes the decision
    folder a link the listing refuses. Every file of the project is byte-identical."""
    target = _target(legacy, hybrid)
    digest = run_migration(legacy, PREVIEW, target, today=TODAY).result.preview.preview_sha256
    if listing == "would-refuse":
        unlisted_decisions(legacy, tmp_path / "decisions-elsewhere")
    listed = listings(monkeypatch, migration_module)
    previewed: list[str] = []
    for module, name in ((surface_module, "preview"), (migration_module, "_judge")):
        real = getattr(module, name)

        def noted(*args: Any, real: Any = real, name: str = name, **kwargs: Any) -> Any:
            previewed.append(name)
            return real(*args, **kwargs)

        monkeypatch.setattr(module, name, noted)
    with stopped_record_writer(legacy):
        before = files_under(legacy)
        call = run_migration(legacy, _apply(digest), target, today=TODAY)
        after = files_under(legacy)

    assert call.refused and not call.result.applied
    assert [(finding.code, finding.path) for finding in call.findings] == [
        ("storage.busy", ".benchhand/lock")
    ]
    assert call.result.preview.status.value == "refused"
    assert (listed, previewed) == ([], [])
    assert after == before


def test_an_apply_over_an_interrupted_record_journal_restores_it_and_moves_on_the_digest_shown_before(
    legacy: Path, hybrid: Flow
) -> None:
    """PR #184 review r4, P1: a record writer of product.yaml is killed after its replace, so its journal is left
    and a preview outside a write session is refused while it stands. An apply of the digest shown before the
    writer ran settles the journal first, restoring product.yaml; the preview it then judges is the one that digest
    names, so it moves, and its result carries that same digest. The recovery is reported in the call's `records`,
    apart from its own findings and from the preview (PR #184 review r5, medium)."""
    target = _target(legacy, hybrid)
    digest = run_migration(legacy, PREVIEW, target, today=TODAY).result.preview.preview_sha256
    original = (legacy / documents.PRODUCT.path).read_text(encoding="utf-8")
    killed_record_writer(legacy, documents.PRODUCT.path, original + "# an interrupted edit\n")
    blocked = run_migration(legacy, PREVIEW, target, today=TODAY)
    assert [finding.code for finding in blocked.findings] == ["record.transaction_open"]

    applied = run_migration(legacy, _apply(digest), target, today=TODAY)

    assert applied.result.applied and not applied.refused and applied.findings == ()
    assert [finding.code for finding in applied.records] == ["record.transaction_recovered"]
    assert applied.result.preview.preview_sha256 == digest
    assert _profile(legacy) == {"id": HYBRID.id, "revision": HYBRID.revision}
    assert not (legacy / ".benchhand" / "record-txn" / "journal").exists()


@pytest.mark.parametrize("at", [documents.DECISIONS_DIR, documents.PRODUCT.path])
def test_an_apply_that_meets_a_dangling_link_in_its_session_reads_refuses_and_writes_nothing(
    legacy: Path, hybrid: Flow, at: str
) -> None:
    """PR #184 review r4, sweep (b), on the plain read path (security cut S13): a link inside the project is
    followed, so a dangling link at the decision folder or at product.yaml reads as absent. The record then no
    longer gives the preview the call names, so the apply refuses with flow.migration.preview_changed and nothing
    is written."""
    target = _target(legacy, hybrid)
    digest = run_migration(legacy, PREVIEW, target, today=TODAY).result.preview.preview_sha256
    link = legacy / at
    if link.is_dir():
        shutil.rmtree(link)
    else:
        link.unlink()
    link.symlink_to(f"gone-{link.name}")
    before = files_under(legacy)

    call = run_migration(legacy, _apply(digest), target, today=TODAY)

    assert call.refused and not call.result.applied
    assert [finding.code for finding in call.findings] == [PREVIEW_CHANGED]
    assert files_under(legacy) == before


def test_an_apply_whose_session_read_refuses_a_folder_named_like_a_decision_file(
    legacy: Path, hybrid: Flow
) -> None:
    """S13 review r2, P1: a folder named like a decision file is refused by the apply's session read as not a
    regular file. The call refuses with that finding."""
    (legacy / documents.decision_path("DR-900-a-folder.md")).mkdir()

    call = run_migration(legacy, _apply("0" * 64), MigrationTarget(hybrid, Facts(snapshot=None)), today=TODAY)

    assert call.refused and not call.result.applied
    assert [(finding.code, finding.path) for finding in call.findings] == [
        (NOT_REGULAR, documents.decision_path("DR-900-a-folder.md"))
    ]
