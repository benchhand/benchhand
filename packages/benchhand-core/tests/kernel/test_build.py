# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The checks of ``model.build`` before dispatch (spec 016, FR-015, FR-017, FR-020, FR-072; bead bhn-diqnh).

Each case builds on a converted copy of the lamp-arm record, whose four made parts get an inline header, and counts
what reaches ``dispatch``: a refused record never reaches it, so no job is journaled and no provider request is sent.
No kernel is installed here, so the lock's environment comes from the real ``kernel-cadquery`` lock beside the
manifest."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.provider.protocol_schema import KernelName
from benchhand_core.kernel import build
from benchhand_core.kernel.build import ChosenEnvironment, Plan, Refused
from benchhand_core.kernel.header import TargetEnvironment
from benchhand_core.providers.environments.lock import parse_resolved_set
from benchhand_core.record import store
from benchhand_core.storage.hashing import snapshot
from record_support import convert

REPOSITORY = Path(__file__).resolve().parents[4]
LAMP_ARM_HW = REPOSITORY / "reference" / "examples" / "lamp-arm" / "hw"
HYBRID_FLOW = REPOSITORY / "tests" / "fixtures" / "flow" / "hybrid" / "flow.yaml"
CADQUERY_LOCK = REPOSITORY / "providers" / "kernel" / "manifests" / "locks" / "kernel-cadquery.txt"
MADE = ["LMP-0001", "LMP-0002", "LMP-0003", "LMP-0004"]
HEADER = """# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["cadquery==2.8.0", "cadquery-ocp==7.9.3.1.1"]
# ///
"""
STAGES = list(yaml.safe_load(HYBRID_FLOW.read_text(encoding="utf-8"))["stages"])


class LockEnvironments:
    """The environments of the real kernel-cadquery lock on Linux, which counts each time the host is asked."""

    def __init__(self, *, cadquery: bool = True) -> None:
        self.cadquery = cadquery
        self.asked: list[KernelName] = []

    def chosen(self, kernel: KernelName) -> ChosenEnvironment | None:
        self.asked.append(kernel)
        if kernel is not KernelName.cadquery or not self.cadquery:
            return None
        locked = parse_resolved_set(
            CADQUERY_LOCK.read_text(encoding="utf-8"), default_index="https://pypi.org/simple"
        )
        return ChosenEnvironment(TargetEnvironment("3.12.7", "linux-x86_64"), locked)


class Dispatch:
    """A provider seam that records each plan it is handed."""

    def __init__(self) -> None:
        self.plans: list[Plan] = []

    def __call__(self, plan: Plan) -> str:
        self.plans.append(plan)
        return "dispatched"


