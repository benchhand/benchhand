# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The conflicts between the project profile and the record (spec 005, FR-009, FR-047, FR-082 and FR-083; SC-001).

Ported from the `Conflicts` cases of `reference/skills/cad-record/tests/test_flow_profile_gate.py`, through
`check_profile` on a copy of the lamp-arm record whose profile the recorder wrote at every default. Where the port
differs from the oracle, and why:

- The oracle's gate took the parsed documents and FEA case ids; here the check reads the record from disk, and an
  authored case is an entry of `design/analysis/cases/`. The oracle's
  `test_a_stack_up_case_shares_the_folder_but_is_not_an_fea_case` told the case types apart by `case.yaml`'s
  contents, and so does the check, by a bounded read of each case folder's `case.yaml`: a case whose `contributors`
  is a list, empty as the oracle's is or not, and that names no key but the stack-up format's is a stack-up case and
  conflicts with nothing, and whether or not an interface cites it is of no weight. A case that is ambiguous, or whose `case.yaml` doesn't read, stays a conflict
  and a read that fails is a named finding (bead bhn-48zhx); a `case.yaml` past a work bound is its one
  `record.work_limit`, and no conflict beside it (FR-083).
- A conflict is one `profile.conflict` per pair: it sits at the record value the profile conflicts with, by file and
  pointer, and its message names the profile field, so no two findings of the code share a location (FR-083). The
  oracle's `refuse` flag has no counterpart: every conflict is an error, and whether it blocks at a stage is spec
  001's (005-M10).
- The oracle's one print-in-place case for declining print-in-place or an unchecked overhang is two kinds here, at
  the joint and at its gap features.
- The oracle's safety case names `safety_off` for the service class and `regulated_off` for the rigor, which record
  version 3 keeps in design/policy.yaml; a record under both gives one finding per answer that names both.
- `a list the record holds as something else counts as empty and never crashes`: record version 3 reads every
  document against its contract first, so such a list is that file's named read finding, and no conflict.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents, formats, store
from benchhand_core.record.errors import WorkLimit
from benchhand_core.record.finding import Finding
from benchhand_core.record.profile import cases
from benchhand_core.record.profile.cases import CASES_DIR as CASES
from benchhand_core.record.profile.cases import PROFILE_CASE_LIMIT
from benchhand_core.record.profile.check import check_profile

from .conftest import _recorded, approve_answers


@pytest.fixture(scope="module")
def recorded_printing(tmp_path_factory: pytest.TempPathFactory, migrated_trees: dict[str, Path]) -> Path:
    """The lamp-arm record with its profile recorded at every default, built once; each test takes a copy."""
    root = tmp_path_factory.mktemp("recorded") / "lamp-arm"
    shutil.copytree(migrated_trees["lamp-arm"], root / "design")
    return _recorded(root)


@pytest.fixture
def printing(recorded_printing: Path, tmp_path: Path) -> Path:
    root = tmp_path / "lamp-arm"
    shutil.copytree(recorded_printing, root)
    return root


CONFLICT = "profile.conflict"
PRODUCT = documents.PRODUCT.path
FEA = "/flow/profile/fea/enabled"
FDM = "/flow/profile/processes/fdm"
REQUIREMENTS = documents.REQUIREMENTS.path
INTERFACES = documents.INTERFACES.path
SECRET = "sk-live-4eC39HqLyjWDarjtT1zdp7dc"
JOINT = {
    "joint": "hinge",
    "print_pose": {"J-001": 0},
    "gap_features": [[{"PN": "LMP-0001", "feature": "knuckle"}, {"PN": "LMP-0004", "feature": "pin"}]],
    "break_free": {"method": "flex by hand"},
}
KNOWN = {
    "status": "known",
    "sources": [{"kind": "user", "reference": "TST statement", "origin": "TST user"}],
    "basis": "user_declared",
}


def edit(root: Path, path: str, change: Callable[[Any], None]) -> None:
    file = root / path
    data = yaml.safe_load(file.read_text(encoding="utf-8")) if file.exists() else {}
    change(data)
    file.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    approve_answers(root)


