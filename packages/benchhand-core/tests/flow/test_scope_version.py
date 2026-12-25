# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An approval's scope against the sealed snapshot of the version it names (spec 012, FR-024; bead `bhn-3jiwa`).

Each case seals v1 as the host does (`host_seal`: spec 003's seal, whose record snapshot holds every file of
design/, decisions and product.yaml among them), then runs `transition` on the lamp-arm record. An approval whose
record, in a file its scope relies on, reads otherwise than v1's snapshot holds it, or not at all, is refused with
`approval.scope_version_mismatch`, naming each such path and writing nothing: a cited file the seal didn't hold
that exists now among them, and product.yaml's use case. The approval's own decision and stage move are not among
those files, so a second approval on the same version passes. A version the prototype sealed under hw/ holds no
cited file, so it proves none, and the refusal says a new version is needed.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow.approval_scope import item_scope, side_scope
from benchhand_core.flow.snapshot import Sealed, mismatched_paths, read_sealed
from benchhand_core.flow.transition import FlowResult, transition
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.evidence.reader import file_state
from benchhand_core.record.impact.sides import current_side
from benchhand_core.record.store import load_record
from record.evidence.conftest import build_legacy, host_seal, seal
from record.selection.test_confirm import confirm, publish
from record.selection.test_confirm import ready as ready  # noqa: F401 - the fixture
from repo_support import CHECKOUT

from .test_sealed_upgrade_approval import EXPECTED_FINDINGS, _built_as_prototype
from .transition_support import (
    POLICY_FILE,
    PRODUCT,
    _answer_storage,
    _approval_request,
    _approve,
    _at,
    _decision,
    _project,
    _stage_of,
    _state,
    _Synthetic,
    _walk_to,
)
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture
from .transition_support import shipped_flow as shipped_flow  # noqa: F401 - the fixture

INTERFACES = "design/interfaces.yaml"
# A file part LMP-0010's record cites as an artifact, which v1's snapshot holds.
INSERT = "design/parts/LMP-0010/sources/lampholder-insert-requirement.md"
MODEL = "design/parts/LMP-0010/model.py"
MANIFEST = ".benchhand/sealed/versions/v1/manifest.json"
DECISIONS = "design/decisions"
PRODUCT_YAML = "design/product.yaml"
GUIDELINE_DIR = "design/manufacturing/guidelines"
GUIDELINE = f"{GUIDELINE_DIR}/fdm.project.coupon.yaml"
COUPON = "design/parts/LMP-0010/sources/coupon.txt"
OTHER_COUPON = "design/parts/LMP-0010/sources/other.txt"
SHIPPED = CHECKOUT / "reference/skills/cad-record/assets/manufacturing/guidelines"
README = "design/manufacturing/guidelines/README.md"
LEGACY_V1 = "hw/versions/v1"


def _edit_description(root: Path) -> None:
    """Edit the first interface's description, as a person could after v1 was sealed."""
    path = root / INTERFACES
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["interfaces"][0]["description"] = "Edited after v1 was sealed."
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _sealed_files(root: Path) -> dict[str, str]:
    files: dict[str, str] = json.loads((root / MANIFEST).read_text(encoding="utf-8"))["files"]
    return files


def test_an_approval_after_an_interface_description_edit_on_the_sealed_version_is_refused(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """Build and seal v1, edit an interface description, approve v1: the approval is refused."""
    _at(lamp_arm, "intent")
    host_seal(lamp_arm, {})
    _edit_description(lamp_arm)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.path, f.pointer) for f in result.findings] == [
        ("approval.scope_version_mismatch", "design/decisions", "/version"),
        ("approval.scope_version_mismatch", INTERFACES, None),
    ]
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "intent"