@pytest.fixture(autouse=True)
def snapshots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The folder each plan's private snapshot is taken in: the test's own, so a plan no build released goes with
    it."""
    folder = tmp_path / "snapshots"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def project(tmp_path: Path) -> Path:
    convert(LAMP_ARM_HW, tmp_path)
    for pn in MADE:
        model = tmp_path / "design" / "parts" / pn / "model.py"
        model.write_text(HEADER + model.read_text(encoding="utf-8"), encoding="utf-8")
    return tmp_path


def _codes(refused: Plan | Refused | str) -> list[str]:
    assert isinstance(refused, Refused)
    return [each.code for each in refused.findings]


@pytest.mark.parametrize("stage", STAGES)
def test_a_complete_record_reaches_dispatch_at_every_flow_stage(project: Path, stage: str) -> None:
    product = project / "design" / "product.yaml"
    text = product.read_text(encoding="utf-8")
    assert "  stage: layout\n" in text
    product.write_text(text.replace("  stage: layout\n", f"  stage: {stage}\n"), encoding="utf-8")
    dispatch = Dispatch()

    result = build.build(project, LockEnvironments(), dispatch)

    assert result == "dispatched"
    [plan] = dispatch.plans
    assert [each.pn for each in plan.parts] == MADE
    assert {kernel: [each.pn for each in found] for kernel, found in plan.by_kernel.items()} == {
        KernelName.cadquery: MADE
    }
    assert plan.findings == ()


def test_a_record_over_the_budget_returns_assembly_too_large_and_sends_no_provider_request(
    project: Path,
) -> None:
    path = project / "design" / "assembly.yaml"
    assembly = yaml.safe_load(path.read_text(encoding="utf-8"))
    assembly["occurrences"] += [{"id": f"extra-{n}", "PN": "LMP-0011"} for n in range(5000)]
    path.write_text(yaml.safe_dump(assembly), encoding="utf-8")
    dispatch, environments = Dispatch(), LockEnvironments()

    result = build.build(project, environments, dispatch)

    assert isinstance(result, Refused)
    assert [(each.code, each.severity.value, each.path) for each in result.findings] == [
        ("assembly.too_large", "error", "design/assembly.yaml")
    ]
    assert dispatch.plans == []
    assert environments.asked == []
    assert not (project / ".benchhand").exists()


def test_an_incomplete_record_returns_the_completeness_finding_and_journals_no_job(project: Path) -> None:
    shutil.copytree(project / "design" / "parts" / "LMP-0002", project / "design" / "parts" / "LMP-0012")
    part = project / "design" / "parts" / "LMP-0012" / "part.yaml"
    part.write_text(part.read_text(encoding="utf-8").replace("LMP-0002", "LMP-0012"), encoding="utf-8")
    dispatch = Dispatch()

    result = build.build(project, LockEnvironments(), dispatch)

    assert isinstance(result, Refused)
    assert [(each.code, each.severity.value, each.path, each.subject) for each in result.findings] == [
        ("record.unused_part", "error", "design/parts/LMP-0012", "LMP-0012")
    ]
    assert dispatch.plans == []
    assert not (project / ".benchhand").exists()


def test_a_placed_part_with_no_bom_row_is_refused_with_the_bom_finding(project: Path) -> None:
    bom = project / "design" / "bom.csv"
    lines = bom.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [line for line in lines if ",LMP-0001," not in line]
    assert len(kept) == len(lines) - 1
    bom.write_text("".join(kept), encoding="utf-8")
    dispatch = Dispatch()

    result = build.build(project, LockEnvironments(), dispatch)

    assert isinstance(result, Refused)
    assert [(each.code, each.subject) for each in result.findings] == [("bom.missing_part", "LMP-0001")]
    assert dispatch.plans == []


def test_a_header_the_chosen_lock_does_not_satisfy_returns_header_incompatible_and_no_provider_starts(
    project: Path,
) -> None:
    model = project / "design" / "parts" / "LMP-0003" / "model.py"
    model.write_text(
        model.read_text(encoding="utf-8").replace("cadquery==2.8.0", "cadquery==2.7.0"), encoding="utf-8"
    )
    dispatch = Dispatch()

    result = build.build(project, LockEnvironments(), dispatch)

    assert isinstance(result, Refused)
    assert [(each.code, each.severity.value, each.subject, each.message) for each in result.findings] == [
        (
            "kernel.header_incompatible",
            "error",
            "LMP-0003",
            "design/parts/LMP-0003/model.py: the header pins cadquery==2.7.0 and the lock holds 2.8.0",
        )
    ]
    assert dispatch.plans == []


def _edit_assembly(project: Path, edit: Callable[[dict[str, Any]], None]) -> None:
    path = project / "design" / "assembly.yaml"
    assembly = yaml.safe_load(path.read_text(encoding="utf-8"))
    edit(assembly)
    path.write_text(yaml.safe_dump(assembly, sort_keys=False), encoding="utf-8")


def test_an_occupied_subassembly_on_a_cycle_of_parent_links_is_refused_and_nothing_is_written(
    project: Path,
) -> None:
    def cycle(assembly: dict[str, Any]) -> None:
        assembly["occurrences"] += [
            {"id": "ring-spare-a", "PN": "LMP-0011"},
            {"id": "ring-spare-b", "PN": "LMP-0011"},
        ]
        assembly["subassemblies"] += [
            {"id": "loop_a", "title": "Loop A", "parent": "loop_b", "occurrences": ["@ring-spare-a"]},
            {"id": "loop_b", "title": "Loop B", "parent": "loop_a", "occurrences": ["@ring-spare-b"]},
        ]

    _edit_assembly(project, cycle)
    dispatch = Dispatch()

    result = build.build(project, LockEnvironments(), dispatch)

    assert isinstance(result, Refused)
    assert [(each.code, each.severity.value, each.path) for each in result.findings] == [
        ("assembly.subassembly_cycle", "error", "design/assembly.yaml")
    ]
    assert dispatch.plans == []
    assert not (project / ".benchhand").exists()


def test_an_explicit_occurrence_with_no_part_record_and_no_bom_row_is_refused_with_unknown_part(
    project: Path,
) -> None:
    def ghost(assembly: dict[str, Any]) -> None:
        assembly["occurrences"].append({"id": "ghost", "PN": "LMP-0099"})
        [arm] = [each for each in assembly["subassemblies"] if each["id"] == "arm_sub"]
        arm["occurrences"].append("@ghost")

    _edit_assembly(project, ghost)
    dispatch = Dispatch()

    result = build.build(project, LockEnvironments(), dispatch)

    assert isinstance(result, Refused)
    assert [(each.code, each.severity.value, each.subject) for each in result.findings] == [
        ("assembly.unknown_part", "error", "LMP-0099")
    ]
    assert dispatch.plans == []
    assert not (project / ".benchhand").exists()


def test_a_kernel_whose_environment_the_host_cannot_give_refuses_its_parts(project: Path) -> None:
    dispatch = Dispatch()

    result = build.build(project, LockEnvironments(cadquery=False), dispatch)

    assert isinstance(result, Refused)
    assert [(each.code, each.subject) for each in result.findings] == [
        ("kernel.header_incompatible", pn) for pn in MADE
    ]
    assert dispatch.plans == []


def test_a_made_part_with_no_header_is_refused_and_a_bought_part_with_a_model_is_not_read(
    project: Path,
) -> None:
    model = project / "design" / "parts" / "LMP-0002" / "model.py"
    model.write_text(model.read_text(encoding="utf-8").replace(HEADER, ""), encoding="utf-8")
    dispatch = Dispatch()

    result = build.build(project, LockEnvironments(), dispatch)

    assert isinstance(result, Refused)
    assert [(each.code, each.subject, each.path) for each in result.findings] == [
        ("kernel.header_invalid", "LMP-0002", "design/parts/LMP-0002/model.py")
    ]
    assert dispatch.plans == []


def test_an_explicit_kernel_that_does_not_match_every_part_is_refused_before_the_lock_is_read(
    project: Path,
) -> None:
    dispatch, environments = Dispatch(), LockEnvironments()

    result = build.build(project, environments, dispatch, kernel=KernelName.build123d)

    assert isinstance(result, Refused)
    assert [(each.code, each.subject) for each in result.findings] == [
        ("kernel.kernel_mismatch", pn) for pn in MADE
    ]
    assert dispatch.plans == []
    assert environments.asked == []


def test_the_checks_run_on_every_build_of_an_unchanged_record_so_a_key_hit_never_skips_them(
    project: Path,
) -> None:
    dispatch = Dispatch()
    assert build.build(project, LockEnvironments(), dispatch) == "dispatched"
    model = project / "design" / "parts" / "LMP-0001" / "model.py"
    model.write_text(
        model.read_text(encoding="utf-8").replace("cadquery==2.8.0", "cadquery==2.7.0"), encoding="utf-8"
    )

    result = build.build(project, LockEnvironments(), dispatch)

    assert _codes(result) == ["kernel.header_incompatible"]
    assert len(dispatch.plans) == 1


def test_a_part_saved_as_bought_and_restored_during_the_preflight_is_planned_from_the_bytes_hashed(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review P0, ADR-0026: an editor saves ``LMP-0003`` as bought while the preflight reads the record, and undoes
    the save before the read ends. The plan is made of the bytes its inputs name: every made part of the record
    those hashes describe is planned, so a build-all order can't publish fewer parts than the record it seals."""
    part = project / "design" / "parts" / "LMP-0003" / "part.yaml"
    saved = part.read_bytes()
    assert b"make_buy: make" in saved
    read_parts = store._Reader.parts

    def edited_while_read(reader: Any) -> None:
        part.write_bytes(saved.replace(b"make_buy: make", b"make_buy: buy"))
        try:
            read_parts(reader)
        finally:
            part.write_bytes(saved)

    monkeypatch.setattr(store._Reader, "parts", edited_while_read)

    plan = build.prepare(project, LockEnvironments())

    assert isinstance(plan, Plan)
    assert dict(plan.inputs) == snapshot(project)
    assert [each.pn for each in plan.parts] == MADE


