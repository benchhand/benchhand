# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The whole-change check of spec 005 against the pre-change base (bhn-qmve; FR-043, FR-044, FR-060; SC-009).

The base is the last main commit before spec 005's first contract change (`common/quantity`) merged. The test
checks out nothing: it reads the pre-change examples, conformance fixtures and record documents from `git show`
and validates each against the current schemas.

Scope (lead ruling 2026-12-19, standing rule: breaking contract changes are allowed until the major version):

- Every record fixture from before the change still validates, so the list of FR-060 cases (a listed unit of the
  wrong dimension, which gives exactly one `record.unit_dimension_mismatch`) is empty. A negative control shows
  that such a case would be caught.
- The breaking-change check runs over the contracts spec 005 changed. A break that the check reports in another
  spec's change is out of scope and listed in `OTHER_SPEC_BREAKS`; any other report fails.
- Other specs also bumped spec 005's contracts (research R17), so a changed contract is *at least* one minor above
  the base, and the 2.0.0 majors that FR-044 names are majors. Each changed contract has valid examples and generated
  conformance fixtures.
"""

from __future__ import annotations

import copy
import json
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import violations
from benchhand_core.record.errors import RecordSchemaError
from contracts_gen.breaking import check_against

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE = "50ac97cc"
"""The parent of `1a66e2b4`, spec 005's first contract commit (`feat(contracts): common/quantity`)."""

PACKAGE = "packages/benchhand-contracts/src/benchhand_contracts"
CONTRACTS_URL = "https://benchhand.dev/contracts/"
BASE_CONTRACTS_URL = "https://benchhand.github.io/benchhand/contracts/"
"""The `$id` prefix at `BASE`, until 2026-12-21 (ADR-0017, amendment of 2026-12-21): a base fixture's `schema_id`
names the same contract below `CONTRACTS_URL`."""
LAMP_ARM = "reference/examples/lamp-arm/hw"

SPEC_005_CONTRACTS = (
    "common/quantity",
    "record/annotations",
    "record/common",
    "record/part",
    "record/product",
    "record/decision",
    "record/manufacturing-capabilities",
    "record/assembly",
    "record/interfaces",
    "record/manufacturing-guideline",
    "record/manufacturing-materials",
    "record/manufacturing-selection",
    "record/requirements",
    "provider/manifest",
)
"""Every contract on main that spec 005's plan lists as new or changed (plan.md, Contracts). `project/profile` is
Phase 3 (B11) and isn't on main yet, so it isn't here."""

MAJOR_EXCEPTIONS = ("record/manufacturing-capabilities", "record/decision", "record/part")
"""The 2.0.0 majors of FR-044."""

OTHER_SPEC_BREAKS = {"record/assembly": "/$defs/assembly_operation/"}
"""The breaking-check reports below `contracts/` that belong to another spec, by contract and pointer prefix.
`git log 50ac97cc..HEAD -- <schema>` and `git log -S` attribute every report on `record/assembly` to spec 006's step
kinds and roles (`f21bc16d` B1, `9f08e0ec` B4: the new `allOf` conditionals of `assembly_operation`). Spec 005's
commit on the file (`185dd550`) adds `x-dimension` annotations and the version only."""

REMOVED = ("record/manufacturing-check-result", "record/evidence-assessment")
"""The pre-change record contracts that a later change removed, each with its history archived under
docs/contract/versions/ (M5.7h, beads bhn-dvcjf.7 and bhn-p1tp1). Nothing validates against them any more, so their
examples and fixtures are left out."""

LAMP_ARM_MIGRATED = {
    "product": {"/record_version", "/flow/profile"},
    "interfaces": {f"/interfaces/{n}/limits/heat_set/0" for n in (0, 2, 4)},
}
"""The two prototype-layout documents of the lamp arm that `migrate` rewrites (the `record-version`, `human-approval`
and `heat-set-keys` steps, older than spec 005): they may fail at these pointers and nowhere else."""


def _git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        pytest.fail(
            f"git {' '.join(args)} failed ({result.stderr.strip()}); fetch the full history: git fetch --unshallow"
        )
    return result.stdout


def _at_base(path: str) -> Any:
    return json.loads(_git("show", f"{BASE}:{path}"))


