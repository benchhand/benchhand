# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The annotation rules in validate() (spec 005, B10; FR-035 to FR-037, FR-039, FR-040, FR-084; SC-008; critique
C7; task review T11): every reference an edit names resolves in the record, materials and torques are the record's,
groups and callouts match what the record states, and check_set reports an orphan edit. The fixture is the
lamp-arm record's edits, SC-008's fixture assembly."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.finding import Finding
from benchhand_core.record.model import AnnotationEdits, AnnotationSet
from benchhand_core.record.rules.annotations import Reference, check_set, identities
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.rules.roles import resolve_occurrences
from benchhand_core.record.rules.stage_documents import shipped_stage_outputs
from benchhand_core.record.store import read_record
from benchhand_core.record.validate import validate

from record.annotation_support import MOUNT, sourced

FIXTURE = Path(__file__).parent / "annotation_fixtures" / "annotations.yaml"
ANNOTATIONS = "design/annotations.yaml"
DANGLING = "annotations.dangling_reference"

Document = dict[str, Any]


@pytest.fixture
def lamp_arm(lamp_arm: Path) -> Path:
    """The lamp arm with spec 006's sourcing the fixture names: purchased-part classes and existing equipment."""
    return sourced(lamp_arm)


def _fixture() -> Document:
    return yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))


def _write(root: Path, document: Document) -> None:
    (root / ANNOTATIONS).write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _at_annotations(findings: list[Finding]) -> list[tuple[str, str, str | None, str | None]]:
    return [(f.code, f.severity.value, f.subject, f.pointer) for f in findings if f.path == ANNOTATIONS]


def _messages(findings: list[Finding]) -> list[str]:
    return [f.message for f in findings if f.path == ANNOTATIONS]


def _edit_yaml(path: Path, change: Callable[[Document], None]) -> None:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(document)
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def test_the_fixture_assembly_validates_with_no_annotation_finding(lamp_arm: Path) -> None:
    without = validate(lamp_arm)
    shutil.copyfile(FIXTURE, lamp_arm / ANNOTATIONS)
    findings = validate(lamp_arm)
    assert _at_annotations(findings) == []
    assert findings == without


def test_a_record_without_annotations_yaml_gives_no_annotation_finding(lamp_arm: Path) -> None:
    assert not (lamp_arm / ANNOTATIONS).exists()
    assert _at_annotations(validate(lamp_arm)) == []


def test_removing_one_part_gives_one_dangling_reference_per_entry_that_named_it(lamp_arm: Path) -> None:
    # LMP-0005 is named by the buy group, a callout (target and label) and the press_base_pin step's adds.
    shutil.copyfile(FIXTURE, lamp_arm / ANNOTATIONS)
    shutil.rmtree(lamp_arm / "design" / "parts" / "LMP-0005")
    assert _at_annotations(validate(lamp_arm)) == [
        (DANGLING, "error", "LMP-0005", "/sets/arm_sub/groups/0/entry/members/0"),
        (DANGLING, "error", "LMP-0005", "/sets/arm_sub/callouts/2/entry/target/PN"),
        (DANGLING, "error", "LMP-0005", "/sets/arm_sub/assembly_steps/0/entry/adds/0"),
    ]


def _member(document: Document) -> None:
    document["sets"]["arm_sub"]["groups"][0]["entry"]["members"][1] = "LMP-0999"


def _occurrence(document: Document) -> None:
    document["sets"]["arm_sub"]["assembly_steps"][1]["entry"]["fasteners"][0]["occurrence"] = "@ring-gone"


def _feature(document: Document) -> None:
    document["sets"]["LMP-0001"]["finishes"][0]["entry"]["target"]["feature"]["feature"] = "no_such_face"


def _interface(document: Document) -> None:
    document["sets"]["LMP-0001"]["welds"][1]["key"] = "IF-099"


def _joint(document: Document) -> None:
    document["sets"]["LMP-0001"]["welds"][0]["entry"]["joint"] = "J-099"


def _step(document: Document) -> None:
    document["sets"]["arm_sub"]["assembly_steps"][1]["entry"]["step"] = "no_such_step"