def test_a_plans_snapshot_holds_every_file_of_a_part_folder_and_a_refusal_keeps_none(
    project: Path, snapshots: Path
) -> None:
    """Review P0, FR-020: the plan keeps the private copy its checks read, which a build runs from: a helper beside
    a part's ``model.py`` is in it with the bytes its input hash names, and it is gone once released. A refused
    record keeps no copy."""
    helper = project / "design" / "parts" / "LMP-0001" / "helper.py"
    helper.write_bytes(b"WIDTH = 20.0\n")

    plan = build.prepare(project, LockEnvironments())

    assert isinstance(plan, Plan)
    assert plan.snapshot is not None
    copied = plan.snapshot.root / "design" / "parts" / "LMP-0001" / "helper.py"
    assert copied.read_bytes() == b"WIDTH = 20.0\n"
    assert dict(plan.snapshot.inputs) == dict(plan.inputs) == snapshot(project)
    assert [each.name for each in snapshots.iterdir()] == [plan.snapshot.root.parent.name]
    plan.release()
    assert list(snapshots.iterdir()) == []
    (project / "design" / "parts" / "LMP-0001" / "model.py").write_text("no header", encoding="utf-8")
    assert isinstance(build.prepare(project, LockEnvironments()), Refused)
    assert list(snapshots.iterdir()) == []