def answer(root: Path, **answers: Any) -> None:
    """Answer the profile fields `answers` (their paths below flow.profile, `/` written `__`) as the user."""

    def change(product: Any) -> None:
        profile = product["flow"]["profile"]
        for name, value in answers.items():
            *folders, last = name.split("__")
            node = profile
            for folder in folders:
                node = node[folder]
            node[last] = value
            profile["asked"]["/".join([*folders, last])] = "user"

    edit(root, documents.PRODUCT.path, change)


def offer_print_in_place(root: Path, xy: Any = "calibrated", z: Any = "calibrated") -> None:
    answer(root, processes__fdm__print_in_place=True)
    answer(root, processes__fdm__pip_clearance_mm__xy=xy, processes__fdm__pip_clearance_mm__z=z)


def other(finding: Finding) -> str:
    """The location a conflict names beside its own."""
    return finding.message.rsplit("it conflicts with ", 1)[1]


def found(root: Path) -> list[tuple[str, str | None, str | None, str | None, str]]:
    """Each finding of the check, which must all be conflicts at distinct locations: its kind, its path, its
    pointer, its subject, the other location."""
    findings = check_profile(root)
    assert {item.code for item in findings} <= {CONFLICT}
    assert len({(item.path, item.pointer) for item in findings}) == len(findings)
    return [
        (item.message.split(":", 1)[0], item.path, item.pointer, item.subject, other(item))
        for item in findings
    ]


FEA_CASE = "step: bracket.step\nloads: []\n"
"""The oracle's authored FEA case (`reference/skills/cad-record/tests/test_validate.py:1016`)."""
STACK_CASE = "contributors: []\n"
"""The oracle's stack-up case (`reference/skills/cad-record/tests/test_validate.py:1022`)."""


def author_case(root: Path, name: str, text: str = FEA_CASE) -> None:
    """An authored analysis case, as migrate copies the prototype's `hw/analysis/cases/<ID>/case.yaml`."""
    folder = root / CASES / name
    folder.mkdir(parents=True)
    (folder / "case.yaml").write_text(text, encoding="utf-8")


def add_joint(interfaces: Any, index: int = 0) -> None:
    interfaces["interfaces"][index]["functional"]["print_in_place"] = [JOINT]


def verified_by_fea(requirements: Any) -> None:
    requirements["requirements"][0]["verification"]["step"] = "fea"


def test_a_profile_recorded_at_every_default_conflicts_with_nothing_in_the_record(printing: Path) -> None:
    assert check_profile(printing) == []


def test_a_product_without_a_profile_conflicts_with_nothing(lamp_arm: Path) -> None:
    edit(lamp_arm, REQUIREMENTS, verified_by_fea)
    edit(lamp_arm, documents.PRODUCT.path, lambda product: product["flow"].pop("profile"))
    assert [finding.code for finding in check_profile(lamp_arm)] == ["profile.missing"]


def test_fea_off_conflicts_with_a_requirement_that_fea_verifies(printing: Path) -> None:
    answer(printing, fea={"enabled": False})
    assert check_profile(printing) == []
    edit(printing, REQUIREMENTS, verified_by_fea)
    assert found(printing) == [
        ("fea_off", REQUIREMENTS, "/requirements/0/verification/step", "REQ-001", f"{PRODUCT} at {FEA}")
    ]


def test_fea_off_conflicts_with_an_authored_fea_case(printing: Path) -> None:
    author_case(printing, "bracket_load")
    assert check_profile(printing) == []
    answer(printing, fea={"enabled": False})
    case = f"{CASES}/bracket_load"
    assert found(printing) == [("fea_off", case, None, "bracket_load", f"{PRODUCT} at {FEA}")]


def test_fea_off_conflicts_with_each_fea_case_and_requirement_at_its_own_location(printing: Path) -> None:
    for name in ("bracket_load", "arm_tip"):
        author_case(printing, name)
    edit(printing, REQUIREMENTS, verified_by_fea)
    answer(printing, fea={"enabled": False})
    assert [(kind, path, at) for kind, path, at, _subject, _other in found(printing)] == [
        ("fea_off", REQUIREMENTS, "/requirements/0/verification/step"),
        ("fea_off", f"{CASES}/arm_tip", None),
        ("fea_off", f"{CASES}/bracket_load", None),
    ]