@pytest.mark.parametrize(
    ("change", "subject", "location", "entry"),
    [
        pytest.param(
            _member, "LMP-0999", "/sets/arm_sub/groups/0/entry/members/1", "group edit buy_pins", id="pn"
        ),
        pytest.param(
            _occurrence,
            "@ring-gone",
            "/sets/arm_sub/assembly_steps/1/entry/fasteners/0/occurrence",
            "assembly step edit ring_base_step",
            id="occurrence_ref",
        ),
        pytest.param(
            _feature,
            "LMP-0001 feature no_such_face",
            "/sets/LMP-0001/finishes/0/entry/target/feature/feature",
            "finish edit bed_face_finish",
            id="target",
        ),
        pytest.param(
            _interface,
            "IF-099",
            "/sets/LMP-0001/welds/1/key",
            "weld edit no_interface_weld",
            id="interface_id",
        ),
        pytest.param(
            _joint, "J-099", "/sets/LMP-0001/welds/0/entry/joint", "weld edit base_weld", id="joint"
        ),
        pytest.param(
            _step,
            "no_such_step",
            "/sets/arm_sub/assembly_steps/1/entry/step",
            "assembly step edit ring_base_step",
            id="step",
        ),
    ],
)
def test_each_kind_of_dangling_reference_gives_one_finding_naming_the_entry_and_the_id(
    lamp_arm: Path, change: Callable[[Document], None], subject: str, location: str, entry: str
) -> None:
    document = _fixture()
    change(document)
    _write(lamp_arm, document)
    findings = validate(lamp_arm)
    assert _at_annotations(findings) == [(DANGLING, "error", subject, location)]
    [message] = _messages(findings)
    assert entry in message
    assert subject in message


def test_a_fastener_in_the_make_group_gives_one_located_finding(lamp_arm: Path) -> None:
    document = _fixture()
    make = {
        "id": "make",
        "kind": "sourcing",
        "sourcing": {"make_buy": "make"},
        "members": ["LMP-0002", "LMP-0005", "LMP-0003"],
    }
    document["sets"]["arm_sub"]["groups"].append({"id": "made_parts", "op": "add", "entry": make})
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == [
        ("annotations.group_member", "error", "LMP-0005", "/sets/arm_sub/groups/3/entry/members/1")
    ]


def test_a_made_part_in_the_buy_group_gives_one_located_finding(lamp_arm: Path) -> None:
    document = _fixture()
    document["sets"]["arm_sub"]["groups"][0]["entry"]["members"].append("LMP-0002")
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == [
        ("annotations.group_member", "error", "LMP-0002", "/sets/arm_sub/groups/0/entry/members/3")
    ]


def test_a_product_part_in_a_reference_group_gives_one_located_finding(lamp_arm: Path) -> None:
    document = _fixture()
    reference = {"id": "reference", "kind": "reference", "members": ["LMP-0002"]}
    document["sets"]["arm_sub"]["groups"].append({"id": "reference_parts", "op": "add", "entry": reference})
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == [
        ("annotations.group_member", "error", "LMP-0002", "/sets/arm_sub/groups/3/entry/members/0")
    ]


def test_reference_geometry_in_a_sourcing_group_gives_one_located_finding(lamp_arm: Path) -> None:
    def to_reference(document: Document) -> None:
        ring = next(item for item in document["occurrences"] if item["id"] == "ring-head")
        ring.update(role="context", context_group="reference")

    _edit_yaml(lamp_arm / "design" / "assembly.yaml", to_reference)
    shutil.copyfile(FIXTURE, lamp_arm / ANNOTATIONS)
    assert _at_annotations(validate(lamp_arm)) == [
        ("annotations.group_member", "error", "@ring-head", "/sets/arm_sub/groups/1/entry/members/1")
    ]


def _member_of(subject: str, group: int, member: str) -> Callable[[Document], None]:
    def change(document: Document) -> None:
        document["sets"][subject]["groups"][group]["entry"]["members"].append(member)

    return change