def test_the_refusal_names_each_differing_path_the_scope_relies_on_and_writes_nothing(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """A document whose value differs, a part's model source and a cited file the snapshot holds, each edited after
    the seal, are each named, in path order. An edit of a file the scope doesn't rely on, a note no record document
    cites, is not named."""
    _at(lamp_arm, "intent")
    host_seal(lamp_arm, {})
    assert f"record/{INSERT.removeprefix('design/')}" in _sealed_files(lamp_arm)
    _edit_description(lamp_arm)
    (lamp_arm / MODEL).write_text("# the part edited after the seal\n", encoding="utf-8")
    (lamp_arm / INSERT).write_text("The insert requirement, edited after the seal.\n", encoding="utf-8")
    (lamp_arm / "design/notes.md").write_text("A note no record document cites.\n", encoding="utf-8")
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.path) for f in result.findings[1:]] == [
        ("approval.scope_version_mismatch", INTERFACES),
        ("approval.scope_version_mismatch", MODEL),
        ("approval.scope_version_mismatch", INSERT),
    ]
    assert result.findings[1].message == (
        "the sealed record snapshot of the approval's version holds this file otherwise or not at all, and the "
        "approval's scope relies on it"
    )
    assert result.next_actions
    assert _project(lamp_arm) == before
    assert not list((lamp_arm / "design/decisions").glob("DR-011-*"))


def test_a_second_approval_on_the_same_version_is_not_refused_for_the_first_ones_decision_or_stage_move(
    ready: Path, shipped_flow: LoadedFlow
) -> None:
    """The shipped flow on the lamp-arm record with a confirmed selection, sealed as v1 at ground: the intent gate's
    approval on v1 writes its decision and moves the stage, both in files v1's snapshot holds, and the variant gate's
    approval on the same v1 then passes."""
    assert publish(ready, confirm(ready)).decision_id == "DR-011"
    (ready / POLICY_FILE).write_text(yaml.safe_dump({"policy_version": 1}), encoding="utf-8")
    _answer_storage(ready)
    _walk_to(ready, "ground")
    host_seal(ready, {})
    held = _sealed_files(ready).keys()
    assert "record/product.yaml" in held
    assert [key for key in held if key.startswith("record/decisions/DR-011-")]
    state = replace(_state(ready, shipped_flow), facts=_Synthetic())
    assert transition(state).stage is Stage.intent

    intent = _approve(state, version="v1", request=_approval_request())
    assert (intent.status, intent.stage, intent.decision_id) == (EnvelopeStatus.ok, Stage.specify, "DR-012")
    assert transition(state).stage is Stage.concept
    variant = _approve(state, version="v1", request=_approval_request())

    assert (variant.status, variant.reason, variant.stage) == (EnvelopeStatus.ok, None, Stage.layout)
    assert variant.decision_id == "DR-013"
    assert [
        (_decision(ready, ident).gate, _decision(ready, ident).version) for ident in ("DR-012", "DR-013")
    ] == [
        ("intent", "v1"),
        ("variant", "v1"),
    ]
    assert yaml.safe_load((ready / PRODUCT).read_text(encoding="utf-8"))["flow"]["stage"] == "layout"


def _refusal(result: FlowResult) -> list[tuple[str, str | None]]:
    return [(f.code, f.path) for f in result.findings]


