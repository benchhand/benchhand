# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The product and scene trees of a v8 project, with instance paths, roles, transforms and the BOM (design-v8.7
§14, M3.3a; spec 006 FR-055). Each test writes a project's TOML files and reads them through the loaders and
``load_scene``, the path the build takes."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.provider.protocol_schema import ExportTreeLeaf, ExportTreeNode
from benchhand_core.kernel.scene import Built, Refused, SceneRefusedError, build_scene, load_scene

MADE = 'title = "{pn}"\nsupply = "make"\nprocess = "fdm"\n'
BOUGHT = 'title = "{pn}"\nsupply = "buy"\ndesignation = "{pn} commodity"\n'
EXISTING = 'title = "{pn}"\nsupply = "existing"\n'
RING, DESK, SCREW, ARM_PART = "LMP-0011", "LMP-0003", "LMP-0005", "LMP-0001"
KINDS = {RING: MADE, ARM_PART: MADE, DESK: EXISTING, SCREW: BOUGHT}
CAP = 5000


def write_project(root: Path, assembly: str, kinds: dict[str, str] = KINDS) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "assembly.toml").write_text(assembly, encoding="utf-8")
    for pn, text in kinds.items():
        (root / "parts" / pn).mkdir(parents=True, exist_ok=True)
        (root / "parts" / pn / "part.toml").write_text(text.format(pn=pn), encoding="utf-8")
    return root


def scene(tmp_path: Path, assembly: str, kinds: dict[str, str] = KINDS) -> Built:
    result = load_scene(write_project(tmp_path / "project", assembly, kinds), "lamp")
    assert isinstance(result, Built), result
    return result


def refusal(tmp_path: Path, assembly: str, kinds: dict[str, str] = KINDS) -> Refused:
    result = load_scene(write_project(tmp_path / "project", assembly, kinds), "lamp")
    assert isinstance(result, Refused), result
    return result


def leaves(node: ExportTreeNode) -> list[ExportTreeLeaf]:
    found: list[ExportTreeLeaf] = []
    for child in node.children:
        if isinstance(child, ExportTreeLeaf):
            found.append(child)
        else:
            found.extend(leaves(child))
    return found


def keys(node: ExportTreeNode) -> list[str]:
    """The keys of the groups below ``node``, depth first."""
    return [
        each
        for child in node.children
        if isinstance(child, ExportTreeNode)
        for each in (child.key, *keys(child))
    ]


ARM_TWICE = """
[subassembly.arm]
title = "Arm"

[occurrence.ring]
pn = "LMP-0011"
parent = "arm"
at = [10, 0, 0]

[occurrence.arm-l]
sub = "arm"
at = [100, 0, 0]

[occurrence.arm-r]
sub = "arm"
at = [-100, 0, 0]
rot = { axis = [0, 0, 1], deg = 180 }
"""


def test_a_subassembly_placed_twice_gives_distinct_instance_paths(tmp_path: Path) -> None:
    built = scene(tmp_path, ARM_TWICE)
    assert [each.occurrence for each in leaves(built.tree.scene)] == ["arm-l/ring", "arm-r/ring"]
    assert [each.path for each in built.instances] == ["arm-l/ring", "arm-r/ring"]
    assert keys(built.tree.scene) == ["arm-l", "arm-r"]
    left, right = leaves(built.tree.scene)
    assert left.placement[3] == pytest.approx(110)
    assert right.placement[3] == pytest.approx(-110)
    assert right.placement[0] == pytest.approx(-1)


EXISTING_DESK = """
[occurrence.desk]
pn = "LMP-0003"

[occurrence.arm]
pn = "LMP-0001"
"""


def test_an_existing_part_is_in_the_scene_but_not_in_the_product_or_the_bom(tmp_path: Path) -> None:
    built = scene(tmp_path, EXISTING_DESK)
    assert [each.occurrence for each in leaves(built.tree.scene)] == ["desk", "arm"]
    assert [each.occurrence for each in leaves(built.tree.product)] == ["arm"]
    assert [(each.pn, each.role.value) for each in built.instances] == [
        ("LMP-0003", "context"),
        ("LMP-0001", "product"),
    ]
    assert [each.pn for each in built.bom] == ["LMP-0001"]


MOUNTED_AND_SPARE = """
[occurrence.screw-1]
pn = "LMP-0005"
role = "kit"

[kit.spare-screw]
pn = "LMP-0005"
qty = 1
"""