def test_a_stack_up_case_shares_the_folder_but_is_not_an_fea_case(printing: Path) -> None:
    author_case(printing, "arm_stack", STACK_CASE)
    answer(printing, fea={"enabled": False})
    assert check_profile(printing) == []


def test_a_case_an_interface_cites_as_its_stack_up_case_still_conflicts_and_os_junk_is_no_case(
    printing: Path,
) -> None:
    author_case(printing, "bracket_load", FEA_CASE)
    author_case(printing, "arm_stack", STACK_CASE)
    (printing / CASES / ".DS_Store").write_bytes(b"")

    def stacked(interfaces: Any) -> None:
        interfaces["interfaces"][0]["functional"]["variation"] = {
            "stack_case": "bracket_load",  # a stale or mistaken citation of the FEA case
            "contributors": ["manufacture"],
            "method": "worst_case",
        }

    edit(printing, INTERFACES, stacked)
    answer(printing, fea={"enabled": False})
    assert [(path, subject) for _kind, path, _at, subject, _other in found(printing)] == [
        (f"{CASES}/bracket_load", "bracket_load"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "contributors: []\nstep: bracket.step\n",  # both kinds of key
        "contributors: []\nloads: []\n",
        "name: unknown\n",  # neither
        "contributors: []\nnotes: draft\n",  # a key of neither format beside the contributors
        "{}\n",
        "- contributors\n",  # not a mapping
        "",
    ],
)
def test_a_case_that_is_not_plainly_a_stack_up_case_conflicts(printing: Path, text: str) -> None:
    author_case(printing, "arm_stack", text)
    answer(printing, fea={"enabled": False})
    assert found(printing) == [("fea_off", f"{CASES}/arm_stack", None, "arm_stack", f"{PRODUCT} at {FEA}")]


@pytest.mark.parametrize(
    "text",
    [
        "contributors:\n",  # null
        "contributors: {H: {tol: 0.08}}\n",  # a mapping
        "contributors: H\n",
        "contributors: 3\n",
        "contributors:\nfixed_faces: {indices: [1]}\nmesh_size: 5\n",  # the review's unfinished FEA draft
    ],
)
def test_a_case_whose_contributors_are_no_list_conflicts(printing: Path, text: str) -> None:
    author_case(printing, "arm_stack", text)
    answer(printing, fea={"enabled": False})
    assert found(printing) == [("fea_off", f"{CASES}/arm_stack", None, "arm_stack", f"{PRODUCT} at {FEA}")]


MIXED_FEA_FIELDS = [
    "fixed_faces: {indices: [1]}\n",
    "mesh_size: 5\n",
    "material: {E: 69000, nu: 0.33, density: 2700, yield: 276}\n",
    "part: LMP-0001\n",
    'occurrence: "@arm"\n',
    "solid_index: 2\n",
    "pose: {J-001: 17}\n",
    "timeout_seconds: 60\n",
]


@pytest.mark.parametrize("contributors", ["contributors: []\n", "contributors: [{id: H, tol: 0.08}]\n"])
def test_a_draft_that_mixes_stack_up_contributors_with_an_fea_field_conflicts(
    printing: Path, contributors: str
) -> None:
    names = [f"arm_stack_{index}" for index in range(len(MIXED_FEA_FIELDS))]
    for name, fea in zip(names, MIXED_FEA_FIELDS, strict=True):
        author_case(printing, name, contributors + fea)
    answer(printing, fea={"enabled": False})
    assert found(printing) == [
        ("fea_off", f"{CASES}/{name}", None, name, f"{PRODUCT} at {FEA}") for name in names
    ]


ORACLE = Path(__file__).parents[5] / "reference/skills"
FEA_SCHEMA = ORACLE / "cad-record/schemas/fea-case.schema.json"


def _properties(schema: Path) -> set[str]:
    return set(json.loads(schema.read_text(encoding="utf-8"))["properties"])


ORACLE_FEA_KEYS = sorted(_properties(FEA_SCHEMA) - {"contributors"})


def test_the_fea_keys_are_the_oracle_fea_schema_properties() -> None:
    assert cases.FEA_KEYS == set(ORACLE_FEA_KEYS)