@pytest.mark.parametrize(
    ("change", "member", "location", "reason"),
    [
        pytest.param(
            _member_of("arm_sub", 0, MOUNT),
            MOUNT,
            "/sets/arm_sub/groups/0/entry/members/3",
            "its part is existing, so it belongs in the existing group, not the buy group",
            id="existing-part-in-buy",
        ),
        pytest.param(
            _member_of("base_sub", 0, "LMP-0005"),
            "LMP-0005",
            "/sets/base_sub/groups/0/entry/members/1",
            "its part is buy, so it belongs in the buy group, not the existing group",
            id="bought-part-in-existing",
        ),
        pytest.param(
            _member_of("arm_sub", 0, "@ring-base"),
            "@ring-base",
            "/sets/arm_sub/groups/0/entry/members/3",
            "its part is a bought part of class retaining, so it belongs in a group of that class, "
            "not in one of class bearings_and_shafts",
            id="occurrence-of-another-class",
        ),
        pytest.param(
            _member_of("arm_sub", 1, "LMP-0008"),
            "LMP-0008",
            "/sets/arm_sub/groups/1/entry/members/2",
            "its part is a bought part of class other, so it belongs in a group of that class, "
            "not in one of class retaining",
            id="no-class-reads-as-other",
        ),
    ],
)
def test_a_sourcing_group_holds_parts_of_its_make_buy_and_purchased_class_as_spec_006_resolves_them(
    lamp_arm: Path, change: Callable[[Document], None], member: str, location: str, reason: str
) -> None:
    document = _fixture()
    change(document)
    _write(lamp_arm, document)
    findings = validate(lamp_arm)
    assert _at_annotations(findings) == [("annotations.group_member", "error", member, location)]
    [message] = _messages(findings)
    assert message.endswith(reason)


def test_a_buy_group_without_a_class_holds_bought_parts_of_every_class(lamp_arm: Path) -> None:
    document = _fixture()
    bought = {
        "id": "bought",
        "kind": "sourcing",
        "sourcing": {"make_buy": "buy"},
        "members": ["LMP-0005", "@ring-base", "LMP-0008"],
    }
    document["sets"]["arm_sub"]["groups"].append({"id": "all_bought", "op": "add", "entry": bought})
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == []


def test_a_callout_on_a_feature_of_another_kind_gives_one_located_finding(lamp_arm: Path) -> None:
    # elbow_bore is the hole of IF-002's fits, not a thread
    document = _fixture()
    document["sets"]["arm_sub"]["callouts"][0]["entry"]["target"]["feature_kind"] = "thread"
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == [
        (
            "annotations.callout_kind",
            "error",
            "elbow_bore",
            "/sets/arm_sub/callouts/0/entry/target/feature_kind",
        )
    ]


def test_a_callout_on_a_thread_the_record_states_gives_no_finding(lamp_arm: Path) -> None:
    document = _fixture()
    thread = {"PN": "LMP-0010", "feature": {"feature": "thread_bore"}, "feature_kind": "thread"}
    label = {"PN": "LMP-0010", "name": "Heat-set insert", "material": "Brass", "finish": "Cleaned"}
    callout = {"id": "insert_thread", "op": "add", "entry": {"target": thread, "label": label}}
    document["sets"]["arm_sub"]["callouts"].append(callout)
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == []


def test_a_differing_material_gives_a_material_mismatch(lamp_arm: Path) -> None:
    document = _fixture()
    document["sets"]["LMP-0001"]["materials"][0]["entry"]["material"] = "ABS"
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == [
        ("annotations.material_mismatch", "error", "LMP-0001", "/sets/LMP-0001/materials/0/entry/material")
    ]


def test_a_callout_label_with_a_differing_material_gives_a_material_mismatch(lamp_arm: Path) -> None:
    document = _fixture()
    document["sets"]["arm_sub"]["callouts"][0]["entry"]["label"]["material"] = "Steel"
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == [
        (
            "annotations.material_mismatch",
            "error",
            "LMP-0002",
            "/sets/arm_sub/callouts/0/entry/label/material",
        )
    ]


def _ring_base_torque(root: Path) -> None:
    """The ring_base step of assembly.yaml states a known torque of 0.5 N_m."""

    def change(document: Document) -> None:
        step = next(op for op in document["operations"] if op["id"] == "ring_base")
        step["torque"] = {
            "status": "known",
            "value": {"value": 0.5, "units": "N_m"},
            "sources": [{"kind": "decision", "reference": "DR-004", "decision": "DR-004"}],
            "basis": "user_declared",
        }

    _edit_yaml(root / "design" / "assembly.yaml", change)