def test_a_mounted_kit_item_and_an_unplaced_spare_of_one_part_number_give_bom_quantity_two(
    tmp_path: Path,
) -> None:
    [line] = scene(tmp_path, MOUNTED_AND_SPARE).bom
    assert (line.pn, line.placed, line.spare, line.qty) == ("LMP-0005", 1, 1, 2)


MIXED = (
    ARM_TWICE
    + """
[occurrence.ring-top]
pn = "LMP-0011"

[occurrence.desk]
pn = "LMP-0003"

[occurrence.screw-1]
pn = "LMP-0005"
role = "kit"

[kit.spare-screw]
pn = "LMP-0005"
qty = 3
"""
)


def test_the_product_tree_holds_as_many_leaves_of_a_part_as_the_bom_places(tmp_path: Path) -> None:
    built = scene(tmp_path, MIXED)
    in_product = Counter(each.pn for each in leaves(built.tree.product))
    assert in_product == {"LMP-0011": 3, "LMP-0005": 1}
    assert {each.pn: each.placed for each in built.bom} == dict(in_product)
    assert {each.pn: each.qty for each in built.bom} == {"LMP-0011": 3, "LMP-0005": 4}


def fan_out(per_mid: int, mids: int, extra: int = 0) -> str:
    """``mids`` placements of one subassembly that holds ``per_mid`` parts, and ``extra`` more at the top:
    ``mids * (per_mid + 1) + extra`` occurrence paths, as each placing occurrence has a path of its own."""
    parts = "".join(f'[occurrence.p{n}]\npn = "LMP-0011"\nparent = "mid"\n\n' for n in range(per_mid))
    places = "".join(f'[occurrence.m{n}]\nsub = "mid"\n\n' for n in range(mids))
    tops = "".join(f'[occurrence.x{n}]\npn = "LMP-0011"\n\n' for n in range(extra))
    return f'[subassembly.mid]\ntitle = "Mid"\n\n{parts}{places}{tops}'


def test_a_subassembly_placed_repeatedly_up_to_the_cap_builds(tmp_path: Path) -> None:
    """4,900 part paths and 100 placing paths are 5,000 occurrence paths, the one bound of spec 006 FR-055."""
    built = scene(tmp_path, fan_out(per_mid=49, mids=100))
    assert len(built.instances) == CAP - 100
    assert len(leaves(built.tree.product)) == CAP - 100
    assert built.bom[0].placed == CAP - 100


def test_one_occurrence_path_over_the_cap_gives_assembly_too_large(tmp_path: Path) -> None:
    [finding] = refusal(tmp_path, fan_out(per_mid=49, mids=100, extra=1)).findings
    assert finding.code == "assembly.too_large"
    assert finding.message == (
        "assembly.toml expands to 5,001 occurrence instance paths (4,901 of parts, 100 of subassemblies), "
        "past the fixed bound of 5,000"
    )


def test_grouping_subassemblies_are_counted_in_each_copy_before_the_tree_is_built(tmp_path: Path) -> None:
    """1,001 copies of a module with one part and 20 unplaced groups are 2,002 occurrence paths, within the cap,
    but a scene of 22,023 nodes and leaves: refused by the count, not by the tree's bound once it is made."""
    groups = "".join(f'[subassembly.g{n}]\ntitle = "G{n}"\nparent = "module"\n\n' for n in range(20))
    copies = "".join(f'[occurrence.c{n}]\nsub = "module"\n\n' for n in range(1001))
    text = f'[subassembly.module]\ntitle = "Module"\n\n{groups}[occurrence.part]\npn = "LMP-0011"\nparent = "module"\n\n{copies}'
    [finding] = refusal(tmp_path, text).findings
    assert finding.code == "assembly.too_large"
    assert finding.message == (
        "assembly.toml expands to a scene tree of 22,023 nodes and leaves, past the fixed bound of 20,000"
    )


def chain(depth: int, width: int) -> str:
    """Each of ``depth`` subassemblies places the next ``width`` times, and the last holds a part: width**depth
    part paths, which no tree could hold."""
    tables = ""
    for level in range(depth):
        tables += f'[subassembly.s{level}]\ntitle = "S{level}"\n\n'
        for n in range(width):
            below = f'sub = "s{level + 1}"' if level + 1 < depth else 'pn = "LMP-0011"'
            tables += f'[occurrence.o{level}-{n}]\n{below}\nparent = "s{level}"\n\n'
    return tables + '[occurrence.top]\nsub = "s0"\n'