@pytest.mark.parametrize("key", ORACLE_FEA_KEYS)
def test_each_fea_key_beside_an_empty_contributor_list_conflicts(printing: Path, key: str) -> None:
    author_case(printing, "arm_stack", f"contributors: []\n{key}: 1\n")
    answer(printing, fea={"enabled": False})
    assert found(printing) == [("fea_off", f"{CASES}/arm_stack", None, "arm_stack", f"{PRODUCT} at {FEA}")]


STACK_UP_FIXTURE = Path(__file__).parents[5] / "reference/skills/cad-fits/tests/fixtures/closing_gap.yaml"
"""The oracle's stack-up file, with every top-level field of the stack-up format."""


@pytest.mark.parametrize(
    "text",
    [
        STACK_CASE,
        "intent_version: 2\nid: STK-001\ntitle: draft\nunits: mm\nrequirements: [REQ-001]\ncontributors: []\n",
        STACK_UP_FIXTURE.read_text(encoding="utf-8"),
        "contributors: []\nstatistics: rss\nclearance: {min: 0.1}\n",
    ],
    ids=["oracle draft", "empty-list draft", "oracle stack", "statistics and clearance"],
)
def test_a_stack_up_case_with_a_contributor_list_empty_or_not_is_no_fea_case(
    printing: Path, text: str
) -> None:
    author_case(printing, "arm_stack", text)
    answer(printing, fea={"enabled": False})
    assert check_profile(printing) == []