@pytest.mark.parametrize(
    ("restated", "expected"),
    [
        pytest.param({"value": 500, "units": "N_mm"}, [], id="equal-in-another-unit"),
        pytest.param(
            {"value": 0.8, "units": "N_m"},
            [
                (
                    "annotations.torque_mismatch",
                    "error",
                    "ring_base",
                    "/sets/arm_sub/assembly_steps/1/entry/fasteners/0/torque",
                )
            ],
            id="differing",
        ),
    ],
)
def test_a_restated_torque_is_the_steps(
    lamp_arm: Path, restated: dict[str, Any], expected: list[Any]
) -> None:
    _ring_base_torque(lamp_arm)
    document = _fixture()
    document["sets"]["arm_sub"]["assembly_steps"][1]["entry"]["fasteners"][0]["torque"] = restated
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == expected


def test_a_torque_restated_for_a_step_that_states_none_gives_a_torque_mismatch(lamp_arm: Path) -> None:
    document = _fixture()
    document["sets"]["arm_sub"]["assembly_steps"][1]["entry"]["fasteners"][0]["torque"] = {
        "value": 0.5,
        "units": "N_m",
    }
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == [
        (
            "annotations.torque_mismatch",
            "error",
            "ring_base",
            "/sets/arm_sub/assembly_steps/1/entry/fasteners/0/torque",
        )
    ]


def test_an_edit_whose_target_is_gone_stays_in_the_file_and_gives_one_located_finding(lamp_arm: Path) -> None:
    # no_link_callout removes the callout keyed by LMP-0003, which no other edit names
    shutil.copyfile(FIXTURE, lamp_arm / ANNOTATIONS)
    before = (lamp_arm / ANNOTATIONS).read_bytes()
    shutil.rmtree(lamp_arm / "design" / "parts" / "LMP-0003")
    findings = validate(lamp_arm)
    assert (lamp_arm / ANNOTATIONS).read_bytes() == before
    assert _at_annotations(findings) == [(DANGLING, "error", "LMP-0003", "/sets/arm_sub/callouts/1/key/PN")]


def test_a_set_for_a_subject_the_record_lacks_gives_one_dangling_reference(lamp_arm: Path) -> None:
    document = _fixture()
    document["sets"]["gone_sub"] = {
        "notes": [{"id": "n", "op": "add", "entry": {"scope": "set", "text": "Hi"}}]
    }
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == [(DANGLING, "error", "gone_sub", "/sets/gone_sub")]


def _at_stage(root: Path, stage: str) -> None:
    def change(document: Document) -> None:
        document["flow"]["stage"] = stage
        document["flow"]["recheck_from"] = stage

    _edit_yaml(root / "design" / "product.yaml", change)


def test_deleting_assembly_yaml_before_layout_leaves_every_assembly_id_dangling(lamp_arm: Path) -> None:
    # An absent assembly.yaml holds no id; the concept stage doesn't report it missing, so these are the only
    # findings that name what the edits lost.
    _at_stage(lamp_arm, "concept")
    (lamp_arm / "design" / "assembly.yaml").unlink()
    shutil.copyfile(FIXTURE, lamp_arm / ANNOTATIONS)
    findings = validate(lamp_arm, stage_outputs=shipped_stage_outputs())
    assert not [f for f in findings if f.path == "design/assembly.yaml" and f.severity.value == "error"]
    assert _at_annotations(findings) == [
        (DANGLING, "error", "arm_sub", "/sets/arm_sub"),
        (DANGLING, "error", "base_sub", "/sets/base_sub"),
        (DANGLING, "error", "@ring-elbow", "/sets/arm_sub/groups/1/entry/members/0"),
        (DANGLING, "error", "@ring-head", "/sets/arm_sub/groups/1/entry/members/1"),
        (DANGLING, "error", "press_base_pin", "/sets/arm_sub/assembly_steps/0/key"),
        (DANGLING, "error", "LMP-0005", "/sets/arm_sub/assembly_steps/0/entry/adds/0"),
        (DANGLING, "error", "ring_base", "/sets/arm_sub/assembly_steps/1/entry/step"),
        (DANGLING, "error", "@ring-base", "/sets/arm_sub/assembly_steps/1/entry/fasteners/0/occurrence"),
        (DANGLING, "error", "ring_head", "/sets/arm_sub/assembly_steps/2/key"),
        (DANGLING, "error", "J-001", "/sets/LMP-0001/welds/0/entry/joint"),
    ]