def test_a_cited_file_missing_when_the_version_was_sealed_is_refused_once_it_exists_again(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """The insert source part LMP-0010 cites is absent through the build and the seal, so v1's snapshot doesn't hold
    it; restored before the approval, the scope fingerprints bytes v1 never held, and the approval is refused."""
    _at(lamp_arm, "intent")
    kept = lamp_arm.parent / "kept.md"
    shutil.move(lamp_arm / INSERT, kept)
    host_seal(lamp_arm, {})
    assert f"record/{INSERT.removeprefix('design/')}" not in _sealed_files(lamp_arm)
    shutil.move(kept, lamp_arm / INSERT)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert _refusal(result) == [
        ("approval.scope_version_mismatch", DECISIONS),
        ("approval.scope_version_mismatch", INSERT),
    ]
    assert _project(lamp_arm) == before


def test_an_edit_of_the_use_case_after_the_seal_is_refused_naming_product_yaml(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """A use-case fact the part and concept fingerprints read, edited in product.yaml after v1 was sealed."""
    _at(lamp_arm, "intent")
    host_seal(lamp_arm, {})
    path = lamp_arm / PRODUCT
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["use_case"]["environment"]["temperature"]["reason"] = "Asked again after v1 was sealed."
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert _refusal(result) == [
        ("approval.scope_version_mismatch", DECISIONS),
        ("approval.scope_version_mismatch", PRODUCT_YAML),
    ]
    assert _project(lamp_arm) == before


def test_a_cited_file_deleted_after_the_seal_gives_the_incomplete_scope_and_then_the_mismatch(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """v1's snapshot holds the insert source, deleted since: its items can't be fingerprinted (FR-069) and the record
    differs from v1 there (FR-024). The refusal leads with the incomplete scope, and keeps the mismatch after it."""
    _at(lamp_arm, "intent")
    host_seal(lamp_arm, {})
    (lamp_arm / INSERT).unlink()
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.path, f.subject) for f in result.findings] == [
        ("approval.scope_incomplete", DECISIONS, None),
        ("approval.item_unreadable", INSERT, "joint:J-009"),
        ("approval.item_unreadable", INSERT, "part:LMP-0010"),
        ("approval.scope_version_mismatch", DECISIONS, None),
        ("approval.scope_version_mismatch", INSERT, None),
    ]
    assert _project(lamp_arm) == before


def test_an_edit_of_a_file_in_the_guideline_folder_that_is_no_guideline_is_not_refused(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """A README beside the guideline sets, sealed with v1 and edited since: guideline discovery reads only *.yaml
    files and no record document cites it, so the approval passes."""
    _at(lamp_arm, "intent")
    (lamp_arm / README).parent.mkdir(parents=True, exist_ok=True)
    (lamp_arm / README).write_text("Our guideline sets.\n", encoding="utf-8")
    host_seal(lamp_arm, {})
    assert f"record/{README.removeprefix('design/')}" in _sealed_files(lamp_arm)
    (lamp_arm / README).write_text("Our guideline sets, described after the seal.\n", encoding="utf-8")

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id, result.findings) == (EnvelopeStatus.ok, "DR-011", ())
    assert _decision(lamp_arm, "DR-011").version == "v1"


def test_a_prototype_version_that_holds_no_copy_of_a_cited_file_is_refused_until_a_new_version_is_sealed(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """v1 sealed under hw/ as the prototype sealed it, whose snapshot holds no cited file: nothing proves the insert
    source the scope relies on, though it reads as it did, so the approval is refused and says why."""
    _at(lamp_arm, "intent")
    build_legacy(lamp_arm)
    folder = lamp_arm / LEGACY_V1
    (folder / "record" / INSERT.removeprefix("design/")).unlink(missing_ok=True)
    fields = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    del fields["files"]
    seal(folder, **fields)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert _refusal(result) == [
        ("approval.scope_version_mismatch", DECISIONS),
        ("approval.scope_version_mismatch", INSERT),
    ]
    assert result.findings[1].message == (
        "the approval's version was sealed by the prototype under hw/, whose record snapshot holds no copy of this "
        "file a record document cites, so it can't prove the file the approval's scope relies on: the record needs "
        "a new version, sealed with the file"
    )
    assert _project(lamp_arm) == before


# The refusal of an approval whose version's snapshot doesn't upgrade (`transition._NOT_UPGRADED`).
NOT_UPGRADED = (
    "an approval needs the evidence digest of a built version, and the record snapshot of the version the call "
    "names doesn't upgrade to the current record version, so it forms none; the findings after this one name "
    "each upgrade gap"
)


def test_an_approval_on_a_prototype_sealed_version_is_refused_naming_the_gap(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _built_as_prototype(lamp_arm)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.path, f.pointer) for f in result.findings] == EXPECTED_FINDINGS
    assert result.findings[0].message == NOT_UPGRADED
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "intent"


def test_a_cited_file_is_judged_by_the_bytes_the_scope_read(lamp_arm: Path) -> None:
    """The scope reads the insert source, then an editor changes it before the comparison: the comparison takes the
    bytes `side_scope` kept, which v1 holds, not the file as it reads on disk now."""
    _at(lamp_arm, "intent")
    host_seal(lamp_arm, {})
    record = load_record(lamp_arm)
    sealed = read_sealed(lamp_arm, record, "v1")
    assert isinstance(sealed, Sealed)
    side = current_side(lamp_arm, record)
    (lamp_arm / INSERT).write_text(
        "The insert requirement, edited after the scope read it.\n", encoding="utf-8"
    )
    assert file_state(lamp_arm, INSERT).sha256 != sealed.files[INSERT]

    scope = side_scope(record, side)

    assert scope.files[INSERT].sha256 == sealed.files[INSERT]
    assert mismatched_paths(lamp_arm, sealed, record, scope) == ()
    assert [
        found.path for found in mismatched_paths(lamp_arm, sealed, record, item_scope(lamp_arm, record))
    ] == [INSERT]


def _write_coupon(root: Path, name: str = COUPON) -> Path:
    """The source file `name` a project guideline cites, with its first bytes."""
    source = root / name
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("coupon run 1\n", encoding="utf-8")
    return source


def _write_guideline(root: Path, ident: str, *, cites: Path, name: str | None = None) -> Path:
    """A valid project guideline file of id `ident`, in the guidelines folder as `name` (default `<ident>.yaml`),
    whose first limit cites the source `cites` by its bytes now; its path."""
    guideline = yaml.safe_load((SHIPPED / "fdm.nozzle.d0_4.yaml").read_text(encoding="utf-8"))
    guideline["id"] = ident
    guideline.pop("extends", None)
    citation = {
        "kind": "test",
        "reference": "coupon",
        "artifact": cites.relative_to(root / "design").as_posix(),
    }
    guideline["limits"][0]["citations"] = [
        {**citation, "sha256": hashlib.sha256(cites.read_bytes()).hexdigest()}
    ]
    path = root / GUIDELINE_DIR / (name or f"{ident}.yaml")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(guideline, sort_keys=False), encoding="utf-8")
    return path


