# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Each contract root's generated Python class and TypeScript type take the root's TypeSpec name, not its title
(bhn-difs), so a root keeps its class name when its title changes, as when it leaves provisional status."""

from __future__ import annotations

import importlib
import json
import re
import shutil
from types import ModuleType
from typing import Any

import pytest
from benchhand_contracts import Envelope, Finding, ProvenanceStamp
from benchhand_contracts.models.cel import bundle_schema
from benchhand_contracts.models.common import finding_schema
from benchhand_contracts.models.envelope import envelope_schema
from benchhand_contracts.models.flow import flow_schema
from benchhand_contracts.models.policy import contribution_schema
from benchhand_contracts.models.record import decision_schema, product_schema
from benchhand_contracts.models.tool import provenance_schema
from benchhand_core.flow import definition
from benchhand_core.record import model
from contracts_gen.emit import TSP, read_source
from contracts_gen.sources import (
    CONTRACTS_DIR,
    MODELS_OUT,
    REPO_ROOT,
    SCHEMAS_OUT,
    TYPESCRIPT_OUT,
    load_contracts,
)

NODE_READY = shutil.which("node") is not None and (REPO_ROOT / CONTRACTS_DIR / TSP).is_file()
needs_node = pytest.mark.skipif(not NODE_READY, reason="needs node and `pnpm install` in contracts/")

ENVELOPE = "envelope/envelope.schema.json"
CONTRIBUTION = "policy/contribution.schema.json"
PROVENANCE = "tool/provenance.schema.json"
# The generated class name a prose title of a provisional root gave: a word ending in Provisional, maybe numbered.
TITLE_CLASS = re.compile(r"\b[A-Za-z0-9]+Provisional\d*\b")


def _module(stem: str) -> ModuleType:
    return importlib.import_module(
        f"benchhand_contracts.models.{stem.replace('-', '_').replace('/', '.')}_schema"
    )


def _published(rel_path: str) -> dict[str, Any]:
    return json.loads((REPO_ROOT / SCHEMAS_OUT / rel_path).read_text(encoding="utf-8"))


def _class_names(text: str) -> list[str]:
    return re.findall(r"^class (\w+)\(", text, re.M)


def _type_names(text: str) -> list[str]:
    return re.findall(r"^export (?:type|interface|enum) (\w+)\b", text, re.M)


@pytest.fixture(scope="module")
def root_names() -> dict[str, str]:
    return read_source(REPO_ROOT / CONTRACTS_DIR).root_names


@needs_node
def test_the_envelope_and_contribution_roots_have_stable_class_and_type_names(
    root_names: dict[str, str],
) -> None:
    assert (root_names[ENVELOPE], root_names[CONTRIBUTION]) == ("Envelope", "PolicyContribution")
    assert envelope_schema.Envelope.__name__ == "Envelope"
    assert contribution_schema.PolicyContribution.__name__ == "PolicyContribution"
    envelope_ts = (REPO_ROOT / TYPESCRIPT_OUT / "envelope" / "envelope.ts").read_text()
    contribution_ts = (REPO_ROOT / TYPESCRIPT_OUT / "policy" / "contribution.ts").read_text()
    assert "export type Envelope = Envelope1;" in envelope_ts
    assert "export interface PolicyContribution {" in contribution_ts


@needs_node
def test_every_root_has_a_python_class_and_a_typescript_type_of_its_typespec_name(
    root_names: dict[str, str],
) -> None:
    contracts = load_contracts(REPO_ROOT / SCHEMAS_OUT)
    assert {contract.rel_path for contract in contracts} == set(root_names)
    for contract in contracts:
        name = root_names[contract.rel_path]
        types = (REPO_ROOT / TYPESCRIPT_OUT / f"{contract.stem}.ts").read_text()
        assert name in _type_names(types), contract.rel_path
        if contract.rel_path == PROVENANCE:
            continue  # its Python root is dropped by the generator; see the provenance test below
        root = getattr(_module(contract.stem), name)
        # The class of that name is the root, not a branch or a $defs entry: it takes every root example.
        for example in contract.schema["examples"]:
            root.model_validate(example)


def test_the_provenance_stamp_branches_take_the_typespec_name() -> None:
    # STUB(bhn-dtth): the generator drops the root union of tool/provenance, and benchhand_contracts.provenance
    # builds it over the two generated branches, which take the root's TypeSpec name.
    names = _class_names((REPO_ROOT / MODELS_OUT / "tool" / "provenance_schema.py").read_text())
    assert [name for name in names if name.startswith("ProvenanceStamp")] == [
        "ProvenanceStamp1",
        "ProvenanceStamp2",
    ]
    assert ProvenanceStamp.model_validate(_published(PROVENANCE)["examples"][0])
    assert provenance_schema.ProvenanceStamp1.__name__ == "ProvenanceStamp1"


def test_each_provisional_root_keeps_x_status_and_its_class_names_no_status() -> None:
    assert (_published(ENVELOPE)["x-status"], _published(CONTRIBUTION)["x-status"]) == (
        "provisional",
        "provisional",
    )
    provisional = [
        c for c in load_contracts(REPO_ROOT / SCHEMAS_OUT) if c.schema.get("x-status") == "provisional"
    ]
    assert ENVELOPE in [contract.rel_path for contract in provisional]
    for contract in provisional:
        python = (REPO_ROOT / MODELS_OUT / f"{contract.stem.replace('-', '_')}_schema.py").read_text()
        types = (REPO_ROOT / TYPESCRIPT_OUT / f"{contract.stem}.ts").read_text()
        assert [name for name in _class_names(python) if TITLE_CLASS.fullmatch(name)] == [], contract.rel_path
        assert [name for name in _type_names(types) if TITLE_CLASS.fullmatch(name)] == [], contract.rel_path


def test_the_loaders_use_the_generated_classes_by_their_stable_names() -> None:
    assert definition.Flow is flow_schema.Flow
    assert definition.RulesBundle is bundle_schema.RulesBundle
    assert definition.PolicyContribution is contribution_schema.PolicyContribution
    assert model.Product is product_schema.Product
    assert model.DecisionFrontMatter is decision_schema.DecisionFrontMatter
    assert issubclass(Envelope, envelope_schema.Envelope)
    assert issubclass(Finding, finding_schema.Finding)


def test_no_loader_or_test_names_a_root_class_by_its_title() -> None:
    generated = (REPO_ROOT / MODELS_OUT, REPO_ROOT / TYPESCRIPT_OUT, REPO_ROOT / "reference")
    roots = [
        *REPO_ROOT.glob("packages/*/src"),
        *REPO_ROOT.glob("packages/*/tests"),
        REPO_ROOT / "tests",
        REPO_ROOT / "tools",
    ]
    found = [
        f"{path.relative_to(REPO_ROOT)}: {match}"
        for root in roots
        for path in sorted(root.rglob("*.py"))
        if not any(path.is_relative_to(folder) for folder in generated) and ".venv" not in path.parts
        for match in TITLE_CLASS.findall(path.read_text(encoding="utf-8"))
    ]
    assert found == []