def test_deleting_interfaces_yaml_before_specify_leaves_every_interface_id_dangling(lamp_arm: Path) -> None:
    # An absent interfaces.yaml holds no id and states no fit, so the fit callouts lose their kind too.
    _at_stage(lamp_arm, "intent")
    (lamp_arm / "design" / "interfaces.yaml").unlink()
    shutil.copyfile(FIXTURE, lamp_arm / ANNOTATIONS)
    findings = validate(lamp_arm, stage_outputs=shipped_stage_outputs())
    assert not [f for f in findings if f.path == "design/interfaces.yaml" and f.severity.value == "error"]
    assert _at_annotations(findings) == [
        (
            "annotations.callout_kind",
            "error",
            "elbow_bore",
            "/sets/arm_sub/callouts/0/entry/target/feature_kind",
        ),
        (
            "annotations.callout_kind",
            "error",
            "journal",
            "/sets/arm_sub/callouts/2/entry/target/feature_kind",
        ),
        (DANGLING, "error", "IF-001", "/sets/LMP-0001/welds/1/key"),
    ]


def test_a_bare_pn_placed_several_times_as_a_fastener_gives_one_dangling_reference(lamp_arm: Path) -> None:
    # LMP-0011 is placed three times (@ring-base, @ring-elbow, @ring-head), so its PN names no one occurrence
    document = _fixture()
    document["sets"]["arm_sub"]["assembly_steps"][1]["entry"]["fasteners"][0]["occurrence"] = "LMP-0011"
    _write(lamp_arm, document)
    findings = validate(lamp_arm)
    location = "/sets/arm_sub/assembly_steps/1/entry/fasteners/0/occurrence"
    assert _at_annotations(findings) == [(DANGLING, "error", "LMP-0011", location)]
    [message] = _messages(findings)
    assert "placed 3 times" in message


def _two_components(document: Document) -> None:
    """LMP-0001 has the components shell and core, and a critical surface lip that lies on shell only."""
    intent = document["intent"]
    intent["components"] = [{"id": "shell", "witness": [0, 0, 1]}, {"id": "core", "witness": [0, 0, 2]}]
    intent["critical_surfaces"] = [
        {
            "id": "lip_face",
            "feature": "lip",
            "component": "shell",
            "role": "other",
            "dimension_state": "as_manufactured",
        }
    ]


def _also_a_drawing_feature(document: Document) -> None:
    """lip is also a drawing feature, which names no component."""
    _two_components(document)
    document.setdefault("drawing", {}).setdefault("features", {})["lip"] = {"size": "general"}


_ON_CORE = (
    DANGLING,
    "error",
    "LMP-0001 component core feature lip",
    "/sets/LMP-0001/finishes/0/entry/target/feature/feature",
)


@pytest.mark.parametrize(
    ("part", "component", "expected"),
    [
        pytest.param(_two_components, "shell", [], id="its-component"),
        pytest.param(_two_components, "core", [_ON_CORE], id="another-component"),
        pytest.param(_also_a_drawing_feature, "shell", [], id="drawing-feature-its-component"),
        pytest.param(_also_a_drawing_feature, "core", [_ON_CORE], id="drawing-feature-another-component"),
    ],
)
def test_a_feature_resolves_only_on_the_component_it_lies_on(
    lamp_arm: Path, part: Callable[[Document], None], component: str, expected: list[Any]
) -> None:
    # A drawing feature names no component, so it doesn't put lip on core while a critical surface puts it on shell
    _edit_yaml(lamp_arm / "design" / "parts" / "LMP-0001" / "part.yaml", part)
    document = _fixture()
    target = document["sets"]["LMP-0001"]["finishes"][0]["entry"]["target"]
    target["feature"] = {"feature": "lip", "component": component}
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == expected