def test_a_plans_snapshot_holds_only_the_folders_its_files_imply(project: Path, snapshots: Path) -> None:
    """Review P1 on PR #797, FR-020 (owner's decision, 2026-12-21): a model's inputs are the snapshot's files, and
    the input map can't name a folder, so the copy holds no folder its files don't imply. An empty folder, or one
    that holds only junk, in the live tree isn't in the snapshot, and making one changes no input; a folder that
    holds a file is copied with it."""
    before = build.prepare(project, LockEnvironments())
    assert isinstance(before, Plan)
    before.release()
    (project / "design" / "tables" / "alternate").mkdir(parents=True)
    (project / "design" / "parts" / "LMP-0001" / "empty" / "deeper").mkdir(parents=True)
    (project / "design" / "parts" / "LMP-0001" / "cached" / "__pycache__").mkdir(parents=True)
    (project / "design" / "parts" / "LMP-0001" / "cached" / "__pycache__" / "m.pyc").write_bytes(b"junk")
    (project / "design" / "parts" / "LMP-0001" / "sources" / "deep").mkdir(parents=True)
    (project / "design" / "parts" / "LMP-0001" / "sources" / "deep" / "vendor.step").write_bytes(b"STEP")

    plan = build.prepare(project, LockEnvironments())

    assert isinstance(plan, Plan)
    assert plan.snapshot is not None
    copied = plan.snapshot.root / "design"
    assert dict(plan.inputs) == {
        **before.inputs,
        "parts/LMP-0001/sources/deep/vendor.step": hashlib.sha256(b"STEP").hexdigest(),
    }
    folders = {each.relative_to(copied).as_posix() for each in copied.rglob("*") if each.is_dir()}
    implied = {str(folder) for path in plan.inputs for folder in PurePosixPath(path).parents if folder.parts}
    assert folders == implied
    assert not (copied / "tables").exists()
    assert not (copied / "parts" / "LMP-0001" / "empty").exists()
    assert not (copied / "parts" / "LMP-0001" / "cached").exists()
    assert (copied / "parts" / "LMP-0001" / "sources" / "deep" / "vendor.step").read_bytes() == b"STEP"
    plan.release()
