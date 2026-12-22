# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a ``call`` input must produce, for a hook whose contract types its ``input`` and ``output``.

The envelope leaves a hook's ``input`` and ``output`` open, and ``output`` optional: ``kernel/build`` is
``HookParamsBase`` and ``HookResultBase`` there, with its own ``KernelBuildInput`` and ``KernelBuildOutput``
beside them (protocol section 4, the typed definitions). So a result with the right envelope and no ``output``
is still no answer to the request. The kit finds each hook's typed definitions by name, ``<Method>Input`` and
``<Method>Output`` (``kernel/build`` is ``KernelBuild``), checks the call input against the first and requires
the result's ``output`` to exist and match the second. A hook with no typed definition is held to the envelope
alone, as before, and so is the input of one whose params already refer to it (``cli/run``).

An inputs file may also say what a call must give, in an ``expect`` entry beside its ``call``: the coverage
status, the artifacts (each a subset of the artifact the result lists, in path order) and the ``output`` values
(a subset of the result's, with numbers equal to within a relative 1e-6). ``${outDir}`` and ``${projectRoot}``
stand for the call's own folders."""

from __future__ import annotations

import math
from typing import Any

from benchhand_contracts import UnknownSchemaError, schema_at

from .. import contract

EXPECT_KEYS = ("coverage", "artifacts", "output")
"""The keys of an ``expect`` entry."""
RELATIVE_TOLERANCE = 1e-6
ABSOLUTE_TOLERANCE = 1e-9


def _defined(definition: str) -> bool:
    try:
        schema_at(contract.schema_id(definition))
    except UnknownSchemaError:
        return False
    return True


def typed_definitions(method: str) -> tuple[str | None, str | None]:
    """The ``input`` and ``output`` definitions the contract gives ``method``, each ``None`` when it has none."""
    stem = contract.params_definition(method).removesuffix("Params")
    found = [f"{stem}{kind}" for kind in ("Input", "Output")]
    return tuple(name if _defined(name) else None for name in found)  # type: ignore[return-value]


def _params_type_input(method: str) -> bool:
    """Whether the hook's params definition already refers to its input's (``cli/run``): the kit's checks of
    the requests it sends cover that input, and the provider's refusal of one is what its own cases test."""
    schema = schema_at(contract.schema_id(contract.params_definition(method)))
    return "$ref" in schema.get("properties", {}).get("input", {})


def input_problem(method: str, value: Any) -> str | None:
    """Why ``value`` isn't a valid ``input`` of ``method`` under its typed definition, or ``None``."""
    definition, _ = typed_definitions(method)
    if definition is None or _params_type_input(method):
        return None
    found = contract.check(definition, value)
    if not found:
        return None
    return f"it breaks {definition} at {found[0].pointer or '/'}: {found[0].message}"


def result_problem(method: str, result: dict[str, Any], expected: dict[str, Any] | None) -> str | None:
    """Why a hook's ``result`` isn't the answer to its call input, or ``None``: the ``output`` its typed
    definition requires, then everything the input's ``expect`` entry says."""
    _, definition = typed_definitions(method)
    output = result.get("output")
    if definition is not None:
        if output is None:
            return f"the result has no output, which {definition} requires"
        found = contract.check(definition, output)
        if found:
            return f"its output breaks {definition} at {found[0].pointer or '/'}: {found[0].message}"
    if expected is None:
        return None
    return (
        _coverage_problem(expected, result)
        or _artifacts_problem(expected, result)
        or _output_problem(expected, output)
    )


def _coverage_problem(expected: dict[str, Any], result: dict[str, Any]) -> str | None:
    status = result["coverage"]["status"]
    if "coverage" in expected and status != expected["coverage"]:
        return f"its coverage is {status}, expected {expected['coverage']}"
    return None


def _artifacts_problem(expected: dict[str, Any], result: dict[str, Any]) -> str | None:
    if "artifacts" not in expected:
        return None
    listed = sorted(result["artifacts"], key=lambda artifact: artifact["path"])
    wanted = sorted(expected["artifacts"], key=lambda artifact: artifact["path"])
    if len(listed) != len(wanted):
        return f"it lists {[a['path'] for a in listed]}, expected {[a['path'] for a in wanted]}"
    for want, got in zip(wanted, listed, strict=True):
        if (difference := difference_at(want, got, f"artifact {want['path']}")) is not None:
            return difference
        if got["bytes"] == 0:
            return f"artifact {want['path']} is empty"
    return None


def _output_problem(expected: dict[str, Any], output: Any) -> str | None:
    if "output" not in expected:
        return None
    if output is None:
        return "the result has no output, which the inputs file expects"
    return difference_at(expected["output"], output, "output")


def difference_at(expected: Any, actual: Any, where: str) -> str | None:
    """The first place ``actual`` isn't ``expected`` or something more: an object has every key of the
    expected one, a list the same length and each item matching, a number is equal within a relative tolerance,
    anything else is equal."""
    if isinstance(expected, dict):
        return _object_difference(expected, actual, where)
    if isinstance(expected, list):
        return _list_difference(expected, actual, where)
    if _is_number(expected) and _is_number(actual):
        close = math.isclose(expected, actual, rel_tol=RELATIVE_TOLERANCE, abs_tol=ABSOLUTE_TOLERANCE)
        return None if close else f"{where} is {actual}, expected {expected}"
    return (
        None
        if expected == actual and type(expected) is type(actual)
        else f"{where} is {actual!r}, expected {expected!r}"
    )


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _object_difference(expected: dict[str, Any], actual: Any, where: str) -> str | None:
    if not isinstance(actual, dict):
        return f"{where} is {actual!r}, expected an object"
    for key, value in expected.items():
        if key not in actual:
            return f"{where} has no {key}"
        if (difference := difference_at(value, actual[key], f"{where}.{key}")) is not None:
            return difference
    return None


def _list_difference(expected: list[Any], actual: Any, where: str) -> str | None:
    if not isinstance(actual, list):
        return f"{where} is {actual!r}, expected a list"
    if len(actual) != len(expected):
        return f"{where} has {len(actual)} items, expected {len(expected)}"
    for index, (value, got) in enumerate(zip(expected, actual, strict=True)):
        if (difference := difference_at(value, got, f"{where}[{index}]")) is not None:
            return difference
    return None