def test_a_fit_endpoint_kept_only_in_extension_metadata_declares_no_feature(lamp_arm: Path) -> None:
    # previous_fit is no contract field of limits, so its endpoints are no fit and old_band is declared nowhere
    def obsolete_fit(document: Document) -> None:
        limits = document["interfaces"][0]["limits"]
        limits["previous_fit"] = {
            "fit": "5 H7/p6",
            "hole": {"PN": "LMP-0002", "feature": "hub_bore"},
            "shaft": {"PN": "LMP-0005", "feature": "old_band"},
        }

    _edit_yaml(lamp_arm / "design" / "interfaces.yaml", obsolete_fit)
    document = _fixture()
    target = document["sets"]["arm_sub"]["callouts"][2]["entry"]["target"]
    target["feature"] = {"feature": "old_band"}
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == [
        (
            DANGLING,
            "error",
            "LMP-0005 feature old_band",
            "/sets/arm_sub/callouts/2/entry/target/feature/feature",
        )
    ]


def test_a_hole_callout_on_a_heat_set_bore_the_interface_names_gives_no_finding(lamp_arm: Path) -> None:
    # IF-005's heat_set names its host LMP-0004 by the pair and its bore by feature; no part declares insert_bore
    def rename_bore(document: Document) -> None:
        document["interfaces"][4]["limits"]["heat_set"][0]["feature"] = "insert_bore"

    _edit_yaml(lamp_arm / "design" / "interfaces.yaml", rename_bore)
    document = _fixture()
    bore = {"PN": "LMP-0004", "feature": {"feature": "insert_bore"}, "feature_kind": "hole"}
    label = {"PN": "LMP-0004", "name": "Head", "material": "PETG", "finish": "As printed"}
    callout = {"id": "insert_bore", "op": "add", "entry": {"target": bore, "label": label}}
    document["sets"]["arm_sub"]["callouts"].append(callout)
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == []


def _without_shell(document: Document) -> None:
    """The two-component part, with its component shell deleted."""
    _two_components(document)
    document["intent"]["components"] = [{"id": "core", "witness": [0, 0, 2]}]


def _without_shell_or_lip(document: Document) -> None:
    """The two-component part, with its component shell and its feature lip deleted."""
    _without_shell(document)
    surface = document["intent"]["critical_surfaces"][0]
    surface["id"], surface["feature"], surface["component"] = "rim_face", "rim", "core"


_NO_SHELL = (
    DANGLING,
    "error",
    "LMP-0001 component shell",
    "/sets/LMP-0001/finishes/0/entry/target/feature/component",
)
_NO_LIP = (
    DANGLING,
    "error",
    "LMP-0001 feature lip",
    "/sets/LMP-0001/finishes/0/entry/target/feature/feature",
)


@pytest.mark.parametrize(
    ("part", "expected"),
    [
        pytest.param(_without_shell, [_NO_SHELL], id="component"),
        pytest.param(_without_shell_or_lip, [_NO_SHELL, _NO_LIP], id="component-and-feature"),
    ],
)
def test_a_deleted_component_and_a_deleted_feature_each_give_one_dangling_reference(
    lamp_arm: Path, part: Callable[[Document], None], expected: list[Any]
) -> None:
    _edit_yaml(lamp_arm / "design" / "parts" / "LMP-0001" / "part.yaml", part)
    document = _fixture()
    target = document["sets"]["LMP-0001"]["finishes"][0]["entry"]["target"]
    target["feature"] = {"feature": "lip", "component": "shell"}
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == expected


def _spare_ring(member: bool) -> Callable[[Document], None]:
    """An explicit occurrence ring-spare of LMP-0011, in arm_sub when `member`."""

    def change(document: Document) -> None:
        document["occurrences"].append({"id": "ring-spare", "PN": "LMP-0011"})
        if member:
            next(sub for sub in document["subassemblies"] if sub["id"] == "arm_sub")["occurrences"].append(
                "@ring-spare"
            )

    return change


_SPARE_BORE = (
    DANGLING,
    "error",
    "LMP-0011 feature spare_bore",
    "/sets/arm_sub/callouts/3/entry/target/feature/feature",
)