def test_a_sealed_guideline_deleted_and_its_cited_source_edited_names_both_paths(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """v1 seals a project guideline whose limit cites a source file. The guideline is deleted and the source edited:
    the current record cites neither, so the refusal takes the source from the guideline v1's snapshot holds."""
    _at(lamp_arm, "intent")
    source = _write_coupon(lamp_arm)
    _write_guideline(lamp_arm, "fdm.project.coupon", cites=source)
    host_seal(lamp_arm, {})
    assert {
        f"record/{GUIDELINE.removeprefix('design/')}",
        f"record/{COUPON.removeprefix('design/')}",
    } <= _sealed_files(lamp_arm).keys()
    (lamp_arm / GUIDELINE).unlink()
    source.write_text("coupon run 2\n", encoding="utf-8")
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert _refusal(result) == [
        ("approval.scope_version_mismatch", DECISIONS),
        ("approval.scope_version_mismatch", GUIDELINE),
        ("approval.scope_version_mismatch", COUPON),
    ]
    assert _project(lamp_arm) == before


def _seal_colliding_pair(root: Path, kind: str, source: Path) -> Path:
    """Seal two valid guideline files that the catalog resolves to one set, the first citing another source and
    the second, returned, citing `source`: `kind` "key" gives ids sharing a packet key (fdm.project.cp.one and
    fdm.project.cp_one), "id" one id in two files of the folder."""
    other = _write_coupon(root, OTHER_COUPON)
    if kind == "key":
        _write_guideline(root, "fdm.project.cp.one", cites=other)
        return _write_guideline(root, "fdm.project.cp_one", cites=source)
    _write_guideline(root, "fdm.project.cp", cites=other, name="a.yaml")
    return _write_guideline(root, "fdm.project.cp", cites=source, name="b.yaml")


@pytest.mark.parametrize("kind", ["key", "id"])
def test_a_colliding_sealed_guideline_deleted_and_its_cited_source_edited_names_both_paths(
    lamp_arm: Path, intent_flow: LoadedFlow, kind: str
) -> None:
    """v1 seals two guideline files discovery resolves to one set (a shared packet key, or one id in two files).
    The first cites another source and the second a source no other file cites; it is deleted and the source
    edited: the refusal still names the source, as the citations of a set that lost its key or id are kept."""
    _at(lamp_arm, "intent")
    source = _write_coupon(lamp_arm)
    losing = _seal_colliding_pair(lamp_arm, kind, source)
    host_seal(lamp_arm, {})
    losing_path = losing.relative_to(lamp_arm).as_posix()
    assert {
        f"record/{losing_path.removeprefix('design/')}",
        f"record/{COUPON.removeprefix('design/')}",
    } <= _sealed_files(lamp_arm).keys()
    losing.unlink()
    source.write_text("coupon run 2\n", encoding="utf-8")
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert _refusal(result) == [
        ("approval.scope_version_mismatch", DECISIONS),
        ("approval.scope_version_mismatch", losing_path),
        ("approval.scope_version_mismatch", COUPON),
    ]
    assert _project(lamp_arm) == before
