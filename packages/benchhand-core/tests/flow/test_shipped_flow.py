# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shipped flow, flow/data/flow.toml (design-v8.7 section 5, Flow graph; M2.13): flow.yaml's 13 stages in its
order and one transition per edge of flow.yaml:261-288, loaded by the real loader on spec 002's typed CEL host."""

from __future__ import annotations

import shutil
import tomllib
from collections.abc import Mapping
from pathlib import Path

import pytest
from benchhand_core import flow as flow_package
from benchhand_core.flow.cel import HostFlowCel
from benchhand_core.flow.definition import FlowLoad, LoadedFlow
from benchhand_core.flow.loader import load_flow, shipped_folder, shipped_source
from benchhand_core.guide.fragments import FragmentInvalid, GuidePackage, GuideReader
from benchhand_core.record.formats import MAX_TEXT_BYTES

STAGES = [
    "ground",
    "intent",
    "specify",
    "concept",
    "layout",
    "parts",
    "detail",
    "bom",
    "analysis",
    "critique",
    "reconcile",
    "design_freeze",
    "release",
]
EDGES = [
    ("ground", "intent"),
    ("intent", "specify"),
    ("specify", "concept"),
    ("concept", "layout"),
    ("layout", "parts"),
    ("parts", "detail"),
    ("detail", "bom"),
    ("bom", "analysis"),
    ("analysis", "critique"),
    ("critique", "reconcile"),
    ("reconcile", "design_freeze"),
    ("design_freeze", "release"),
]
# The checks of design-v8.7 section 2: the lists a project's flow.toml may name.
CHECKS = frozenset({"schema", "references", "assembly_lint", "readback", "joint_sweep", "fea.strength"})


@pytest.fixture(scope="module")
def shipped() -> LoadedFlow:
    load: FlowLoad = load_flow(
        shipped_source(), cel=HostFlowCel(), checks=CHECKS, rule_exists=lambda path: False
    )
    assert load.issues == ()
    assert load.flow is not None
    return load.flow


def test_the_shipped_flow_loads_with_no_issue_and_its_13_stages_are_in_flow_yamls_order(
    shipped: LoadedFlow,
) -> None:
    assert [stage.id for stage in shipped.flow.stages or ()] == STAGES


def test_the_shipped_flow_has_one_transition_per_edge_of_flow_yaml(shipped: LoadedFlow) -> None:
    assert [(edge.from_, edge.to) for edge in shipped.flow.transitions or ()] == EDGES


def test_every_shipped_stage_has_a_title_a_lead_guide_and_the_outputs_v8_names(shipped: LoadedFlow) -> None:
    stages = {stage.id: stage for stage in shipped.flow.stages or ()}
    assert all(stage.title and "lead" in stage.guides for stage in stages.values())
    assert stages["design_freeze"].title == "Design freeze"
    assert stages["bom"].title == "BOM"
    assert {stage_id: stage.outputs for stage_id, stage in stages.items() if stage.outputs} == {
        "ground": ["benchhand.toml"],
        "specify": ["requirements.toml", "interfaces.toml"],
        "layout": ["assembly.toml", "parts/"],
    }


def test_each_shipped_condition_is_the_one_flow_toml_writes_with_its_message_and_next_action(
    shipped: LoadedFlow,
) -> None:
    """Enumerated from flow.toml itself, so a condition added or removed there is read, never a pinned count:
    each loads with its text, its message and its next action, and each has both. What each one decides is its
    own behavioural test (the critique's review conditions: ``test_review_verdicts``)."""
    written = [
        (edge["from"], edge["to"], each["cel"], each["message"], each["next"])
        for edge in tomllib.loads(shipped_source().decode())["transitions"]
        for each in edge.get("when", ())
    ]
    loaded = [
        (edge.from_, edge.to, condition.cel, condition.message, condition.next)
        for edge in shipped.flow.transitions or ()
        for condition in edge.when or ()
    ]
    assert written and loaded == written
    assert all(message and next_action for *_edge, message, next_action in loaded)


def test_a_flow_without_stages_takes_exactly_the_shipped_stages_and_transitions() -> None:
    cel = HostFlowCel()
    own = load_flow(b'[save]\nchecks = ["schema"]\n', cel=cel, checks=CHECKS, rule_exists=lambda path: False)
    shipped = load_flow(shipped_source(), cel=cel, checks=CHECKS, rule_exists=lambda path: False)
    assert own.flow is not None and shipped.flow is not None
    assert own.flow.shipped is True and shipped.flow.shipped is False
    assert own.flow.flow.stages == shipped.flow.flow.stages
    assert own.flow.flow.transitions == shipped.flow.flow.transitions


def test_the_shipped_flow_is_within_the_text_cap() -> None:
    assert len(shipped_source()) < MAX_TEXT_BYTES // 8


# --- the guide fragment names ------------------------------------------------------------------------------


def _missing_fragments(stages: Mapping[str, Mapping[str, str]], package: GuidePackage) -> list[str]:
    """Each guide fragment the flow names that the package's guide reader can't resolve to a file and a heading,
    as `stage.role: fragment`."""
    reader = GuideReader(package, lambda _read: None, ())
    missing: list[str] = []
    for stage, guides in stages.items():
        for role, fragment in guides.items():
            try:
                reader.fragment(fragment)
            except FragmentInvalid:
                missing.append(f"{stage}.{role}: {fragment}")
    return missing


def _guides(shipped: LoadedFlow) -> dict[str, dict[str, str]]:
    return {stage.id: dict(stage.guides) for stage in shipped.flow.stages or ()}


def test_guide_fragments_resolve(shipped: LoadedFlow) -> None:
    """Spec 008 FR-021: every fragment the shipped flow names is a file and heading of the packaged guides."""
    guides = _guides(shipped)
    assert sum(len(roles) for roles in guides.values()) == 23
    assert _missing_fragments(guides, GuidePackage.shipped()) == []


def test_a_guide_fragment_without_its_file_or_heading_is_named(shipped: LoadedFlow, tmp_path: Path) -> None:
    root = tmp_path / "package"
    shutil.copytree(Path(flow_package.__file__).parent, root / "flow")
    guides_folder = root / "flow" / "data" / "guides"
    (guides_folder / "parts.md").unlink()
    (guides_folder / "parts-units.md").unlink()
    (guides_folder / "concept.md").write_text("# Concept\n", encoding="utf-8")
    missing = _missing_fragments(_guides(shipped), GuidePackage(root=root))
    assert "parts.lead: guides/parts.md" in missing
    assert "parts.cad-part-designer: guides/parts-units.md#part-unit" in missing
    assert "concept.cad-concept-designer: guides/concept.md#variant-unit" in missing
    assert not any(line.startswith("ground.") for line in missing)


def test_the_shipped_folder_holds_the_flow_and_its_guides() -> None:
    assert (shipped_folder() / "flow.toml").read_bytes() == shipped_source()
    assert (shipped_folder() / "guides" / "ground.md").is_file()