@pytest.mark.parametrize(
    ("assembly", "host", "expected"),
    [
        pytest.param(_spare_ring(member=True), "@ring-spare", [], id="placed-occurrence"),
        pytest.param(
            _spare_ring(member=False), "@ring-spare", [_SPARE_BORE], id="occurrence-in-no-subassembly"
        ),
        pytest.param(None, "LMP-0011", [_SPARE_BORE], id="pn-placed-three-times"),
    ],
)
def test_a_heat_set_bore_is_declared_only_on_a_host_the_inventory_resolves(
    lamp_arm: Path, assembly: Callable[[Document], None] | None, host: str, expected: list[Any]
) -> None:
    # The interface rule reports a host the inventory rejects; the bore it would hold is declared nowhere.
    def host_bore(document: Document) -> None:
        heat_set = document["interfaces"][4]["limits"]["heat_set"][0]
        heat_set["pair"][0], heat_set["feature"] = host, "spare_bore"

    if assembly is not None:
        _edit_yaml(lamp_arm / "design" / "assembly.yaml", assembly)
    _edit_yaml(lamp_arm / "design" / "interfaces.yaml", host_bore)
    document = _fixture()
    bore = {"PN": "LMP-0011", "feature": {"feature": "spare_bore"}, "feature_kind": "hole"}
    label = {"PN": "LMP-0004", "name": "Head", "material": "PETG", "finish": "As printed"}
    callout = {"id": "spare_bore", "op": "add", "entry": {"target": bore, "label": label}}
    document["sets"]["arm_sub"]["callouts"].append(callout)
    _write(lamp_arm, document)
    assert _at_annotations(validate(lamp_arm)) == expected


def _derived_set(groups: list[dict[str, Any]]) -> AnnotationSet:
    return AnnotationSet.model_validate(
        {
            "subject": "arm_sub",
            "groups": groups,
            "callouts": [
                {"origin": "derived", "entry": {"target": {"PN": "LMP-0003"}, "label": _label("LMP-0003")}}
            ],
            "materials": [],
            "finishes": [],
            "notes": [],
            "welds": [],
            "assembly_steps": [
                {"origin": "derived", "entry": {"number": 1, "step": step, "adds": [], "fasteners": []}}
                for step in ("press_base_pin", "ring_head")
            ],
        }
    )


def _label(pn: str) -> dict[str, str]:
    return {"PN": pn, "name": "Upper link", "material": "Aluminum 6061-T6", "finish": "As machined; deburred"}


def _group(group_id: str) -> dict[str, Any]:
    return {"origin": "derived", "entry": {"id": group_id, "kind": "construction", "members": ["LMP-0002"]}}


def test_check_set_with_every_key_derived_gives_no_orphan_edit() -> None:
    edits = AnnotationEdits.model_validate(_fixture())
    assert check_set(_derived_set([_group("retaining"), _group("construction")]), edits) == []


def test_check_set_without_a_replaced_key_gives_one_orphan_edit() -> None:
    edits = AnnotationEdits.model_validate(_fixture())
    findings = check_set(_derived_set([_group("construction")]), edits)
    assert [(f.code, f.severity.value, f.path, f.subject, f.pointer) for f in findings] == [
        ("annotations.orphan_edit", "warning", ANNOTATIONS, "retaining_rings", "/sets/arm_sub/groups/1/key")
    ]


def test_check_set_counts_an_edited_entry_as_no_derived_one() -> None:
    edits = AnnotationEdits.model_validate(_fixture())
    edited = {"origin": "edited", "edit": "retaining_rings", "entry": _group("retaining")["entry"]}
    findings = check_set(_derived_set([edited, _group("construction")]), edits)
    assert [(f.code, f.pointer) for f in findings] == [
        ("annotations.orphan_edit", "/sets/arm_sub/groups/1/key")
    ]


def _inspect_arm(document: Document) -> None:
    document["operations"].append(
        {
            "id": "inspect_arm",
            "kind": "inspect",
            "part": "LMP-0002",
            "acceptance": {"kind": "inspected", "features": ["elbow_bore"]},
        }
    )


@pytest.mark.parametrize(
    ("assembly", "expected"),
    [
        pytest.param(_inspect_arm, [], id="inspect-step"),
        pytest.param(
            None,
            [
                (DANGLING, "error", "inspect_arm", "/sets/arm_sub/assembly_steps/3/key"),
            ],
            id="no-such-step",
        ),
    ],
)
def test_an_assembly_step_resolves_by_spec_006s_step_id_of_any_kind(
    lamp_arm: Path, assembly: Callable[[Document], None] | None, expected: list[Any]
) -> None:
    if assembly is not None:
        _edit_yaml(lamp_arm / "design" / "assembly.yaml", assembly)
    document = _fixture()
    step = {"number": 3, "step": "inspect_arm", "adds": [], "fasteners": []}
    document["sets"]["arm_sub"]["assembly_steps"].append(
        {"id": "inspect_arm_step", "op": "replace", "key": "inspect_arm", "entry": step}
    )
    _write(lamp_arm, document)
    assert read_record(lamp_arm).assembly is not None
    assert _at_annotations(validate(lamp_arm)) == expected