def test_a_commit_between_the_requirements_read_and_the_case_read_is_read_again(
    printing: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before: an FEA case and no requirement FEA verifies. One transaction replaces the case with a stack-up case
    and makes a requirement FEA-verified, and lands after the requirements are read and before the case is: the
    check reads both again, so the requirement conflicts, as it does in the committed state."""
    author_case(printing, "arm_stack", FEA_CASE)
    answer(printing, fea={"enabled": False})
    requirements = yaml.safe_load((printing / REQUIREMENTS).read_text(encoding="utf-8"))
    verified_by_fea(requirements)
    committed: list[bool] = []

    def commit_then_read(root: Path, path: str) -> Any:
        if not committed:
            committed.append(True)
            with store.RecordTransaction(root) as transaction:
                transaction.write(f"{CASES}/arm_stack/case.yaml", STACK_CASE)
                transaction.write(REQUIREMENTS, yaml.safe_dump(requirements, sort_keys=False))
        return store.read_yaml(root, path)

    monkeypatch.setattr(cases, "read_yaml", commit_then_read)
    assert found(printing) == [
        ("fea_off", REQUIREMENTS, "/requirements/0/verification/step", "REQ-001", f"{PRODUCT} at {FEA}")
    ]
    assert committed == [True]


@pytest.mark.parametrize("text", ["contributors: [unclosed\n", "\ufffe: [\n"])
def test_a_case_yaml_that_does_not_read_is_a_named_finding_and_a_conflict(printing: Path, text: str) -> None:
    author_case(printing, "arm_stack", text)
    answer(printing, fea={"enabled": False})
    assert [(item.code, item.path) for item in check_profile(printing)] == [
        ("record.unreadable", f"{CASES}/arm_stack/case.yaml"),
        (CONFLICT, f"{CASES}/arm_stack"),
    ]


SMALL_DEPTH = 3
SMALL_ALIASES = 4
SMALL_BYTES = 128


SMALL_BYTE_LIMIT = WorkLimit("record.text_bytes", SMALL_BYTES, "bytes")


def _nested(levels: int) -> str:
    """A mapping holding `levels` nested lists: `levels + 1` levels of nesting."""
    return "deep: " + "[" * levels + "]" * levels + "\n"


def _aliased(uses: int) -> str:
    return "a: &a [x]\nb: [" + ", ".join(["*a"] * uses) + "]\n"


@pytest.fixture
def small_bounds_for_case_yaml(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lower the depth, alias and byte bounds for the read of a `case.yaml` only, so the valid record still reads."""

    def read_case_yaml(root: Path, path: str) -> Any:
        with monkeypatch.context() as scope:
            scope.setattr(formats, "MAX_YAML_DEPTH", SMALL_DEPTH)
            scope.setattr(formats, "MAX_YAML_ALIASES", SMALL_ALIASES)
            scope.setattr(store, "MAX_DOCUMENT_DEPTH", WorkLimit("record.yaml_depth", SMALL_DEPTH, "levels"))
            scope.setattr(store, "YAML_ALIASES", WorkLimit("record.yaml_aliases", SMALL_ALIASES, "aliases"))
            scope.setattr(store, "MAX_DOCUMENT_BYTES", SMALL_BYTE_LIMIT)
            return store.read_yaml(root, path)

    monkeypatch.setattr(cases, "read_yaml", read_case_yaml)


@pytest.mark.parametrize(
    ("past", "bound"),
    [(_nested(SMALL_DEPTH), "record.yaml_depth"), (_aliased(SMALL_ALIASES + 1), "record.yaml_aliases")],
    ids=["depth", "aliases"],
)
@pytest.mark.usefixtures("small_bounds_for_case_yaml")
def test_a_case_yaml_past_a_parse_bound_is_its_one_work_limit_and_no_conflict(
    printing: Path, past: str, bound: str
) -> None:
    author_case(printing, "arm_stack", past)
    answer(printing, fea={"enabled": False})
    assert [
        (item.code, item.severity.value, item.path, item.subject) for item in check_profile(printing)
    ] == [("record.work_limit", "error", f"{CASES}/arm_stack/case.yaml", bound)]


@pytest.mark.usefixtures("small_bounds_for_case_yaml")
@pytest.mark.parametrize(
    "within", [_nested(SMALL_DEPTH - 1), _aliased(SMALL_ALIASES)], ids=["depth", "aliases"]
)
def test_a_case_yaml_within_the_parse_bounds_is_read_as_a_case(printing: Path, within: str) -> None:
    author_case(printing, "arm_stack", within)
    answer(printing, fea={"enabled": False})
    assert found(printing) == [("fea_off", f"{CASES}/arm_stack", None, "arm_stack", f"{PRODUCT} at {FEA}")]


def test_a_case_folder_with_no_case_yaml_is_a_named_finding_and_a_conflict(printing: Path) -> None:
    (printing / CASES / "arm_stack").mkdir(parents=True)
    answer(printing, fea={"enabled": False})
    assert [(item.code, item.path) for item in check_profile(printing)] == [
        ("record.missing", f"{CASES}/arm_stack/case.yaml"),
        (CONFLICT, f"{CASES}/arm_stack"),
    ]


@pytest.mark.usefixtures("small_bounds_for_case_yaml")
def test_a_case_yaml_past_the_byte_cap_is_refused_unread_as_its_one_finding(printing: Path) -> None:
    author_case(printing, "arm_stack", STACK_CASE + "#" * (SMALL_BYTES - len(STACK_CASE) + 1))
    answer(printing, fea={"enabled": False})
    assert [
        (item.code, item.severity.value, item.path, item.subject) for item in check_profile(printing)
    ] == [("record.work_limit", "error", f"{CASES}/arm_stack/case.yaml", SMALL_BYTE_LIMIT.name)]


@pytest.mark.usefixtures("small_bounds_for_case_yaml")
def test_a_case_yaml_at_the_byte_cap_is_read(printing: Path) -> None:
    author_case(printing, "arm_stack", STACK_CASE + "#" * (SMALL_BYTES - len(STACK_CASE)))
    answer(printing, fea={"enabled": False})
    assert check_profile(printing) == []


def test_a_case_yaml_is_read_only_while_fea_is_off(printing: Path) -> None:
    author_case(printing, "arm_stack", "contributors: [unclosed\n")
    assert check_profile(printing) == []


def test_entries_that_are_no_case_folder_with_a_case_id_conflict_once_at_the_case_folder(
    printing: Path,
) -> None:
    author_case(printing, f"Bracket {SECRET}")
    (printing / CASES / "notes.md").write_text(SECRET, encoding="utf-8")
    (printing / CASES / "customer-codename").write_text("", encoding="utf-8")
    author_case(printing, "linked_target")
    (printing / CASES / "customer-linked").symlink_to("linked_target", target_is_directory=True)
    answer(printing, fea={"enabled": False})
    assert found(printing) == [
        ("fea_off", CASES, None, None, f"{PRODUCT} at {FEA}"),
        ("fea_off", f"{CASES}/linked_target", None, "linked_target", f"{PRODUCT} at {FEA}"),
    ]
    serialized = json.dumps([finding.model_dump(mode="json") for finding in check_profile(printing)])
    for hidden in (SECRET, "customer-codename", "customer-linked"):
        assert hidden not in serialized


def test_a_case_folder_that_cant_be_listed_is_a_named_finding_while_fea_is_off(printing: Path) -> None:
    (printing / CASES).parent.mkdir(parents=True)
    (printing / CASES).write_text("", encoding="utf-8")
    assert check_profile(printing) == []
    answer(printing, fea={"enabled": False})
    assert [(finding.code, finding.path) for finding in check_profile(printing)] == [
        ("record.unreadable", CASES)
    ]


@pytest.mark.parametrize("link", [CASES, str(Path(CASES).parent)])
def test_a_present_link_to_a_missing_case_folder_is_a_named_finding_while_fea_is_off(
    printing: Path, link: str
) -> None:
    (printing / link).parent.mkdir(parents=True, exist_ok=True)
    (printing / link).symlink_to(printing / "design" / "moved", target_is_directory=True)
    assert check_profile(printing) == []
    answer(printing, fea={"enabled": False})
    assert [(finding.code, finding.path) for finding in check_profile(printing)] == [
        ("record.unreadable", CASES)
    ]


def test_a_case_folder_that_resolves_outside_the_project_is_refused(printing: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    (outside / "bracket_load").mkdir(parents=True)
    (printing / CASES).parent.mkdir(parents=True)
    (printing / CASES).symlink_to(outside, target_is_directory=True)
    answer(printing, fea={"enabled": False})
    assert [(finding.code, finding.path) for finding in check_profile(printing)] == [
        ("record.path_refused", CASES)
    ]


@pytest.fixture
def small_entry_bound(monkeypatch: pytest.MonkeyPatch) -> WorkLimit:
    limit = WorkLimit(PROFILE_CASE_LIMIT.name, 2, PROFILE_CASE_LIMIT.counted)
    monkeypatch.setattr(cases, "PROFILE_CASE_LIMIT", limit)
    return limit


def _entries(root: Path, count: int, prefix: str) -> None:
    (root / CASES).mkdir(parents=True)
    for index in range(count):
        (root / CASES / f"{prefix}{index}").write_bytes(b"")


def test_a_case_folder_at_its_entry_bound_is_listed(printing: Path, small_entry_bound: WorkLimit) -> None:
    _entries(printing, small_entry_bound.value, "case_")
    answer(printing, fea={"enabled": False})
    assert found(printing) == [("fea_off", CASES, None, None, f"{PRODUCT} at {FEA}")]


def test_a_case_folder_past_its_entry_bound_gives_one_refusal_and_no_conflict(
    printing: Path, small_entry_bound: WorkLimit
) -> None:
    _entries(printing, small_entry_bound.value + 1, "case_")
    answer(printing, fea={"enabled": False})
    findings = check_profile(printing)
    assert [(finding.code, finding.path, finding.subject) for finding in findings] == [
        ("record.work_limit", CASES, PROFILE_CASE_LIMIT.name)
    ]


def test_junk_entries_count_against_the_entry_bound(printing: Path, small_entry_bound: WorkLimit) -> None:
    _entries(printing, small_entry_bound.value + 1, "._case_")
    answer(printing, fea={"enabled": False})
    assert [(finding.code, finding.path) for finding in check_profile(printing)] == [
        ("record.work_limit", CASES)
    ]


def test_stack_up_off_conflicts_with_a_critical_interface(printing: Path) -> None:
    answer(printing, stack_up="off")
    assert check_profile(printing) == []

    def critical(interfaces: Any) -> None:
        interfaces["interfaces"][1]["functional"]["critical"] = {**KNOWN, "value": True}

    edit(printing, INTERFACES, critical)
    assert found(printing) == [
        (
            "stack_up_off",
            INTERFACES,
            "/interfaces/1/functional/critical",
            "IF-002",
            f"{PRODUCT} at /flow/profile/stack_up",
        )
    ]


@pytest.mark.parametrize("critique", ["light", "off"])
def test_fea_on_conflicts_with_a_light_or_no_critique(printing: Path, critique: str) -> None:
    answer(printing, critique=critique)
    assert found(printing) == [
        ("fea_without_critique", PRODUCT, FEA, None, f"{PRODUCT} at /flow/profile/critique")
    ]


def test_fea_off_with_a_light_critique_is_no_fea_without_critique(printing: Path) -> None:
    answer(printing, fea={"enabled": False}, critique="light")
    assert check_profile(printing) == []


def test_support_free_printing_conflicts_with_a_part_that_plans_supports(printing: Path) -> None:
    answer(printing, processes__fdm__supports="free")
    assert check_profile(printing) == []
    part = documents.part("LMP-0001").path

    def supported(document: Any) -> None:
        document["intent"]["route"][0]["supports"] = {
            "strategy": "reachable_noncritical",
            "contact_regions": [{"feature": "underside"}],
            "removal": {"tools": ["flush cutter"], "access": "from below"},
        }

    edit(printing, part, supported)
    assert found(printing) == [
        (
            "supports_free",
            part,
            "/intent/route/0/supports/strategy",
            "LMP-0001",
            f"{PRODUCT} at {FDM}/supports",
        )
    ]


def test_a_print_in_place_joint_conflicts_with_declining_print_in_place(printing: Path) -> None:
    edit(printing, INTERFACES, add_joint)
    assert found(printing) == [
        (
            "pip_not_offered",
            INTERFACES,
            "/interfaces/0/functional/print_in_place/0",
            "IF-001",
            f"{PRODUCT} at {FDM}/print_in_place",
        )
    ]
    offer_print_in_place(printing)
    assert check_profile(printing) == []


def test_a_print_in_place_joint_conflicts_with_an_unchecked_overhang(printing: Path) -> None:
    edit(printing, INTERFACES, add_joint)
    offer_print_in_place(printing)
    answer(printing, processes__fdm__overhang_deg="off")
    assert found(printing) == [
        (
            "pip_overhang_unchecked",
            INTERFACES,
            "/interfaces/0/functional/print_in_place/0/gap_features",
            "IF-001",
            f"{PRODUCT} at {FDM}/overhang_deg",
        )
    ]


def test_a_declined_joint_with_an_unchecked_overhang_gives_two_conflicts_at_two_locations(
    printing: Path,
) -> None:
    edit(printing, INTERFACES, add_joint)
    answer(printing, processes__fdm__overhang_deg="off")
    joint = "/interfaces/0/functional/print_in_place/0"
    assert [(kind, at) for kind, _path, at, _subject, _other in found(printing)] == [
        ("pip_not_offered", joint),
        ("pip_overhang_unchecked", f"{joint}/gap_features"),
    ]


def add_clearance_joint(interfaces: Any) -> None:
    hinge = {
        **interfaces["interfaces"][0],
        "id": "IF-006",
        "type": "clearance",
        "pair": ["LMP-0001", "LMP-0004"],
        "min_clearance_mm": 0.2,
    }
    hinge["functional"] = {**hinge["functional"], "print_in_place": [JOINT]}
    interfaces["interfaces"].append(hinge)


def test_a_print_in_place_joint_conflicts_with_a_required_play_tighter_than_the_clearance(
    printing: Path,
) -> None:
    edit(printing, INTERFACES, add_clearance_joint)
    offer_print_in_place(printing, xy=0.2)
    assert check_profile(printing) == []
    offer_print_in_place(printing, xy=0.2, z=0.3)
    findings = found(printing)
    assert findings == [
        (
            "pip_play_too_tight",
            INTERFACES,
            "/interfaces/5/min_clearance_mm",
            "IF-006",
            f"{PRODUCT} at {FDM}/pip_clearance_mm/z",
        )
    ]
    assert (
        "z of 0.3 mm is wider than an interface's required clearance of 0.2 mm"
        in check_profile(printing)[0].message
    )


def test_two_print_in_place_clearances_wider_than_the_play_give_one_conflict_naming_both(
    printing: Path,
) -> None:
    edit(printing, INTERFACES, add_clearance_joint)
    offer_print_in_place(printing, xy=0.3, z=0.4)
    (finding,) = check_profile(printing)
    assert (finding.code, finding.path, finding.pointer) == (
        CONFLICT,
        INTERFACES,
        "/interfaces/5/min_clearance_mm",
    )
    assert "xy of 0.3 mm and z of 0.4 mm are wider than an interface's required clearance" in finding.message
    assert (
        other(finding) == f"{PRODUCT} at {FDM}/pip_clearance_mm/xy and {PRODUCT} at {FDM}/pip_clearance_mm/z"
    )


def safety_critical(product: Any) -> None:
    product["use_case"]["service_class"] = {**KNOWN, "value": "safety_critical"}


SERVICE = f"{PRODUCT} at /use_case/service_class/value"
RIGOR = f"{documents.POLICY.path} at /rigor"


def regulated(root: Path) -> None:
    edit(root, documents.POLICY.path, lambda policy: policy.update(policy_version=1, rigor="regulated"))


def test_a_safety_critical_service_class_conflicts_with_an_off_answer(printing: Path) -> None:
    edit(printing, PRODUCT, safety_critical)
    assert check_profile(printing) == []
    answer(printing, processes__fdm__warp="off")
    assert found(printing) == [("safety_off", PRODUCT, f"{FDM}/warp", None, SERVICE)]


def test_a_safety_critical_service_class_conflicts_with_every_off_and_light_answer(printing: Path) -> None:
    edit(printing, PRODUCT, safety_critical)
    edit(printing, REQUIREMENTS, verified_by_fea)
    answer(printing, fea={"enabled": False}, critique="light", processes__fdm__warp="off")
    assert found(printing) == [
        ("fea_off", REQUIREMENTS, "/requirements/0/verification/step", "REQ-001", f"{PRODUCT} at {FEA}"),
        ("safety_off", PRODUCT, FEA, None, SERVICE),
        ("safety_off", PRODUCT, "/flow/profile/critique", None, SERVICE),
        ("safety_off", PRODUCT, f"{FDM}/warp", None, SERVICE),
    ]


def test_a_safety_critical_light_critique_and_fea_without_critique_sit_at_two_locations(
    printing: Path,
) -> None:
    edit(printing, PRODUCT, safety_critical)
    answer(printing, critique="light")
    assert [(kind, at) for kind, _path, at, _subject, _other in found(printing)] == [
        ("fea_without_critique", FEA),
        ("safety_off", "/flow/profile/critique"),
    ]


def test_regulated_rigor_conflicts_with_an_off_answer(printing: Path) -> None:
    answer(printing, stack_up="off")
    assert check_profile(printing) == []
    regulated(printing)
    assert found(printing) == [("regulated_off", PRODUCT, "/flow/profile/stack_up", None, RIGOR)]


def test_an_off_answer_under_both_safety_and_regulated_rigor_gives_one_conflict_naming_both(
    printing: Path,
) -> None:
    edit(printing, PRODUCT, safety_critical)
    regulated(printing)
    answer(printing, stack_up="off")
    assert found(printing) == [
        ("safety_off and regulated_off", PRODUCT, "/flow/profile/stack_up", None, f"{SERVICE} and {RIGOR}")
    ]


def test_a_list_the_record_holds_as_something_else_is_a_named_finding_and_no_conflict(printing: Path) -> None:
    answer(printing, fea={"enabled": False}, stack_up="off")
    edit(printing, REQUIREMENTS, lambda requirements: requirements.update(requirements=7))
    edit(printing, INTERFACES, lambda interfaces: interfaces.update(interfaces="x"))
    findings = check_profile(printing)
    assert {finding.path for finding in findings} == {REQUIREMENTS, INTERFACES}
    assert CONFLICT not in {finding.code for finding in findings}


def test_a_secret_in_a_requirement_the_check_names_appears_in_no_finding(printing: Path) -> None:
    def seeded(requirements: Any) -> None:
        verified_by_fea(requirements)
        requirement = requirements["requirements"][0]
        requirement["text"] = f"Holds the lamp; token {SECRET}"
        requirement["rationale"] = SECRET
        requirement["verification"]["criteria"] = SECRET

    edit(printing, REQUIREMENTS, seeded)
    answer(printing, fea={"enabled": False})
    findings = check_profile(printing)
    assert [(finding.code, finding.subject) for finding in findings] == [(CONFLICT, "REQ-001")]
    assert SECRET not in json.dumps([finding.model_dump(mode="json") for finding in findings])
