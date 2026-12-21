# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A guideline set's edit changes the `source` fingerprint of only the parts whose capability profile and material
it applies to, through change impact (spec 013 US5, FR-029; FR-059 and FR-070 for a refused file).

Each test edits the guideline folder of the lamp-arm record (converted to record_version 3) as a user would, reads
the current record as a side before and after (`current_side`, the production path) and compares the two. The
lamp arm gains two printers, `tst_printer` (0.4 mm nozzle) and `tst_other` (0.8 mm), two material profiles,
`mat_a` (family pa) and `mat_b` (family pc), and the TST parts below; the lamp arm's own parts print on `h2d`, and
the stale sets name the TST parts only, as the prototype's tests do.

Ported from the prototype's tests (reference_commit 412b5d9), each under the prototype's name:

| Prototype case (reference/skills/cad-record/tests/) | Port or reason |
| --- | --- |
| test_guideline_staleness.py Staleness.test_a_loaded_record_carries_the_digest_of_each_applicable_set_by_profile | same name |
| test_guideline_staleness.py Staleness.test_checking_a_record_carries_the_same_digests | same name |
| test_guideline_staleness.py Staleness.test_a_record_normalized_without_a_project_directory_carries_no_digests | same name |
| test_guideline_staleness.py Staleness.test_editing_an_applicable_set_changes_the_source_fingerprint_and_no_other_domain | same name |
| test_guideline_staleness.py Staleness.test_editing_a_set_that_cannot_apply_leaves_the_fingerprints_alone | same name |
| test_guideline_staleness.py Staleness.test_a_project_set_that_shadows_a_shipped_set_changes_the_source_fingerprint | same name |
| test_guideline_staleness.py Staleness.test_removing_the_last_set_changes_the_source_fingerprint_back | same name |
| test_guideline_staleness.py Staleness.test_a_refused_project_file_is_a_problem_of_the_loaded_record | same name; the verdict and its window: test_reopen.py test_a_refused_guideline_gives_an_incomplete_verdict_with_its_window_and_names_its_subjects |
| test_guideline_staleness.py Fingerprints.test_a_source_without_a_locator_fingerprints_as_it_did_before_the_field_existed | same name |
| test_guideline_staleness.py Fingerprints.test_a_source_locator_is_part_of_the_fingerprint_when_stated | same name |
| test_guideline_staleness.py Fingerprints.test_a_locator_with_a_value_changes_the_fingerprint | same name |
| test_guideline_staleness.py PacketKeys.test_a_resolved_set_has_a_dependency_key_the_check_result_schema_accepts | not ported: benchhand has no guideline packet key (the prototype's guidelines.py `packet_key`); no check result names a guideline set as a dependency |
| test_guideline_staleness.py PacketKeys.test_the_dependencies_map_each_key_to_its_digest | not ported: as above, no `packet_dependencies` |
| test_guideline_staleness.py PacketKeys.test_two_ids_that_give_one_key_are_an_error | not ported: as above; discovery still refuses the second id, test_discovery_refuses_the_second_of_two_ids_that_collide |
| test_guideline_staleness.py PacketKeys.test_discovery_refuses_the_second_of_two_ids_that_collide | same name |
| test_guideline_material_staleness.py, all 13 MaterialStaleness cases | same name each |

The prototype's `test_a_part_with_the_main_material_key_absent_...` part is no record_version 3 part: the part
contract requires `intent.material_profile`, so the port shows that such a part is refused and the comparison is
incomplete, never fresh.
"""

from __future__ import annotations

import copy
import hashlib
import shutil
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.guideline_files import load_shipped
from benchhand_core.record.evidence.guidelines import record_digests
from benchhand_core.record.evidence.reader import current_geometry
from benchhand_core.record.impact.compare import Impact, UnreadInput
from benchhand_core.record.impact.sides import (
    GUIDELINE_REFUSED,
    NoSide,
    Side,
    current_read_side,
    current_side,
    record_side,
)
from benchhand_core.record.store import load_record, read_record

from ..evidence.conftest import build_legacy as build
from .test_compare import assembly, compared, document, known, part, since_v1
from .test_sides import SNAPSHOT, tree

PROJECT_SETS = Path(documents.GUIDELINES_DIR)

# The TST parts, by the prototype's names: what each is made of, and the printer of its route.
PART_A = "LMP-0101"  # PA: mat_a
PART_B = "LMP-0102"  # PB: mat_b
PART_N = "LMP-0103"  # PN: no material (unknown)
PART_U = "LMP-0104"  # PU: mat_ghost, which the record lacks
PART_B_WITH_A = "LMP-0105"  # PBA: mat_b, with a component of mat_a
PART_O = "LMP-0106"  # PO: mat_a on tst_other
PART_G = "LMP-0107"  # PG: mat_b, with a component of mat_ghost
PART_X = "LMP-0108"  # PX: mat_b, with a component of unknown material
PART_I = "LMP-0109"  # PI: mat_b, with a component that omits its material
PART_NB = "LMP-0111"  # PNB: no main material by declaration (not applicable), a component of mat_b
PART_M = "LMP-0110"  # PM: no main material key at all, a component of mat_b (refused by the part contract)
TST_PARTS = (PART_A, PART_B, PART_N, PART_U, PART_B_WITH_A, PART_O, PART_G, PART_X, PART_I, PART_NB)

UNKNOWN = {"status": "unknown", "reason": "TST material not chosen"}
NOT_APPLICABLE = {"status": "not_applicable", "reason": "TST its components carry the material"}
CITE = {
    "kind": "supplier",
    "reference": "TST guide",
    "url": "https://example.org/tst-guide",
    "accessed": "2026-12-10",
    "locator": "table 2",
}


def guideline(ident: str, minimum: float = 0.8, revision: int = 1, **scope: Any) -> dict[str, Any]:
    """A guideline set `ident` for fdm with one minimum-wall limit of `minimum` mm."""
    return {
        "schema_version": 1,
        "id": ident,
        "revision": revision,
        "title": f"{ident} (TST)",
        "scope": {"process": "fdm", **scope},
        "limits": [
            {
                "characteristic": "min_wall",
                "operator": ">=",
                "quantity": {"value": minimum, "units": "mm"},
                "citations": [CITE],
            }
        ],
    }


def nozzle(lower: float, upper: float) -> dict[str, Any]:
    return {"lower": lower, "upper": upper, "units": "mm"}


def put(directory: Path, name: str, data: dict[str, Any]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.yaml"
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def printer(base: dict[str, Any], ident: str, diameter: float) -> dict[str, Any]:
    """The lamp arm's h2d profile as the fdm printer `ident` with a `diameter` mm nozzle."""
    profile = copy.deepcopy(base)
    profile.update(id=ident, title=f"TST printer {ident}")
    profile["parameters"]["nozzle_diameter"]["value"] = {"value": diameter, "units": "mm"}
    return profile


def material(base: dict[str, Any], ident: str, family: str) -> dict[str, Any]:
    """The lamp arm's petg profile as the material `ident` of the structured family `family`."""
    profile = copy.deepcopy(base)
    profile.update(id=ident, title=f"TST {family}", family=family.upper(), material_family=known(family))
    return profile


def component(name: str, made_of: Any = None) -> dict[str, Any]:
    found: dict[str, Any] = {"id": name, "witness": [0, 0, 0]}
    if made_of is not None:
        found["material_profile"] = made_of
    return found


def add_part(root: Path, pn: str, made_of: Any, profile: str = "tst_printer", *components: Any) -> None:
    """A copy of the bracket LMP-0001 as `pn`, made of `made_of`, printed on `profile`, with `components`."""
    shutil.copytree(root / "design" / "parts" / "LMP-0001", root / "design" / "parts" / pn)

    def change(data: dict[str, Any]) -> None:
        data["PN"] = pn
        intent = data["intent"]
        intent["material_profile"] = made_of
        intent["route"] = [{**intent["route"][0], "capability": profile}]
        if components:
            intent["components"] = list(components)

    part(root, pn, change)
    assembly(root, lambda data: data["subassemblies"][0]["parts"].append(pn))


@pytest.fixture(scope="module")
def tst_template(migrated_trees: dict[str, Path], tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The lamp arm with the TST printers, materials and parts, built once for the module; tests take a copy."""
    lamp_arm = tmp_path_factory.mktemp("tst") / "lamp-arm"
    shutil.copytree(migrated_trees["lamp-arm"], lamp_arm / "design")
    document(
        lamp_arm,
        "manufacturing/capabilities.yaml",
        lambda data: data["profiles"].extend(
            [printer(data["profiles"][0], "tst_printer", 0.4), printer(data["profiles"][0], "tst_other", 0.8)]
        ),
    )
    document(
        lamp_arm,
        "manufacturing/materials.yaml",
        lambda data: data["profiles"].extend(
            [material(data["profiles"][0], "mat_a", "pa"), material(data["profiles"][0], "mat_b", "pc")]
        ),
    )
    add_part(lamp_arm, PART_A, "mat_a")
    add_part(lamp_arm, PART_B, "mat_b")
    add_part(lamp_arm, PART_N, UNKNOWN)
    add_part(lamp_arm, PART_U, "mat_ghost")
    add_part(lamp_arm, PART_B_WITH_A, "mat_b", "tst_printer", component("body", "mat_a"))
    add_part(lamp_arm, PART_O, "mat_a", "tst_other")
    add_part(lamp_arm, PART_G, "mat_b", "tst_printer", component("body", "mat_ghost"))
    add_part(lamp_arm, PART_X, "mat_b", "tst_printer", component("body", UNKNOWN))
    add_part(lamp_arm, PART_I, "mat_b", "tst_printer", component("body"))
    add_part(lamp_arm, PART_NB, NOT_APPLICABLE, "tst_printer", component("body", "mat_b"))
    return lamp_arm


@pytest.fixture
def tst(tst_template: Path, tmp_path: Path) -> Path:
    """A copy of the lamp arm with the TST printers, materials and parts."""
    root = tmp_path / "lamp-arm"
    shutil.copytree(tst_template, root)
    return root


def current(root: Path, shipped: Path | None = None) -> Side:
    """The current record of `root` as a side, with the shipped sets of `shipped`, asserting it wrote nothing."""
    before = tree(root)
    found = current_side(
        root, load_record(root), shipped_guidelines=load_shipped(shipped) if shipped is not None else None
    )
    assert tree(root) == before, "reading the current record wrote to the project"
    assert isinstance(found, Side), found
    return found


def impact_of(root: Path, edit: Callable[[], Any], shipped: Path | None = None) -> Impact:
    """The comparison of the current record of `root` before and after `edit`."""
    before = current(root, shipped)
    edit()
    return compared(root, before, current(root, shipped))


def stale(root: Path, name: str, ident: str, **scope: Any) -> set[str]:
    """The TST parts whose `source` changes when the set `ident` in `name`.yaml goes from 0.8 to 0.9 mm."""
    directory = root / PROJECT_SETS
    put(directory, name, guideline(ident, 0.8, **scope))
    found = impact_of(root, lambda: put(directory, name, guideline(ident, 0.9, **scope)))
    return {pn for pn in TST_PARTS if "source" in found.changed.get(pn, ())}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def projection(side: Side, pn: str) -> dict[str, Any]:
    """The values the fingerprints of part `pn` of `side` digest, per domain (the production projection)."""
    return fp._Values(side.record_view(), side.inventory, side.geometry).values(pn)


def guideline_sources(side: Side, pn: str) -> dict[str, str]:
    """The guideline entries of the `source` values of part `pn` of `side`."""
    return {key: sha for key, sha in projection(side, pn)["source"].items() if key.startswith("guideline:")}


# --- test_guideline_staleness.py, Staleness ---------------------------------------------------------------------


def test_a_loaded_record_carries_the_digest_of_each_applicable_set_by_profile(tst: Path) -> None:
    """Oracle: test_guideline_staleness.py Staleness.test_a_loaded_record_carries_the_digest_of_each_applicable_set_by_profile."""
    path = put(tst / PROJECT_SETS, "generic", guideline("fdm.generic"))
    digests = current(tst).record_view().guideline_digests
    expected = {"fdm.generic@1": sha256(path)}
    assert digests["tst_printer"] == {"": expected, "mat_a": expected, "mat_b": expected, "petg": expected}


def test_checking_a_record_carries_the_same_digests(tst: Path) -> None:
    """Oracle: test_guideline_staleness.py Staleness.test_checking_a_record_carries_the_same_digests. The side
    `read_record` forms carries the digests the side of a loaded record carries."""
    put(tst / PROJECT_SETS, "generic", guideline("fdm.generic"))
    checked = current_read_side(tst, read_record(tst))
    assert isinstance(checked, Side)
    assert list(checked.record_view().guideline_digests["tst_printer"]["mat_a"]) == ["fdm.generic@1"]
    assert checked.record_view().guideline_digests == current(tst).record_view().guideline_digests


def test_a_record_normalized_without_a_project_directory_carries_no_digests(tst: Path) -> None:
    """Oracle: test_guideline_staleness.py Staleness.test_a_record_normalized_without_a_project_directory_carries_no_digests.
    An in-process side has no project folder, so it reads no guideline set."""
    put(tst / PROJECT_SETS, "generic", guideline("fdm.generic"))
    side = record_side(load_record(tst), current_geometry(tst))
    assert isinstance(side, Side)
    assert dict(side.record_view().guideline_digests) == {}


def test_editing_an_applicable_set_changes_the_source_fingerprint_and_no_other_domain(tst: Path) -> None:
    """Oracle: test_guideline_staleness.py Staleness.test_editing_an_applicable_set_changes_the_source_fingerprint_and_no_other_domain."""
    directory = tst / PROJECT_SETS
    put(directory, "generic", guideline("fdm.generic", 0.8))
    found = impact_of(tst, lambda: put(directory, "generic", guideline("fdm.generic", 0.9)))
    assert found.status == "impact"
    assert found.changed[PART_A] == ("source",)
    assert set(found.changed.values()) == {("source",)}


def test_editing_a_set_that_cannot_apply_leaves_the_fingerprints_alone(tst: Path) -> None:
    """Oracle: test_guideline_staleness.py Staleness.test_editing_a_set_that_cannot_apply_leaves_the_fingerprints_alone.
    No printer of the record has a 1.2 mm nozzle."""
    directory = tst / PROJECT_SETS
    put(directory, "generic", guideline("fdm.generic", 0.8))
    put(directory, "wide", guideline("fdm.nozzle.d1_2", 1.6, nozzle_diameter=nozzle(1.15, 1.25)))
    found = impact_of(
        tst,
        lambda: put(directory, "wide", guideline("fdm.nozzle.d1_2", 1.7, nozzle_diameter=nozzle(1.15, 1.25))),
    )
    assert (found.status, dict(found.changed)) == ("unchanged", {})
    side = current(tst)
    assert side.guidelines is not None and "fdm.nozzle.d1_2" in side.guidelines.sets


def test_a_project_set_that_shadows_a_shipped_set_changes_the_source_fingerprint(
    tst: Path, tmp_path: Path
) -> None:
    """Oracle: test_guideline_staleness.py Staleness.test_a_project_set_that_shadows_a_shipped_set_changes_the_source_fingerprint.
    The part's `source` folds in the shipped set before, and the project set alone once it shadows it."""
    shipped = put(tmp_path / "shipped", "generic", guideline("fdm.generic", 0.8, revision=1))
    before = current(tst, shipped.parent)
    project = put(tst / PROJECT_SETS, "generic", guideline("fdm.generic", 0.8, revision=2))
    after = current(tst, shipped.parent)
    assert guideline_sources(before, PART_A) == {"guideline:fdm.generic@1": sha256(shipped)}
    assert guideline_sources(after, PART_A) == {"guideline:fdm.generic@2": sha256(project)}
    assert compared(tst, before, after).changed[PART_A] == ("source",)


def test_removing_the_last_set_changes_the_source_fingerprint_back(tst: Path) -> None:
    """Oracle: test_guideline_staleness.py Staleness.test_removing_the_last_set_changes_the_source_fingerprint_back."""
    bare = current(tst)
    path = put(tst / PROJECT_SETS, "generic", guideline("fdm.generic"))
    assert compared(tst, bare, current(tst)).changed[PART_A] == ("source",)
    path.unlink()
    assert compared(tst, bare, current(tst)).status == "unchanged"


def test_a_refused_project_file_is_a_problem_of_the_loaded_record(tst: Path) -> None:
    """Oracle: test_guideline_staleness.py Staleness.test_a_refused_project_file_is_a_problem_of_the_loaded_record.
    The side keeps the loader's finding on the file, and the comparison is incomplete and proves no `source`
    change (FR-059, FR-070): it names the file with every part whose route names a capability profile."""
    directory = tst / PROJECT_SETS
    put(directory, "broken", guideline("fdm.generic"))
    before = current(tst)
    broken = guideline("fdm.generic", 0.9)
    broken["limits"][0]["bogus"] = 1
    put(directory, "broken", broken)
    after = current_read_side(tst, read_record(tst))
    assert isinstance(after, Side)
    path = f"{documents.GUIDELINES_DIR}/broken.yaml"
    assert [(found.code, found.path) for found in after.unread] == [("record.schema", path)]
    found = compared(tst, before, after)
    assert (found.status, dict(found.changed)) == ("incomplete", {})
    printed = tuple(sorted({"LMP-0001", "LMP-0004", *TST_PARTS}))
    assert found.incomplete == (UnreadInput(path, printed),)


def test_a_refused_guideline_that_meets_the_contract_gives_the_discovery_finding(tst: Path) -> None:
    """A set that meets the contract but whose nozzle interval is reversed is refused by discovery, not by the
    record read: the side gives that finding, and the comparison is incomplete (FR-059, FR-070)."""
    directory = tst / PROJECT_SETS
    before = current(tst)
    put(directory, "reversed", guideline("fdm.nozzle.reversed", nozzle_diameter=nozzle(0.6, 0.4)))
    after = current(tst)
    path = f"{documents.GUIDELINES_DIR}/reversed.yaml"
    assert [(found.code, found.path) for found in after.unread] == [(GUIDELINE_REFUSED, path)]
    found = compared(tst, before, after)
    assert (found.status, dict(found.changed), [unread.input for unread in found.incomplete]) == (
        "incomplete",
        {},
        [path],
    )


# --- test_guideline_staleness.py, Fingerprints ------------------------------------------------------------------


def nozzle_source(data: dict[str, Any]) -> dict[str, Any]:
    """The first source of tst_printer's nozzle diameter in capabilities.yaml."""
    (profile,) = [profile for profile in data["profiles"] if profile["id"] == "tst_printer"]
    return profile["parameters"]["nozzle_diameter"]["sources"][0]


def locate(root: Path, locator: str) -> None:
    document(
        root, "manufacturing/capabilities.yaml", lambda data: nozzle_source(data).update(locator=locator)
    )


def test_a_source_without_a_locator_fingerprints_as_it_did_before_the_field_existed(tst: Path) -> None:
    """Oracle: test_guideline_staleness.py Fingerprints.test_a_source_without_a_locator_fingerprints_as_it_did_before_the_field_existed.
    The `capability` fingerprint reads the source as the record states it, with no `locator` key added."""
    side = current(tst)
    values = projection(side, PART_A)
    (profile,) = values["capability"]["profiles"]
    assert profile["id"] == "tst_printer"
    assert "locator" not in profile["parameters"]["nozzle_diameter"]["sources"][0]
    assert side.fingerprints()[PART_A]["capability"] == fp.digest(values["capability"])


def test_a_source_locator_is_part_of_the_fingerprint_when_stated(tst: Path) -> None:
    """Oracle: test_guideline_staleness.py Fingerprints.test_a_source_locator_is_part_of_the_fingerprint_when_stated."""
    found = impact_of(tst, lambda: locate(tst, "table 2"))
    assert {pn: found.changed.get(pn) for pn in (PART_A, PART_O)} == {PART_A: ("capability",), PART_O: None}


def test_a_locator_with_a_value_changes_the_fingerprint(tst: Path) -> None:
    """Oracle: test_guideline_staleness.py Fingerprints.test_a_locator_with_a_value_changes_the_fingerprint."""
    locate(tst, "table 2")
    found = impact_of(tst, lambda: locate(tst, "table 3"))
    assert found.changed[PART_A] == ("capability",)


# --- test_guideline_staleness.py, PacketKeys --------------------------------------------------------------------


def test_discovery_refuses_the_second_of_two_ids_that_collide(tst: Path) -> None:
    """Oracle: test_guideline_staleness.py PacketKeys.test_discovery_refuses_the_second_of_two_ids_that_collide.
    fdm.a.b and fdm.a_b give one packet key, so the second id is refused at its file."""
    directory = tst / PROJECT_SETS
    put(directory, "a", guideline("fdm.a.b"))
    put(directory, "b", guideline("fdm.a_b"))
    side = current(tst)
    assert side.guidelines is not None
    assert sorted(side.guidelines.sets) == ["fdm.a.b"]
    path = f"{documents.GUIDELINES_DIR}/b.yaml"
    assert [refused.path for refused in side.guidelines.refused] == [path]
    assert [(found.code, found.path) for found in side.unread] == [(GUIDELINE_REFUSED, path)]
    assert "fdm.a_b has the packet key of another set" in side.unread[0].message


# --- test_guideline_material_staleness.py -----------------------------------------------------------------------


def stale_for_a(root: Path) -> set[str]:
    return stale(root, "pa", "fdm.material.pa", material_family=["pa"])


def test_editing_a_set_for_material_a_stales_a_part_of_a_and_leaves_one_of_b_fresh(tst: Path) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_editing_a_set_for_material_a_stales_a_part_of_a_and_leaves_one_of_b_fresh."""
    found = stale_for_a(tst)
    assert (PART_A in found, PART_B in found) == (True, False)


def test_a_part_with_no_material_goes_stale(tst: Path) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_a_part_with_no_material_goes_stale."""
    assert PART_N in stale_for_a(tst)


def test_a_part_with_a_material_missing_from_the_record_goes_stale(tst: Path) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_a_part_with_a_material_missing_from_the_record_goes_stale."""
    assert PART_U in stale_for_a(tst)


def test_a_part_naming_one_unknown_material_among_known_ones_takes_every_set_of_its_profile(
    tst: Path,
) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_a_part_naming_one_unknown_material_among_known_ones_takes_every_set_of_its_profile.
    PART_G is of B plus a material the record lacks, so the set for A counts too."""
    assert PART_G in stale_for_a(tst)


def test_a_part_of_b_with_a_component_of_unknown_material_goes_stale(tst: Path) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_a_part_of_b_with_a_component_of_unknown_material_goes_stale.
    The unknown component could be A."""
    assert PART_X in stale_for_a(tst)


def test_a_component_that_omits_its_material_inherits_the_part_s_and_stays_narrowed(tst: Path) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_a_component_that_omits_its_material_inherits_the_part_s_and_stays_narrowed.
    PART_I is of B alone: its component inherits B."""
    found = stale_for_a(tst)
    assert (PART_A in found, PART_I in found) == (True, False)


def test_a_part_of_b_with_a_component_of_a_goes_stale(tst: Path) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_a_part_of_b_with_a_component_of_a_goes_stale."""
    assert PART_B_WITH_A in stale_for_a(tst)


def test_a_part_with_the_main_material_key_absent_and_a_component_of_b_takes_the_whole_profile_and_goes_stale(
    tst: Path,
) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_a_part_with_the_main_material_key_absent_and_a_component_of_b_takes_the_whole_profile_and_goes_stale.
    The part contract of record_version 3 requires `intent.material_profile`, so a part without it is refused by
    the read: the comparison is incomplete and names the part's file, never fresh."""
    put(tst / PROJECT_SETS, "pa", guideline("fdm.material.pa", 0.8, material_family=["pa"]))
    before = current(tst)
    add_part(tst, PART_M, "mat_b", "tst_printer", component("body", "mat_b"))
    part(tst, PART_M, lambda data: data["intent"].pop("material_profile"))
    put(tst / PROJECT_SETS, "pa", guideline("fdm.material.pa", 0.9, material_family=["pa"]))
    after = current_read_side(tst, read_record(tst))
    assert isinstance(after, NoSide)
    found = compared(tst, before, after)
    assert found.status == "incomplete"
    assert f"{documents.PARTS_DIR}/{PART_M}/part.yaml" in [unread.input for unread in found.incomplete]


def test_a_not_applicable_main_material_is_decided_so_only_its_components_narrow_the_part(tst: Path) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_a_not_applicable_main_material_is_decided_so_only_its_components_narrow_the_part.
    PART_NB has no main material by declaration: its component of B alone decides, so an A-only edit leaves it
    fresh and a B-only edit stales it."""
    found = stale_for_a(tst)
    assert (PART_A in found, PART_NB in found) == (True, False)
    assert PART_NB in stale(tst, "pc", "fdm.material.pc", material_family=["pc"])


def test_a_set_that_applies_to_both_materials_stales_both(tst: Path) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_a_set_that_applies_to_both_materials_stales_both."""
    assert {PART_A, PART_B} <= stale(tst, "both", "fdm.material.both", material_family=["pa", "pc"])


def test_a_set_with_no_material_scope_stales_every_part_on_the_profile(tst: Path) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_a_set_with_no_material_scope_stales_every_part_on_the_profile."""
    assert stale(tst, "generic", "fdm.generic") == {
        PART_A,
        PART_B,
        PART_N,
        PART_U,
        PART_B_WITH_A,
        PART_O,
        PART_G,
        PART_X,
        PART_I,
        PART_NB,
    }


def test_a_set_for_a_material_the_record_lacks_stales_exactly_the_parts_of_unknown_or_missing_material(
    tst: Path,
) -> None:
    """FR-029: with every material profile of the record stating its family (pa, pc and petg), a set scoped to abs
    alone applies to none of them, yet an edit of it stales each part whose material is unknown or the record
    lacks, a component's included, and leaves the parts of known materials fresh."""
    document(
        tst,
        "manufacturing/materials.yaml",
        lambda data: data["profiles"][0].update(material_family=known("petg")),
    )
    assert stale(tst, "abs", "fdm.material.abs", material_family=["abs"]) == {PART_N, PART_U, PART_G, PART_X}


def test_an_edit_under_one_capability_profile_leaves_a_part_on_another_fresh(tst: Path) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_an_edit_under_one_capability_profile_leaves_a_part_on_another_fresh.
    PART_O is of material A too, but its 0.8 mm nozzle profile never resolves through the set."""
    found = stale(tst, "narrow", "fdm.nozzle.d0_4", nozzle_diameter=nozzle(0.35, 0.45))
    assert (PART_A in found, PART_O in found) == (True, False)


def test_the_record_digests_nest_profile_then_material_and_keep_an_empty_name_without_materials(
    tst: Path,
) -> None:
    """Oracle: test_guideline_material_staleness.py MaterialStaleness.test_the_record_digests_nest_profile_then_material_and_keep_an_empty_name_without_materials.
    The petg profile states no structured family, so the pa set may apply to it."""
    put(tst / PROJECT_SETS, "pa", guideline("fdm.material.pa", 0.8, material_family=["pa"]))
    put(tst / PROJECT_SETS, "generic", guideline("fdm.generic"))
    side = current(tst)
    digests = side.record_view().guideline_digests
    both = ["fdm.generic@1", "fdm.material.pa@1"]
    assert {name: sorted(refs) for name, refs in digests["tst_printer"].items()} == {
        "": both,
        "mat_a": both,
        "mat_b": ["fdm.generic@1"],
        "petg": both,
    }
    assert side.guidelines is not None
    bare = record_digests(replace(side.record_view(), materials={}), side.guidelines)
    assert {name: sorted(refs) for name, refs in bare["tst_printer"].items()} == {"": both}


# --- a sealed version's own copies ------------------------------------------------------------------------------


def test_a_sealed_version_reads_its_own_copies_so_only_an_edit_since_the_build_changes_source(
    tst: Path,
) -> None:
    """The earlier side of a sealed version folds in the guideline copies its snapshot holds, so a build with the
    same sets compares unchanged and an edit since the build changes `source` (FR-029)."""
    directory = tst / PROJECT_SETS
    put(directory, "pa", guideline("fdm.material.pa", 0.8, material_family=["pa"]))
    build(tst)
    assert since_v1(tst).status == "unchanged"
    put(directory, "pa", guideline("fdm.material.pa", 0.9, material_family=["pa"]))
    found = since_v1(tst)
    assert {pn for pn in TST_PARTS if pn in found.changed} == {
        PART_A,
        PART_N,
        PART_U,
        PART_B_WITH_A,
        PART_O,
        PART_G,
        PART_X,
    }
    assert found.changed[PART_A] == ("source",)


def test_a_sealed_copy_its_manifest_lists_and_the_snapshot_lost_is_unread_never_an_empty_folder(
    tst: Path,
) -> None:
    """A guideline copy the sealed version's manifest lists but its snapshot lacks did not read: with the set gone
    from the current record too, the comparison is incomplete and names the lost copy, never unchanged (FR-070). The
    seal re-hash finds it first, so no subject of the version is read (ADR-0026, amendment of 2026-12-16)."""
    put(tst / PROJECT_SETS, "pa", guideline("fdm.material.pa", 0.8, material_family=["pa"]))
    build(tst)
    (tst / PROJECT_SETS / "pa.yaml").unlink()
    lost = f"{SNAPSHOT}/{PROJECT_SETS.relative_to(documents.DESIGN)}/pa.yaml"
    (tst / lost).unlink()
    found = since_v1(tst)
    assert (found.status, dict(found.changed)) == ("incomplete", {})
    every = (
        *(f"IF-00{n}" for n in range(1, 6)),
        *(
            f"LMP-{n:04d}"
            for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 101, 102, 103, 104, 105, 106, 107, 108, 109, 111)
        ),
        *(f"REQ-00{n}" for n in range(1, 8)),
        "op:heat_set_base_bushing",
        "op:heat_set_head_bushing",
        "op:heat_set_socket_insert",
        "op:press_base_pin",
        "op:press_elbow_pin",
        "op:press_head_pin",
        "op:ring_base",
        "op:ring_elbow",
        "op:ring_head",
        "product",
    )
    assert found.incomplete == (UnreadInput(lost, every),)