PART, OCCURRENCE = "part", "occurrence"
IDENTITIES = {
    Reference(PART, "LMP-0005"): "LMP-0005",
    Reference(PART, "LMP-0006"): "LMP-0006",
    Reference(PART, "LMP-0007"): "LMP-0007",
    Reference(OCCURRENCE, "@ring-elbow"): "LMP-0011@ring-elbow",
    Reference(OCCURRENCE, "@ring-head"): "LMP-0011@ring-head",
    Reference(PART, "LMP-0002"): "LMP-0002",
    Reference(PART, "LMP-0003"): "LMP-0003",
    Reference(OCCURRENCE, "LMP-0005"): "LMP-0005",  # press_base_pin_step adds the pin's implicit occurrence
    Reference(OCCURRENCE, "@ring-base"): "LMP-0011@ring-base",
    Reference(PART, "LMP-0001"): "LMP-0001",
    Reference(PART, MOUNT): MOUNT,
}


def _identities(root: Path) -> dict[Reference, str]:
    read = read_record(root)
    assert read.annotations is not None
    return identities(read.annotations, read)


def _resolver_identities(root: Path) -> dict[str, str]:
    """Each occurrence's identity, by its id, as spec 006's resolver gives it."""
    read = read_record(root)
    assert read.assembly is not None
    placed, _ = inventory(read.assembly, read.parts, read.refused_parts)
    return {
        ident: found.identity
        for ident, found in resolve_occurrences(read.assembly, read.parts, placed).items()
    }


def test_every_annotated_occurrence_has_the_identity_spec_006s_resolver_gives_it(lamp_arm: Path) -> None:
    shutil.copyfile(FIXTURE, lamp_arm / ANNOTATIONS)
    found = _identities(lamp_arm)
    assert found == IDENTITIES
    resolver = _resolver_identities(lamp_arm)
    occurrences = {key.ref: identity for key, identity in found.items() if key.what == OCCURRENCE}
    assert occurrences == {ref: resolver[ref.removeprefix("@")] for ref in occurrences}
    assert occurrences == {
        "LMP-0005": "LMP-0005",
        **{ref: f"LMP-0011{ref}" for ref in ("@ring-elbow", "@ring-head", "@ring-base")},
    }


def _place_base_pin_explicitly(document: Document) -> None:
    """The base pin, LMP-0005, as the arm's sole explicit placement `@pin-base`, not an implicit one."""
    arm = next(sub for sub in document["subassemblies"] if sub["id"] == "arm_sub")
    arm["parts"].remove("LMP-0005")
    arm["occurrences"].append("@pin-base")
    document["occurrences"].append({"id": "pin-base", "PN": "LMP-0005"})


def test_a_bare_pn_of_one_explicit_placement_has_its_occurrences_identity_and_its_parts(
    lamp_arm: Path,
) -> None:
    # The fixture's press_base_pin_step adds LMP-0005 by its bare PN, which now names the explicit @pin-base; the
    # buy group and the callout name the part.
    _edit_yaml(lamp_arm / "design" / "assembly.yaml", _place_base_pin_explicitly)
    shutil.copyfile(FIXTURE, lamp_arm / ANNOTATIONS)
    assert _at_annotations(validate(lamp_arm)) == []
    found = _identities(lamp_arm)
    assert found[Reference(OCCURRENCE, "LMP-0005")] == "LMP-0005@pin-base"
    assert found[Reference(PART, "LMP-0005")] == "LMP-0005"
    assert _resolver_identities(lamp_arm)["pin-base"] == "LMP-0005@pin-base"


def test_the_same_record_gives_the_same_identities_on_two_runs(lamp_arm: Path, tmp_path: Path) -> None:
    shutil.copyfile(FIXTURE, lamp_arm / ANNOTATIONS)
    first = _identities(lamp_arm)
    copy = tmp_path / "copy"
    shutil.copytree(lamp_arm, copy)
    assert _identities(lamp_arm) == first
    assert _identities(copy) == first
    assert first == IDENTITIES
