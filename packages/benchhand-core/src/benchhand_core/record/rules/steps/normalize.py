# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Assembly steps: the one normalizer of assembly.yaml `operations` (see `record.rules.assembly_steps`)."""

from __future__ import annotations

import math
import re
import types
from collections import Counter
from collections.abc import Iterator, Mapping
from typing import Any, TypeGuard

from benchhand_contracts.quantity import unit_entry

from benchhand_core.record.model import Record, as_json
from benchhand_core.record.rules.assembly import (
    TOO_LARGE,
    Inventory,
    too_large,
)
from benchhand_core.record.rules.step_fields import RULES as STEP_RULES
from benchhand_core.record.rules.step_fields import StepRules
from benchhand_core.record.rules.steps.model import (
    ACCEPTANCE,
    CURE_FIELDS,
    CURE_SOURCES,
    GEOMETRIC_ACCEPTANCE,
    INSTALLING,
    JOINING,
    KINDS,
    OPEN_STATUS,
    PATH_ALIGNMENT,
    AssemblyOperation,
    Operations,
    OperationsError,
    Tool,
    Vec,
)
from benchhand_core.record.units import (
    Unknown,
    reversed_interval,
)

# --------------------------------------------------------------------------- normalization


def _within_budget(assembly: Mapping[str, Any]) -> None:
    """OperationsError `assembly.too_large` when the record is past FR-055's size budget."""
    refusal = too_large(assembly)
    if refusal is not None:
        raise OperationsError(refusal.message, TOO_LARGE)


def _inventory_within_budget(inventory: Inventory | None) -> None:
    """OperationsError `assembly.too_large` for an inventory past the size budget, the one refusal every step
    entry point gives, so a caller tells a refused record from one with no steps (FR-055)."""
    if inventory is not None and inventory.size_refusal is not None:
        raise OperationsError(inventory.size_refusal.message, TOO_LARGE)


def normalize(assembly: Mapping[str, Any]) -> Operations:
    """The steps of a parsed assembly.yaml: its top-level `operations` (assembly_operations.py:185).
    OperationsError when `drawing.operations` is present, an entry is malformed or the record is past the size
    budget (FR-055), so no build state is made from it."""
    if not isinstance(assembly, Mapping):
        raise OperationsError("assembly.yaml must be a mapping")
    _within_budget(assembly)
    drawing = assembly.get("drawing")
    legacy = drawing.get("operations") if isinstance(drawing, Mapping) else None
    if legacy is not None:
        message = "assembly.yaml holds installation operations in drawing.operations: keep them in top-level operations only"
        raise OperationsError(message, "intent.dual_authority")
    if "operations" not in assembly:
        return Operations("none", (), "assembly.yaml records no operations")
    data = assembly["operations"]
    if isinstance(data, Mapping) and data.get("status") in ("unknown", "not_applicable"):
        return Operations("operations", (), str(data.get("reason") or f"operations are {data['status']}"))
    return Operations("operations", _items(data, "operations"))


def from_record(record: Record) -> Operations:
    """The steps of a loaded record, read as the prototype's from_record reads a normalized one
    (assembly_operations.py:201; manufacturing_intent.py:1997). OperationsError past the size budget."""
    assembly = as_json(record.assembly)
    _within_budget(assembly)
    data = assembly.get("operations")
    if isinstance(data, Mapping):
        return Operations("operations", (), str(data.get("reason") or f"operations are {data.get('status')}"))
    if not isinstance(data, list):
        return Operations("operations", (), "assembly.yaml has no operations")
    return Operations("operations", _items(data, "operations"))


def _items(data: Any, where: str) -> tuple[AssemblyOperation, ...]:
    if not isinstance(data, list):
        raise OperationsError(f"{where} must be a list, or an unknown fact with its reason")
    items = tuple(normalize_step(raw, index, f"{where}/{index}") for index, raw in enumerate(data))
    counts = Counter(item.id for item in items)
    duplicates = sorted(ident for ident, count in counts.items() if count > 1)
    if duplicates:
        raise OperationsError(f"{where}: an operation id repeats", subject=duplicates[0])
    return items


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise OperationsError(f"{where} must be a non-empty string")
    return value