def test_the_paths_are_counted_before_any_tree_is_built(tmp_path: Path) -> None:
    """Ten levels of ten placements are 10**10 part paths, refused at once: counting is over the subassemblies."""
    [finding] = refusal(tmp_path, chain(depth=10, width=10)).findings
    assert finding.code == "assembly.too_large"
    assert "(10,000,000,000 of parts, 1,111,111,111 of subassemblies)" in finding.message


def test_instance_nesting_past_the_depth_limit_is_refused_before_any_tree_is_built(tmp_path: Path) -> None:
    [finding] = refusal(tmp_path, chain(depth=33, width=1)).findings
    assert finding.code == "assembly.too_large"
    assert finding.message == (
        "assembly.toml nests subassembly instances 33 levels deep, past the limit of 32 (assembly.max_depth)"
    )


def nested(ids: list[str]) -> str:
    """Each id places the next subassembly inside the last, and the innermost holds a ring."""
    tables = ""
    for level, ident in enumerate(ids):
        parent = f'parent = "s{level - 1}"\n' if level else ""
        tables += f'[subassembly.s{level}]\ntitle = "S{level}"\n\n[occurrence.{ident}]\nsub = "s{level}"\n{parent}\n'
    return tables + f'[occurrence.ring]\npn = "LMP-0011"\nparent = "s{len(ids) - 1}"\n'


def test_a_group_label_is_the_local_id_so_a_shallow_long_path_builds(tmp_path: Path) -> None:
    ids = [f"{letter}{'x' * 49}" for letter in "abcd"]
    built = scene(tmp_path, nested(ids))
    [leaf] = leaves(built.tree.scene)
    assert leaf.occurrence == "/".join([*ids, "ring"])
    node = built.tree.scene
    for ident in ids:
        [node] = [child for child in node.children if isinstance(child, ExportTreeNode)]
        assert (node.key, node.label) == (ident, ident)


def test_an_instance_path_at_the_default_nesting_limit_fits_the_leaf_contract(tmp_path: Path) -> None:
    """32 placing ids of 64 characters, the default nesting limit, give a path of 2,116 characters."""
    ids = [f"p{n:02d}{'x' * 61}" for n in range(32)]
    [instance] = scene(tmp_path, nested(ids)).instances
    assert instance.path == "/".join([*ids, "ring"])
    assert len(instance.path) == 32 * 65 + 4


def test_a_subassembly_that_nests_in_a_cycle_is_refused_not_dropped() -> None:
    cycle = AssemblyFile.model_validate(
        {"subassembly": {"a": {"title": "A", "parent": "b"}, "b": {"title": "B", "parent": "a"}}}
    )
    with pytest.raises(SceneRefusedError) as raised:
        build_scene("lamp", cycle, {})
    assert raised.value.finding.code == "kernel.tree_refused"
    assert "a, b nest in a cycle" in raised.value.finding.message


ROLES = """
[subassembly.fixtures]
title = "Fixtures"
role = "tooling"

[subassembly.kitbag]
title = "Kit bag"
role = "kit"

[occurrence.jig]
pn = "LMP-0001"
parent = "fixtures"

[occurrence.screw]
pn = "LMP-0005"
parent = "kitbag"

[occurrence.screw-kit-in-tooling]
pn = "LMP-0011"
parent = "fixtures"
role = "product"

[occurrence.bag]
sub = "kitbag"
role = "context"
"""


def test_an_occurrence_takes_its_own_role_else_its_subassembly_s(tmp_path: Path) -> None:
    built = scene(tmp_path, ROLES)
    assert {each.path: each.role.value for each in built.instances} == {
        "jig": "tooling",
        "bag/screw": "kit",
        "screw-kit-in-tooling": "product",
    }


BOX_AS_TOOLING = """
[subassembly.box]
title = "Box"

[occurrence.screw]
pn = "LMP-0005"
parent = "box"

[occurrence.box-1]
sub = "box"
role = "tooling"
"""


def test_a_placing_occurrence_s_role_does_not_reach_the_parts_of_its_subassembly(tmp_path: Path) -> None:
    """A bought screw with no role in a role-less box is product, wherever the box is placed (spec 006 R4)."""
    built = scene(tmp_path, BOX_AS_TOOLING)
    assert [(each.path, each.role.value) for each in built.instances] == [("box-1/screw", "product")]
    assert [each.occurrence for each in leaves(built.tree.product)] == ["box-1/screw"]
    assert [(each.pn, each.placed, each.qty) for each in built.bom] == [("LMP-0005", 1, 1)]


