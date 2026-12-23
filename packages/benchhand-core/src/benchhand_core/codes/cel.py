# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of cel: the CEL host, its profiles and its presence lint (spec 002).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "cel.activation.invalid": "an activation lacks a variable that its declaration requires, or holds a wrong one",
    "cel.activation.unrepresentable": "an activation holds a number that its type can't hold without rounding",
    "cel.bundle.malformed": "a rule list's bundle isn't JSON, isn't UTF-8, or breaks its contract",
    "cel.bundle.missing": "a rule list has no bundle",
    "cel.bundle.payload_mismatch": "a payload of a bundle isn't the one its digest names",
    "cel.bundle.stale": "a rule list's bundle isn't of the list, profile or checker as they are now",
    "cel.bundle.wrong_list": "a bundle is of another rule list",
    "cel.check.failed": "a CEL expression fails its check",
    "cel.check.output_type": "a CEL expression's output type isn't the one its slot needs",
    "cel.compile.failed": "the compile tool refused a rule list, or published a bundle that isn't the list's",
    "cel.compile.timeout": "the compile tool ran past its fixed time and was killed",
    "cel.descriptor_set.mismatch": "a descriptor set's SHA-256 differs from the one its profile manifest records",
    "cel.dispatch.unknown": 'a dispatch list gave "unknown", so its obligation has no handler and its coverage is unknown',
    "cel.eval.unknown": "a CEL evaluation gave no value, so its result is unknown",
    "cel.extension.unsupported": "a profile names an extension that the CEL engine's inventory lacks",
    "cel.limit.exceeded": "a CEL expression or profile file is past a fixed bound",
    "cel.option.unsupported": "a profile names a checker option that the CEL engine can't set to that value",
    "cel.parameters.dimension_mismatch": "a design-parameter rule compares, adds or subtracts values of two dimensions",
    "cel.parameters.rule_failed": "a design-parameter rule's condition is false",
    "cel.parameters.unresolved_read": "a design-parameter rule reads parameters through an alias the dimension check can't follow",
    "cel.path.outside_root": "a rule list or bundle path leaves the roots it may be read from",
    "cel.presence.dynamic_receiver": "a select is on a receiver that is neither a message nor a map",
    "cel.presence.has_on_required": "a has() tests a required scalar field",
    "cel.presence.unguarded": "an optional field is selected where no guard decides it is present",
    "cel.profile.invalid": "a CEL profile or scope declaration is unreadable or breaks its contract",
    "cel.profile.not_canonical": "a profile manifest isn't in its canonical form",
    "cel.profile.unknown_type": "a descriptor set has no message of the type a variable names",
}