def _optional_text(raw: Mapping[str, Any], key: str, where: str) -> str | None:
    return None if raw.get(key) is None else _text(raw[key], f"{where}/{key}")


def _finite(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _point(value: Any, where: str) -> Vec:
    if not isinstance(value, list | tuple) or len(value) != 3 or not all(_finite(v) for v in value):
        raise OperationsError(f"{where} must be three finite numbers")
    return (float(value[0]) + 0.0, float(value[1]) + 0.0, float(value[2]) + 0.0)


def _vector(value: Any, where: str) -> Vec:
    point = _point(value, where)
    length = math.hypot(*point)
    if length < 1e-9:
        raise OperationsError(f"{where} must not be zero")
    return (point[0] / length + 0.0, point[1] / length + 0.0, point[2] / length + 0.0)


def _arrives_along(last: Vec, direction: Vec) -> bool:
    """Whether the leg from `last` to the installed pose (the origin) runs along `direction`."""
    length = math.hypot(*last)
    cross = (
        last[1] * direction[2] - last[2] * direction[1],
        last[2] * direction[0] - last[0] * direction[2],
        last[0] * direction[1] - last[1] * direction[0],
    )
    toward = -sum(a * b for a, b in zip(last, direction, strict=True))
    return toward > 0.0 and math.hypot(*cross) <= PATH_ALIGNMENT * length


def _path(raw: Mapping[str, Any], kind: str, direction: Vec | None, where: str) -> tuple[Vec, ...] | None:
    """The declared insertion path's points, start then via (the installed pose, the origin, is not
    listed): legs of non-zero length, the last one arriving along `direction` (assembly_operations.py:250)."""
    data = raw.get("path")
    if data is None:
        return None
    at = f"{where}/path"
    if kind not in INSTALLING or direction is None:
        raise OperationsError(f"{at}: only an installing operation with a direction has an insertion path")
    if not isinstance(data, Mapping) or "start" not in data or not isinstance(data.get("via") or [], list):
        raise OperationsError(f"{at} needs a start and, optionally, a list of via points")
    via = data.get("via") or []
    points = (_point(data["start"], f"{at}/start"), *(_point(p, f"{at}/via/{i}") for i, p in enumerate(via)))
    for number, (a, b) in enumerate(zip(points, (*points[1:], (0.0, 0.0, 0.0)), strict=True)):
        if math.dist(a, b) < 1e-9:
            raise OperationsError(f"{at}: leg {number + 1} has zero length")
    if not _arrives_along(points[-1], direction):
        raise OperationsError(f"{at}: the last leg must arrive along direction")
    return points


def _names(raw: Mapping[str, Any], key: str, where: str) -> tuple[str, ...]:
    values = raw.get(key) or []
    if not isinstance(values, list):
        raise OperationsError(f"{where}/{key} must be a list")
    return tuple(_text(value, f"{where}/{key}") for value in values)


def _fact(raw: Mapping[str, Any], key: str) -> Mapping[str, Any] | None:
    value = raw.get(key)
    return value if isinstance(value, Mapping) else None


def _acceptance(raw: Mapping[str, Any], where: str) -> tuple[str | None, tuple[str, ...]]:
    """The acceptance kind and the one or two features it names (assembly_operations.py:299)."""
    acceptance = raw.get("acceptance")
    if acceptance is None:
        return None, ()
    kind = acceptance.get("kind") if isinstance(acceptance, Mapping) else None
    if not isinstance(kind, str) or kind not in ACCEPTANCE:
        raise OperationsError(f"{where}/acceptance needs kind {'|'.join(ACCEPTANCE)}")
    names = acceptance.get("features")
    if (
        not isinstance(names, list)
        or not 1 <= len(names) <= 2
        or not all(isinstance(f, str) and f for f in names)
    ):
        raise OperationsError(f"{where}/acceptance names one or two features")
    kind = acceptance["kind"]
    wanted = ACCEPTANCE[kind]
    if kind in GEOMETRIC_ACCEPTANCE and len(names) != wanted:
        raise OperationsError(f"{where}/acceptance {kind} names {wanted} feature(s)")
    return kind, tuple(names)


def _tools(raw: Mapping[str, Any], where: str) -> tuple[Tool, ...]:
    """The plain `tools` names, then each `tool_access` entry (assembly_operations.py:310)."""
    tools = [Tool(name, declared=False) for name in _names(raw, "tools", where)]
    entries = raw.get("tool_access") or []
    if not isinstance(entries, list):
        raise OperationsError(f"{where}/tool_access must be a list")
    for number, entry in enumerate(entries):
        at = f"{where}/tool_access/{number}"
        if not isinstance(entry, Mapping):
            raise OperationsError(f"{at} must be a mapping")
        approach = entry.get("approach")
        tool = Tool(
            _text(entry.get("tool"), f"{at}/tool"),
            declared=True,
            capability=entry.get("capability"),
            approach=None if approach is None else _vector(approach, f"{at}/approach"),
            reach=_fact(entry, "reach"),
            envelope=_fact(entry, "envelope"),
            envelope_part=_optional_text(entry, "envelope_part", at),
        )
        tools.append(tool)
    return tuple(tools)


def _kind(raw: Any, where: str, rules: StepRules) -> str:
    """The step's kind, once it has every field the kind requires."""
    if not isinstance(raw, Mapping):
        raise OperationsError(f"{where} must be a mapping")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise OperationsError(f"{where}/kind must be one of {', '.join(KINDS)}")
    missing = [key for key in rules.required.get(kind, ()) if key not in raw]
    if missing:
        raise OperationsError(f"{where}: a {kind} operation needs {', '.join(missing)}")
    return kind


def _sub_build(raw: Mapping[str, Any], where: str, rules: StepRules) -> str | None:
    """The step's sub-build key, `^[a-z][a-z0-9_-]*$` (FR-023), or None for a step of the main build."""
    if "sub_build" not in raw:
        return None
    value = raw["sub_build"]
    if not isinstance(value, str) or re.fullmatch(rules.sub_build_pattern, value) is None:
        raise OperationsError(f"{where}/sub_build must be a sub-build id: lower case letters, digits, - or _")
    return value


def _kind_fields(raw: Mapping[str, Any], kind: str, where: str, rules: StepRules) -> str | None:
    """The step's sub-build key, once the step carries only fields record/assembly's schema allows its kind
    (step_fields.RULES): a bench step its own few (FR-021), no place step a joint fact or `closes` (FR-016), and a
    field that only some kinds carry (`retained_by`, `fixture`, `orientation`, the hold fields) on one of those."""
    only = rules.only.get(kind)
    if only is not None and not set(raw) <= only:
        raise OperationsError(f"{where}: a {kind} step carries only {', '.join(sorted(only))}")
    forbidden = [key for key in rules.forbids.get(kind, ()) if key in raw]
    forbidden += [key for key, kinds in rules.gated.items() if key in raw and kind not in kinds]
    if forbidden:
        raise OperationsError(f"{where}/{forbidden[0]}: a {kind} step has no {forbidden[0]}")
    return _sub_build(raw, where, rules)


def _quantity_fact(value: Any, dimension: str, where: str) -> Mapping[str, Any]:
    """A quantity fact of `dimension`: an open fact, or a known one whose value is a finite quantity of that dimension
    in a listed unit. Anything else is refused, so a figure the check can't classify never leaves a step passing or
    quietly unknown; the message names no value. A zero or negative time is a classifiable quantity: it reads, and the
    hold's `positive_time` leaves it unknown."""
    if not isinstance(value, Mapping):
        raise OperationsError(f"{where} must be a fact")
    _ordered(value, where)
    status = value.get("status")
    if status not in OPEN_STATUS and (status != "known" or _least(value.get("value"), dimension) is None):
        raise OperationsError(
            f"{where} must be an open fact or a known {dimension} quantity in a listed unit"
        )
    return types.MappingProxyType(dict(value))


def _cure(value: Any, where: str) -> Mapping[str, Any]:
    """A hold's cure block: a time and, optionally, a temperature, each a quantity fact (#334 `_bench`; FR-025).
    Whether a figure counts is `cure_sourced`'s, not the reader's."""
    if not isinstance(value, Mapping) or "time" not in value or not set(value) <= set(CURE_FIELDS):
        raise OperationsError(f"{where} needs a time and, optionally, a temperature")
    return types.MappingProxyType(
        {key: _quantity_fact(value[key], CURE_FIELDS[key], f"{where}/{key}") for key in value}
    )


def _hold_fields(raw: Mapping[str, Any], kind: str, where: str) -> dict[str, Any]:
    """A hold's duration, fixture, orientation and cure (FR-025), read as the schema's required and optional fields; no
    other kind carries them (`_kind_fields`)."""
    if kind != "hold":
        return {}
    cure = raw.get("cure")
    return {
        "duration": _quantity_fact(raw.get("duration"), "time", f"{where}/duration"),
        "fixture": _text(raw.get("fixture"), f"{where}/fixture"),
        "orientation": _vector(raw.get("orientation"), f"{where}/orientation"),
        "cure": None if cure is None else _cure(cure, f"{where}/cure"),
    }


def _retained_by(raw: Mapping[str, Any], where: str) -> tuple[str, ...] | Mapping[str, Any] | None:
    """A place's `retained_by` (FR-017): a list of at least one unique step id, or an open fact with a reason. Anything
    else is refused, so a malformed one never satisfies `assembly.place_unretained`."""
    if "retained_by" not in raw:
        return None
    value, at = raw["retained_by"], f"{where}/retained_by"
    if isinstance(value, list):
        ids = tuple(_text(item, at) for item in value)
        if ids and len(set(ids)) == len(ids):
            return ids
    elif isinstance(value, Mapping) and value.get("status") in OPEN_STATUS:
        reason = value.get("reason")
        if isinstance(reason, str) and reason.strip():
            return types.MappingProxyType(dict(value))
    raise OperationsError(f"{at} must be a list of unique step ids, or an open fact with a reason")


def cure_sourced(fact: Any) -> bool:
    """Whether a cure time or temperature counts: a known fact with a datasheet source (FR-025; #334 `cure_sourced`).
    Anything else, an open fact or a malformed one, doesn't."""
    if not isinstance(fact, Mapping) or fact.get("status") != "known":
        return False
    sources = fact.get("sources")
    if not isinstance(sources, list):
        return False
    return any(
        isinstance(source, Mapping) and isinstance(source.get("kind"), str) and source["kind"] in CURE_SOURCES
        for source in sources
    )


def _quantity_facts(raw: Mapping[str, Any]) -> Iterator[tuple[str, Any]]:
    """Every quantity fact a step carries, by its path below the step: its engagement, torque and hold duration, its
    edge distance's distance, its cure's time and temperature, and each tool's reach. A holder that isn't a mapping
    or a list holds none; the schema refuses it."""
    for key in ("engagement", "torque", "duration"):
        if key in raw:
            yield key, raw[key]
    for outer, inner in (("edge_distance", "distance"), ("cure", "time"), ("cure", "temperature")):
        held = raw.get(outer)
        if isinstance(held, Mapping) and inner in held:
            yield f"{outer}/{inner}", held[inner]
    access = raw.get("tool_access")
    for number, entry in enumerate(access if isinstance(access, list) else ()):
        if isinstance(entry, Mapping) and "reach" in entry:
            yield f"tool_access/{number}/reach", entry["reach"]


def _ordered(fact: Any, where: str) -> None:
    """OperationsError, the shared reader's `intent.schema`, for a known fact whose value is a reversed interval:
    quantity.tsp states `lower <= upper`, which its JSON Schema can't."""
    if isinstance(fact, Mapping) and fact.get("status") == "known":
        refused = _reversed(fact.get("value"), where)
        if refused is not None:
            raise OperationsError(refused.message, refused.code)


def _intervals(raw: Mapping[str, Any], where: str) -> None:
    """OperationsError naming the first quantity fact of the step, in `_quantity_facts`' order, whose interval is
    reversed."""
    for path, fact in _quantity_facts(raw):
        _ordered(fact, f"{where}/{path}")


def _reversed(value: Any, where: str) -> Unknown | None:
    """The shared reader's refusal (`units.reversed_interval`, `intent.schema`) when a quantity is an interval whose
    lower bound is above its upper, which is never a known figure. A non-numeric bound is not reversed: `_least`
    refuses it."""
    if not isinstance(value, Mapping):
        return None
    lower, upper = value.get("lower"), value.get("upper")
    if not (_finite(lower) and _finite(upper)):
        return None
    return reversed_interval(where, lower, upper)


def _least(value: Any, dimension: str) -> float | None:
    """The smallest figure a quantity states (its value, or its lower bound), or None when it isn't a finite,
    ordered quantity of `dimension` in a listed unit: another dimension, an unlisted unit, a missing or non-finite
    number, a reversed interval, or an interval with one bound (which the schema refuses). The figure is in the unit
    stated, not converted: every listed time unit has a positive factor, so its sign is the converted figure's."""
    if not isinstance(value, Mapping) or not isinstance(value.get("units"), str):
        return None
    entry = unit_entry(value["units"])
    if entry is None or entry.dimension != dimension:
        return None
    bounds = [value[key] for key in ("value", "lower", "upper") if value.get(key) is not None]
    if not bounds or not all(_finite(bound) for bound in bounds) or ("lower" in value) != ("upper" in value):
        return None
    if _reversed(value, "the interval") is not None:
        return None
    return min(bounds)


def positive_time(fact: Any) -> bool:
    """Whether a fact is a known, positive time (FR-025). Zero, a negative and an open fact are not: a hold with such
    a duration stays `unknown`, and no default stands in for it."""
    if not isinstance(fact, Mapping) or fact.get("status") != "known":
        return False
    least = _least(fact.get("value"), "time")
    return least is not None and least > 0.0


def normalize_step(
    entry: Any, index: int, where: str, rules: StepRules = STEP_RULES, *, intervals: bool = False
) -> AssemblyOperation:
    """One step (assembly_operations.py:288), judged by ``rules``: record/assembly's by default, or another contract's
    that states the same per-kind rules, project/assembly's ``ProjectOperation`` (M4.8). OperationsError, naming the
    first fault, for a step that breaks them. With ``intervals``, every quantity fact of the step is held to
    `lower <= upper` (`_intervals`), as the project's ``assembly_operations`` asks; a record's step holds its hold
    figures to it, and its joint readers leave a reversed joint fact unknown (`evidence/joints.py`). `raw` is a
    shallow copy of `entry` behind a read-only proxy, as at the pin (:334), so any Mapping is read as it is. The fields are read in the prototype's order, so a step with several
    faults names the same one first; the fields 1.2.0 added are read after the pin's."""
    kind = _kind(entry, where, rules)
    raw: dict[str, Any] = dict(entry)
    acceptance, features = _acceptance(raw, where)
    tools = _tools(raw, where)
    if "edge_distance" in raw and kind not in JOINING:
        raise OperationsError(f"{where}/edge_distance: a {kind} operation makes no joint")
    sub_build = _kind_fields(raw, kind, where, rules)
    if intervals:
        _intervals(raw, where)
    direction = None if raw.get("direction") is None else _vector(raw["direction"], f"{where}/direction")
    return AssemblyOperation(
        id=_text(raw.get("id"), f"{where}/id"),
        index=index,
        kind=kind,
        part=_text(raw.get("part"), f"{where}/part"),
        into=_optional_text(raw, "into", where),
        interface=_optional_text(raw, "interface", where),
        direction=direction,
        acceptance=acceptance,
        features=features,
        predecessors=_names(raw, "predecessors", where),
        closes=_names(raw, "closes", where),
        tools=tools,
        consumables=_names(raw, "consumables", where),
        verify_joint=_optional_text(raw, "verify_joint", where),
        inspection=_optional_text(raw, "inspection", where),
        raw=types.MappingProxyType(raw),
        path=_path(raw, kind, direction, where),
        sub_build=sub_build,
        retained_by=_retained_by(raw, where),
        **_hold_fields(raw, kind, where),
    )