def test_an_existing_part_that_would_ship_is_refused(tmp_path: Path) -> None:
    text = '[occurrence.desk]\npn = "LMP-0003"\nrole = "product"\n'
    [finding] = refusal(tmp_path, text).findings
    assert finding.code == "kernel.tree_refused"
    assert finding.message == "the existing part LMP-0003 at desk has the role product, so it would ship"


def test_a_part_with_no_readable_record_gives_no_trees(tmp_path: Path) -> None:
    [finding] = refusal(tmp_path, EXISTING_DESK, {DESK: EXISTING}).findings
    assert finding.code == "record.missing"
    assert finding.path == "parts/LMP-0001/part.toml"


def test_a_placement_composes_the_container_s_with_its_own(tmp_path: Path) -> None:
    text = """
[subassembly.pod]
title = "Pod"

[occurrence.ring]
pn = "LMP-0011"
parent = "pod"
at = [5, 0, 0]

[occurrence.pod-1]
sub = "pod"
at = [10, 0, 0]
rot = { axis = [0, 0, 1], deg = 90 }
"""
    [instance] = scene(tmp_path, text).instances
    assert instance.placement == pytest.approx((0, -1, 0, 10, 1, 0, 0, 5, 0, 0, 1, 0, 0, 0, 0, 1))


VIEWER_ROLES = """
[occurrence.arm]
pn = "LMP-0001"

[occurrence.screw]
pn = "LMP-0005"

[occurrence.desk]
pn = "LMP-0003"

[occurrence.jig]
pn = "LMP-0011"
role = "tooling"

[occurrence.ghost]
pn = "LMP-0001"
role = "context"
"""


def test_each_leaf_carries_what_it_is_to_a_viewer(tmp_path: Path) -> None:
    """A shipped occurrence is its part's supply, an existing part is existing whatever its role, and any other
    occurrence is its role: the leaf's ``role`` is what the GLB mark of ``viewer/glb-extras`` holds."""
    built = scene(tmp_path, VIEWER_ROLES)
    assert [(each.occurrence, getattr(each.role, "value", None)) for each in leaves(built.tree.scene)] == [
        ("arm", "make"),
        ("screw", "buy"),
        ("desk", "existing"),
        ("jig", "tooling"),
        ("ghost", "context"),
    ]
    assert [(each.occurrence, getattr(each.role, "value", None)) for each in leaves(built.tree.product)] == [
        ("arm", "make"),
        ("screw", "buy"),
    ]


JOINTED = (
    ARM_TWICE
    + """
[joint.j-002]
type = "fixed"
parent = "arm-l"
child = "arm-l/ring"
axis = [0, 0, 1]
origin = [0, 0, 0]
nominal = 0
range = [0, 0]

[joint.j-001]
type = "revolute"
parent = "arm-l/ring"
child = "arm-r/ring"
axis = [0, 1, 0]
origin = [5, 0, 2]
nominal = 10
range = [-20, 30]
"""
)


def test_the_tree_carries_each_joint_between_two_scene_occurrences_and_no_other(tmp_path: Path) -> None:
    """j-002's parent is the occurrence that places a subassembly, no leaf of the scene, so the GLB holds no frame of
    it, as the kernel's sweep poses no such joint."""
    built = scene(tmp_path, JOINTED)

    assert [each.model_dump(mode="json") for each in built.tree.joints or ()] == [
        {
            "joint": "j-001",
            "type": "revolute",
            "parent": "arm-l/ring",
            "child": "arm-r/ring",
            "axis": [0.0, 1.0, 0.0],
            "origin": [5.0, 0.0, 2.0],
            "nominal": 10.0,
            "range": [-20.0, 30.0],
        }
    ]


def test_a_tree_with_no_joint_carries_none(tmp_path: Path) -> None:
    assert scene(tmp_path, ARM_TWICE).tree.joints is None


def test_a_joint_with_a_frame_whose_nominal_lies_outside_its_range_gives_no_trees(tmp_path: Path) -> None:
    """PR #1464 review r1 (P0): j-001 at 100 over [-20, 30], whose slider would start at 30 and claim 100 while the
    scene shows the nominal geometry. The kernel's sweep refuses the same joint."""
    found = refusal(tmp_path, JOINTED.replace("nominal = 10", "nominal = 100"))

    (finding,) = [each for each in found.findings if each.code == "kernel.tree_refused"]
    assert finding.message.endswith("the nominal of joint j-001, 100, is outside its range [-20, 30]")
