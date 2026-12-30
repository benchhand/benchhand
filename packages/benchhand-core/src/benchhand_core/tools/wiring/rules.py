# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``rules.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.cel.rules_compile import PolicyFolders, rules_compile_body
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.tools.wiring.shared import built_factory


def _rules_compile(inputs: RunInputs) -> ToolBody:
    """Spec 009's ``rules.compile`` body, over spec 002's compile operation. It writes beside a provider's lists
    only in a folder the edge's ``policy_folders`` gives for the call, the policy providers the host discovered; an
    edge with none authorizes no provider's folder. Every hard refusal of the v8 opener refuses a project's bundle."""
    folders: PolicyFolders | None = getattr(inputs, "policy_folders", None)
    return built_factory(lambda: rules_compile_body(folders))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType({"rules.compile": _rules_compile})
