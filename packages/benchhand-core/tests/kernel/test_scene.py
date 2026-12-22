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
    """``mids`` placements of one subassembly that holds ``per_mid`` parts, and ``extra`` more at the top."""
    parts = "".join(f'[occurrence.p{n}]\npn = "LMP-0011"\nparent = "mid"\n\n' for n in range(per_mid))
    places = "".join(f'[occurrence.m{n}]\nsub = "mid"\n\n' for n in range(mids))
    tops = "".join(f'[occurrence.x{n}]\npn = "LMP-0011"\n\n' for n in range(extra))
    return f'[subassembly.mid]\ntitle = "Mid"\n\n{parts}{places}{tops}'


def test_a_subassembly_placed_repeatedly_up_to_the_cap_builds(tmp_path: Path) -> None:
    """Builds 5,000 leaves: the cap itself is the contract (spec 006 FR-055), so a PR must catch a wrong bound."""
    built = scene(tmp_path, fan_out(per_mid=50, mids=100))
    assert len(built.instances) == CAP
    assert len(leaves(built.tree.product)) == CAP
    assert built.bom[0].placed == CAP


def test_one_instance_path_over_the_cap_gives_assembly_too_large(tmp_path: Path) -> None:
    [finding] = refusal(tmp_path, fan_out(per_mid=50, mids=100, extra=1)).findings
    assert finding.code == "assembly.too_large"
    assert (
        finding.message == "assembly.toml expands to 5,001 part instance paths, past the fixed bound of 5,000"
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
    assert "expands to 10,000,000,000 part instance paths" in finding.message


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