def _base_files(directory: str) -> list[str]:
    return _git("ls-tree", "-r", "--name-only", BASE, "--", f"{directory}/").split()


def _schema_id(rel: str) -> str:
    return f"{CONTRACTS_URL}{rel}.schema.json"


def _version(schema: dict[str, Any]) -> tuple[int, int]:
    major, minor, _patch = schema["x-version"].split(".")
    return int(major), int(minor)


@pytest.fixture(scope="module", autouse=True)
def _base_is_reachable() -> None:
    _git("cat-file", "-e", f"{BASE}^{{commit}}")


def _removed(path: str, suffix: str) -> bool:
    """Whether the base file at ``path`` belongs to a contract in ``REMOVED``, which must be archived."""
    rel = path.split(f"{PACKAGE}/", 1)[1].split("/", 1)[1].removesuffix(suffix)
    if rel not in REMOVED:
        return False
    assert (REPO_ROOT / "docs/contract/versions" / f"{rel}.md").is_file(), rel
    return True


def _fixture_cases() -> Iterator[tuple[str, dict[str, Any]]]:
    for path in _base_files(f"{PACKAGE}/examples/record"):
        if _removed(path, ".examples.json"):
            continue
        for case in _at_base(path)["cases"]:
            yield path, case


def _schema_examples() -> Iterator[tuple[str, int, Any]]:
    """The `examples` of each pre-change record schema, at its root and in each `$defs` entry: the schema id
    that holds them, the example's index and the example."""
    for path in _base_files(f"{PACKAGE}/schemas/record"):
        if _removed(path, ".schema.json"):
            continue
        schema = _at_base(path)
        rel = path.removeprefix(f"{PACKAGE}/schemas/").removesuffix(".schema.json")
        holders = {"": schema, **{f"#/$defs/{name}": body for name, body in schema.get("$defs", {}).items()}}
        for fragment, holder in holders.items():
            if isinstance(holder, dict):
                for index, example in enumerate(holder.get("examples", [])):
                    yield f"{_schema_id(rel)}{fragment}", index, example


def test_every_pre_change_conformance_fixture_still_validates() -> None:
    checked = 0
    for path, case in _fixture_cases():
        for index, instance in enumerate(case["valid"]):
            schema_id = case["schema_id"].replace(BASE_CONTRACTS_URL, CONTRACTS_URL, 1)
            found = violations(schema_id, instance)
            assert found == [], f"{path} {schema_id} valid[{index}]: {found[0]}"
            checked += 1
    assert checked == 33


def test_every_pre_change_schema_example_still_validates() -> None:
    checked = 0
    for schema_id, index, example in _schema_examples():
        found = violations(schema_id, example)
        assert found == [], f"{schema_id} examples[{index}]: {found[0]}"
        checked += 1
    assert checked == 33


def _lamp_arm_documents() -> Iterator[tuple[str, str, Any]]:
    schemas = {
        "part": "part",
        "capabilities": "manufacturing-capabilities",
        "materials": "manufacturing-materials",
        "selection": "manufacturing-selection",
    }
    for path in _base_files(LAMP_ARM):
        if path.endswith(".yaml"):
            name = path.rsplit("/", 1)[1].removesuffix(".yaml")
            document = yaml.safe_load(_git("show", f"{BASE}:{path}"))
            yield path, schemas.get(name, name), document


def test_the_pre_change_lamp_arm_record_still_validates_apart_from_its_migrated_documents() -> None:
    documents = list(_lamp_arm_documents())
    assert len(documents) == 18
    for path, schema, document in documents:
        pointers = {found.pointer for found in violations(_schema_id(f"record/{schema}"), document)}
        assert pointers <= LAMP_ARM_MIGRATED.get(schema, set()), f"{path}: {sorted(pointers)}"
    failing = {schema for _, schema, doc in documents if violations(_schema_id(f"record/{schema}"), doc)}
    assert failing == set(LAMP_ARM_MIGRATED)


