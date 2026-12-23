# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""`bom.reconciled` and each made part's `manufacturing_outputs.complete` come from `record.reconcile`: the BOM
against the assembly, and the made part's outputs in the sealed version as spec 003's sealed-version reader lists
them (spec 001, data-model.md RecordFacts; FR-072). Each case reads the reference lamp-arm record, or the empty
project template, and a version published under `.benchhand/sealed/versions/`, through the activation the transition
builds, and judges the shipped flow's `bom` edge guard and design-freeze requirement on it."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from benchhand_core.flow.activation import (
    GateInputs,
    bindings,
    edge_activation,
    frozen_sealed,
    gate_activation,
    gate_context,
    open_profile_findings,
    read_sealed_version,
)
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.sealed_basis import sealed_history
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.finding import pointer
from record.evidence.conftest import BUILD_DIGEST, seal, sha256, snapshot
from record_support import convert

from .conftest import REPOSITORY, SyntaxOnlyCel
from .transition_support import _policy, _record
from .transition_support import shipped_flow as shipped_flow  # noqa: F401 - the fixture

BOM = "design/bom.csv"
ASSEMBLY = "design/assembly.yaml"
TEMPLATE_HW = REPOSITORY / "reference" / "skills" / "cad-record" / "assets" / "project-template" / "hw"
VERSION = ".benchhand/sealed/versions/v1"
MADE = ["LMP-0001", "LMP-0002", "LMP-0003", "LMP-0004"]
OUTPUTS = ("step", "glb", "build.json")
FREEZE_OUTPUTS = "record.made_parts.all(p, p.manufacturing_outputs.complete)"


def publish(root: Path, omit: tuple[str, ...] = ()) -> None:
    """Seal v1 of the lamp-arm record at `root` under `.benchhand/sealed/versions/`, as the seal lays one down: the
    record snapshot, and each made part's staged files under `build/parts/`, which its `parts` entry lists with the
    part's revision. A path of `omit`, below `build/`, is left out of the folder and the part's outputs."""
    design, folder = root / "design", root / VERSION
    snapshot(design, root / ".benchhand/sealed", "v1")
    parts: dict[str, dict[str, Any]] = {}
    for model in sorted((design / "parts").glob("*/model.py")):
        pn = model.parent.name
        outputs = [f"parts/{pn}.{suffix}" for suffix in OUTPUTS] if pn in MADE else []
        kept = [output for output in outputs if output not in omit]
        for output in kept:
            (folder / "build" / output).parent.mkdir(parents=True, exist_ok=True)
            (folder / "build" / output).write_bytes(f"{output}\n".encode())
        parts[pn] = {"source_sha256": sha256(model), "rev": "X1", "outputs": kept}
    seal(
        folder,
        version="v1",
        kind="versions",
        path=VERSION,
        build_digest=BUILD_DIGEST,
        carried=[],
        parts=parts,
    )


def _freeze(root: Path, flow: LoadedFlow, version: str | None = "v1") -> dict[str, Any]:
    """What the design freeze's human step sees, on sealed `version` as the transition reads it."""
    record = _record(root)
    sealed = read_sealed_version(root, record, version) if version is not None else None
    inputs = GateInputs(
        flow,
        record,
        _policy(root, flow),
        NoLateFacts(),
        history=sealed_history(root, record),
        frozen=frozen_sealed(root, record),
        profile=open_profile_findings(root),
    )
    context = gate_context(inputs, SyntaxOnlyCel(), {} if sealed is None else {"v1": sealed})
    return bindings(gate_activation(context, "design_freeze", sealed))


def _requirement_holds(flow: LoadedFlow, data: dict[str, Any]) -> bool:
    (requirement,) = [
        r for r in flow.requirements("design_freeze", "human") if r.expression == FREEZE_OUTPUTS
    ]
    return SyntaxOnlyCel().eval(requirement.program, data) is True


def _bom_edge(root: Path, flow: LoadedFlow) -> tuple[bool, bool]:
    """`record.bom.reconciled` of the edge activation, and whether the shipped `bom` edge guard holds on it."""
    record = _record(root)
    data: dict[str, Any] = bindings(
        edge_activation(
            record, NoLateFacts(), open_profile_findings(root), frozen=frozen_sealed(root, record)
        )
    )
    (index,) = [i for i, edge in enumerate(flow.flow.edges) if edge.from_.value == "bom"]
    program = flow.program(pointer("edges", index, "guard"))
    return data["record"]["bom"]["reconciled"], SyntaxOnlyCel().eval(program, data) is True


def _edit_bom(root: Path, pn: str, replace: str | None) -> None:
    """Drop the BOM row of `pn`, or with `replace` swap its line for that one."""
    path = root / BOM
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [
        (replace if replace is not None else "") if line.startswith(f"1,{pn},") else line for line in lines
    ]
    path.write_text("".join(kept), encoding="utf-8")


