# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``rules.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.cel.rules_compile import rules_compile_body
from benchhand_core.middleware.build import BodyFactory
from benchhand_core.tools.wiring.shared import built_factory

_rules_compile = built_factory(rules_compile_body)
"""Spec 009's ``rules.compile`` body, over spec 002's compile operation."""

BODIES: Mapping[str, BodyFactory] = MappingProxyType({"rules.compile": _rules_compile})
