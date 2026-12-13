# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``ProvenanceStamp``: the model of ``schemas/tool/provenance.schema.json`` that also checks the schema's own
rules when it is built.

datamodel-code-generator turns the schema's ``oneOf`` of ``tool`` and ``unknown_tool`` into an ordinary union
whose branches each admit the other's field, and drops its ``dependentRequired``. So the generated branches
accept a stamp with both a tool and ``unknown_tool``, a known tool without its contracts, or an unknown one with
contracts. This model runs the published schema on every stamp it builds, so no stamp that breaks the contract
leaves the process (ADR-0017: every boundary validates at runtime)."""

from __future__ import annotations

import json
import operator
from functools import reduce
from importlib.resources import files
from typing import TYPE_CHECKING, Annotated, Any, ClassVar, TypeAlias

from pydantic import Field, RootModel

from .base import ContractModel
from .checked import SchemaCheckedModel
from .models.tool import provenance_schema

PROVENANCE_SCHEMA_ID = "https://benchhand.github.io/benchhand/contracts/tool/provenance.schema.json"

# STUB(bhn-dtth): tool/audit refers to the stamp, so the generator's collapse of referenced root models drops the
# generated root union. Until contracts_gen keeps it, ProvenanceStamp has its own root over the generated oneOf
# branches, with the root's title and examples read from the published schema. The branches are read by name
# with getattr, so a renamed branch leaves the package importable and the guard test in
# tests/test_tool_contracts.py reports it. With no branch found, the root is the open base model, and the
# schema check still holds every stamp to the contract.
PROVENANCE_BRANCH_NAMES = ("BenchhandProvenanceStampProvisional1", "BenchhandProvenanceStampProvisional2")


def _published_schema() -> dict[str, Any]:
    schema = files("benchhand_contracts") / "schemas" / "tool" / "provenance.schema.json"
    return json.loads(schema.read_text(encoding="utf-8"))


def _generated_branches() -> tuple[type[ContractModel], ...]:
    found = (getattr(provenance_schema, name, None) for name in PROVENANCE_BRANCH_NAMES)
    return tuple(branch for branch in found if branch is not None) or (ContractModel,)


_SCHEMA = _published_schema()

if TYPE_CHECKING:
    ProvenanceStampBranch: TypeAlias = (
        provenance_schema.BenchhandProvenanceStampProvisional1
        | provenance_schema.BenchhandProvenanceStampProvisional2
    )
else:
    ProvenanceStampBranch = reduce(operator.or_, _generated_branches())


class _ProvenanceStampRoot(RootModel[ProvenanceStampBranch]):
    """STUB(bhn-dtth): the root the generator drops, with the published title and examples."""

    root: Annotated[ProvenanceStampBranch, Field(title=_SCHEMA["title"], examples=_SCHEMA["examples"])]


class ProvenanceStamp(SchemaCheckedModel, _ProvenanceStampRoot):
    """A provenance stamp, refused with a ``ContractRefusal`` unless it matches the published
    schema."""

    published_schema_id: ClassVar[str] = PROVENANCE_SCHEMA_ID