def test_a_wrong_dimension_unit_in_a_pre_change_record_gives_exactly_one_mismatch() -> None:
    """The negative control: the one exception of FR-060 is caught, once, and nothing else is."""
    capabilities = next(doc for path, _, doc in _lamp_arm_documents() if path.endswith("capabilities.yaml"))
    changed = copy.deepcopy(capabilities)
    changed["profiles"][0]["parameters"]["nozzle_diameter"]["value"]["units"] = "N"
    found = RecordSchemaError(
        "design/manufacturing/capabilities.yaml",
        violations(_schema_id("record/manufacturing-capabilities"), changed),
    ).findings()
    assert [(item.code, item.pointer) for item in found] == [
        ("record.unit_dimension_mismatch", "/profiles/0/parameters/nozzle_diameter")
    ]
    assert violations(_schema_id("record/manufacturing-capabilities"), capabilities) == []


def _changed_contracts() -> list[str]:
    changed = []
    for rel in SPEC_005_CONTRACTS:
        path = f"{PACKAGE}/schemas/{rel}.schema.json"
        base = subprocess.run(
            ["git", "show", f"{BASE}:{path}"], cwd=REPO_ROOT, capture_output=True, check=False
        )
        if base.returncode != 0 or json.loads(base.stdout) != json.loads((REPO_ROOT / path).read_text()):
            changed.append(rel)
    return changed


def test_every_spec_005_contract_is_new_or_changed() -> None:
    assert _changed_contracts() == list(SPEC_005_CONTRACTS)


@pytest.mark.parametrize("rel", SPEC_005_CONTRACTS)
def test_a_changed_contract_has_valid_examples_and_generated_fixtures(rel: str) -> None:
    schema = json.loads((REPO_ROOT / PACKAGE / "schemas" / f"{rel}.schema.json").read_text())
    root_examples = schema.get("examples", [])
    fixture_file = REPO_ROOT / PACKAGE / "examples" / f"{rel}.examples.json"
    assert fixture_file.is_file(), f"{rel} has no generated conformance fixtures"
    cases = {case["schema_id"]: case for case in json.loads(fixture_file.read_text())["cases"]}
    assert cases, rel
    shapes = {schema["$id"]: root_examples} if root_examples else {}
    shapes |= {
        f"{schema['$id']}#/$defs/{name}": body["examples"]
        for name, body in schema.get("$defs", {}).items()
        if isinstance(body, dict) and body.get("examples")
    }
    assert shapes, f"{rel} has no examples"
    for schema_id, examples in shapes.items():
        assert violations(schema_id, examples[0]) == [], schema_id
        assert [item for item in examples if violations(schema_id, item)] == [], schema_id
        assert cases[schema_id]["valid"] == examples, f"{schema_id}: the fixtures are not the examples"
    assert set(cases) == set(shapes), rel


def test_no_spec_005_contract_has_an_unannounced_breaking_change() -> None:
    reports = {report.rel_path: report for report in check_against(REPO_ROOT, BASE)}
    for rel in SPEC_005_CONTRACTS:
        report = reports.get(f"{rel}.schema.json")
        if report is None:  # a contract that is new since the base has nothing to break
            continue
        unattributed = [
            change
            for change in report.changes
            if not change.pointer.startswith(OTHER_SPEC_BREAKS.get(rel, "\0"))
        ]
        assert report.allowed or not unattributed, f"{rel}: {[(c.pointer, c.rule) for c in unattributed]}"


def test_each_changed_contract_is_at_least_one_minor_above_the_base() -> None:
    for rel in SPEC_005_CONTRACTS:
        path = f"{PACKAGE}/schemas/{rel}.schema.json"
        current = _version(json.loads((REPO_ROOT / path).read_text()))
        base = subprocess.run(
            ["git", "show", f"{BASE}:{path}"], cwd=REPO_ROOT, capture_output=True, check=False
        )
        if base.returncode != 0:
            continue
        old = _version(json.loads(base.stdout))
        assert current >= (old[0], old[1] + 1), f"{rel}: {current} is not above {old}"
        if rel in MAJOR_EXCEPTIONS:
            assert current[0] > old[0], f"{rel} takes a major version (FR-044)"


def test_versioning_states_the_dimension_rule_boundary_once() -> None:
    pages = [
        REPO_ROOT / "docs/contract/versioning.md",
        *sorted((REPO_ROOT / "docs/contract/generated/versions").rglob("*.md")),
    ]
    paragraphs = [text for page in pages for text in page.read_text().split("\n\n")]
    stating = [text for text in paragraphs if "FR-060" in text and "FR-086" in text and "boundary" in text]
    assert len(stating) == 1
