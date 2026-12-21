# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The pre-change records of spec 005 against the current schemas (bhn-qmve; FR-043, FR-060; SC-009).

The base is the last main commit before spec 005's first contract change (`common/quantity`) merged. The test
checks out nothing: it reads the pre-change examples, conformance fixtures and record documents from `git show`
and validates each against the current schemas.

Scope (lead ruling 2026-12-19, standing rule: breaking contract changes are allowed until the major version):

- Every record fixture from before the change still validates, so the list of FR-060 cases (a listed unit of the
  wrong dimension, which gives exactly one `record.unit_dimension_mismatch`) is empty. A negative control shows
  that such a case would be caught.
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

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE = "50ac97cc"
"""The parent of `1a66e2b4`, spec 005's first contract commit (`feat(contracts): common/quantity`)."""

PACKAGE = "packages/benchhand-contracts/src/benchhand_contracts"
CONTRACTS_URL = "https://benchhand.github.io/benchhand/contracts/"
LAMP_ARM = "reference/examples/lamp-arm/hw"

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


@pytest.fixture(scope="module", autouse=True)
def _base_is_reachable() -> None:
    _git("cat-file", "-e", f"{BASE}^{{commit}}")


def _fixture_cases() -> Iterator[tuple[str, dict[str, Any]]]:
    for path in _base_files(f"{PACKAGE}/examples/record"):
        for case in _at_base(path)["cases"]:
            yield path, case


def _schema_examples() -> Iterator[tuple[str, int, Any]]:
    """The `examples` of each pre-change record schema, at its root and in each `$defs` entry: the schema id
    that holds them, the example's index and the example."""
    for path in _base_files(f"{PACKAGE}/schemas/record"):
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
            found = violations(case["schema_id"], instance)
            assert found == [], f"{path} {case['schema_id']} valid[{index}]: {found[0]}"
            checked += 1
    assert checked == 35


def test_every_pre_change_schema_example_still_validates() -> None:
    checked = 0
    for schema_id, index, example in _schema_examples():
        found = violations(schema_id, example)
        assert found == [], f"{schema_id} examples[{index}]: {found[0]}"
        checked += 1
    assert checked == 35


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