def test_the_lamp_arm_bom_reconciles_with_its_assembly_and_the_bom_edge_opens(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    assert _bom_edge(lamp_arm, shipped_flow) == (True, True)


@pytest.mark.parametrize(
    "replace",
    [
        pytest.param(None, id="a-missing-bom-line"),
        pytest.param(
            "1,LMP-0011,X1,2,Retaining ring DIN 471 - 5x0.6,Spring steel C60S,purchased,buy,,0.081,pcs,"
            '"Retaining ring DIN 471 - 5x0.6, spring steel C60S, phosphated and oiled",Beneri,,,'
            'Beneri DIN 471 datasheet,"undated, retrieved 2026-10-27"\n',
            id="a-quantity-the-assembly-does-not-place",
        ),
    ],
)
def test_a_bom_that_disagrees_with_the_assembly_is_not_reconciled_and_the_bom_edge_stays_shut(
    lamp_arm: Path, shipped_flow: LoadedFlow, replace: str | None
) -> None:
    _edit_bom(lamp_arm, "LMP-0011", replace)

    assert _bom_edge(lamp_arm, shipped_flow) == (False, False)


def test_a_level_zero_row_with_a_mistyped_pn_is_not_reconciled_and_the_bom_edge_stays_shut(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    """A row's level alone proves no assembly. The lamp-arm BOM with one level-0 row appended whose PN, LMP-0012, is
    a typo with no part record: no record field gives an assembly a PN (the root and each subassembly have none, a
    subassembly's id is no PN), so the row resolves to nothing and the BOM doesn't reconcile. Every other row still
    counts what the assembly places."""
    path = lamp_arm / BOM
    path.write_text(
        path.read_text(encoding="utf-8") + "0,LMP-0012,X1,1,Lamp arm assembly,,,,,,pcs,,,,,,\n",
        encoding="utf-8",
    )

    assert "LMP-0012" not in _record(lamp_arm).parts
    assert _bom_edge(lamp_arm, shipped_flow) == (False, False)


@pytest.fixture
def template(tmp_path: Path) -> Path:
    """A project root whose design/ is the empty project template, converted: a header-only BOM and one
    subassembly whose parts list names the placeholder PRT-0001, which has no part record yet."""
    root = tmp_path / "template"
    convert(TEMPLATE_HW, root)
    return root


def test_a_header_only_bom_on_the_template_is_not_reconciled(
    template: Path, shipped_flow: LoadedFlow
) -> None:
    """Validate leaves the placeholder to `record.no_parts`, so no completeness finding names it; the BOM still
    has no part row while the assembly places a part, so it doesn't reconcile."""
    assert _bom_edge(template, shipped_flow) == (False, False)


def test_an_assembly_part_with_no_part_record_is_not_reconciled(
    template: Path, shipped_flow: LoadedFlow
) -> None:
    """The template's BOM lists PRT-0001 as its level-0 row, which `bom.check` reads as an assembly; the
    placeholder PRT-0001 the assembly places still resolves to no part record, so the BOM doesn't reconcile."""
    path = template / BOM
    path.write_text(
        path.read_text(encoding="utf-8") + "0,PRT-0001,X1,1,Main assembly,,,,,\n", encoding="utf-8"
    )

    assert _bom_edge(template, shipped_flow) == (False, False)


def test_a_subassembly_whose_parent_is_missing_is_not_reconciled(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    """The inventory keeps the arm's occurrences, each with a partial placement, and the unknown parent is the
    nesting check's finding: the nesting is incomplete, so the BOM doesn't reconcile."""
    path = lamp_arm / ASSEMBLY
    text = path.read_text(encoding="utf-8")
    assert "  - id: arm_sub\n" in text
    path.write_text(
        text.replace("  - id: arm_sub\n", "  - id: arm_sub\n    parent: ghost_sub\n", 1), encoding="utf-8"
    )

    assert _bom_edge(lamp_arm, shipped_flow) == (False, False)


def test_every_made_part_with_its_sealed_outputs_is_complete_and_the_freeze_requirement_holds(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    publish(lamp_arm)

    data = _freeze(lamp_arm, shipped_flow)

    assert data["record"]["made_parts"] == [
        {"pn": pn, "manufacturing_outputs": {"complete": True}} for pn in MADE
    ]
    assert _requirement_holds(shipped_flow, data)


def test_a_made_part_missing_an_output_is_incomplete_and_the_freeze_requirement_fails(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    publish(lamp_arm, omit=("parts/LMP-0002.glb",))

    data = _freeze(lamp_arm, shipped_flow)

    assert data["record"]["made_parts"] == [
        {"pn": pn, "manufacturing_outputs": {"complete": pn != "LMP-0002"}} for pn in MADE
    ]
    assert not _requirement_holds(shipped_flow, data)


def test_a_model_edited_at_the_same_revision_leaves_its_part_incomplete(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    """LMP-0003's model.py changes after the seal and its revision stays X1: the sealed outputs are of the old
    geometry, so its outputs are no longer complete and the freeze requirement fails (design-freeze guide: stale
    output blocks)."""
    publish(lamp_arm)
    model = lamp_arm / "design/parts/LMP-0003/model.py"
    model.write_text(model.read_text(encoding="utf-8") + "\n# moved the bore\n", encoding="utf-8")

    data = _freeze(lamp_arm, shipped_flow)

    assert data["record"]["made_parts"] == [
        {"pn": pn, "manufacturing_outputs": {"complete": pn != "LMP-0003"}} for pn in MADE
    ]
    assert not _requirement_holds(shipped_flow, data)


def test_a_made_part_whose_sealed_output_changed_leaves_every_made_part_incomplete(
    lamp_arm: Path, shipped_flow: LoadedFlow
) -> None:
    """The reader refuses a version whose listed output no longer hashes to its manifest, so no part is judged."""
    publish(lamp_arm)
    (lamp_arm / VERSION / "build/parts/LMP-0001.step").write_bytes(b"changed\n")

    data = _freeze(lamp_arm, shipped_flow)

    assert data["record"]["made_parts"] == [
        {"pn": pn, "manufacturing_outputs": {"complete": False}} for pn in MADE
    ]
    assert not _requirement_holds(shipped_flow, data)


def test_with_no_sealed_version_no_made_part_is_complete(lamp_arm: Path, shipped_flow: LoadedFlow) -> None:
    data = _freeze(lamp_arm, shipped_flow, version=None)

    assert data["record"]["made_parts"] == [
        {"pn": pn, "manufacturing_outputs": {"complete": False}} for pn in MADE
    ]
    assert not _requirement_holds(shipped_flow, data)
