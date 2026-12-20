# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Assembly steps: the one normalizer of assembly.yaml `operations`, and their order and closure checks.

A port, unchanged in behaviour, of the prototype's assembly_operations.py (skills/cad-record/scripts at
release.toml reference_commit 412b5d9): `normalize` (:185), `sequence` (:400), `check_order` (:460) and
`access_plan` (:589). Its `check_joints` lives in record/evidence/joints.py. Pure: no file reads, no kernel.

Order model (assembly_operations.py:17). Record order is the assembly sequence; `predecessors` are
constraints that sequence must satisfy. A part an installing step puts in place is absent before it and
present after it, until a `disassemble` removes it. The one occurrence no step installs is present from the
start: the base, which with an inventory is the first such occurrence the sequence names. Any other one fails
`assembly.never_installed`. A `close` step encloses its `closes` parts, so no later step reaches them.
`check_order` judges this declared sequence only; whether a part and its tools can travel to their places is
`assembly.access`, a geometric check this module only plans (`access_plan`).

Builds (spec 006 FR-021 to FR-023, data-model.md "Build" and "State over a step list"; prototype #334 at merge
95999a32). A step with a `sub_build` key belongs to that bench sub-build; every other step is the main build's. Each
build has its own base, steps, occurrences in place and closed set, and each step is judged against its own build's
state. A `bench` step opens a sub-build and names its base as `part`; a #334 sub-build with no `bench` keeps #334's
inferred base. The main build keeps the pin's inferred base over its own steps, so a record without sub-builds is
judged exactly as at the pin. A sub-build owns its subassembly's occurrences and every occurrence its steps name; the
main build owns only what it installs, and an occurrence two builds own fails `assembly.sub_build_shared`. A `place`
or joining step whose `part` is a sub-build id installs that unit: its first install moves the unit's members in place
and its closures into the receiving build (FR-023), and a sub-build id as the part of any other kind is
`assembly.sub_build_part_kind` (FR-024). Existing equipment (`make_buy: existing`, FR-007, FR-008) is in place from the
start of every build and is no build's base or member; only a `place` after a `disassemble`, or a `disassemble`, may
move it, and no `adjust`, `inspect` or `hold` acts on it. Every build shares one view of the existing occurrences and keeps
only the ones it removed, so no build or step copies them (`Present`).

Fail closed (spec 006, data-model.md "Rules that the validator states"). Validate gives findings, not outcome rows, so
a step left `unknown` must still meet an error that blocks the record. Each path that leaves one: a step whose
reference names no single occurrence of a usable inventory gives `assembly.step_reference`, and a bench step whose
base does gives `assembly.bench_misplaced`; a refused inventory (with a sub-build, every step is unknown) has its
own `assembly.occurrence`, `assembly.model_frame` or `assembly.subassembly_cycle` error, and one past the size
budget its `assembly.too_large`, given before any step state; a bench step with no role facts, and a place whose
retained_by or cited interface needs role or interface facts the caller didn't give, is unknown only when
`check_order` is called without them, and validate gives them for every inventory it doesn't refuse, with a role
for each occurrence. Two unknowns meet no error: a hold whose duration is open, zero or negative stays unknown
without a finding (FR-025), and so does a place whose cited interface has an end that is a description, not a part,
and no resolved end that is the placed part (FR-016); the record still validates and its order outcome says why.
Every validate message here is fixed text: an id goes in the finding's `subject` only.

There is no direction-frame check here (FR-028, research R14): a correct model-frame direction and an assembly-frame
literal look the same to the record. A fasten's direction taken into the assembly frame against its joint axis is
the access check's (IR-220, Phase 4).
"""

from __future__ import annotations

import math
import re
import types
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import Any, Literal, TypeGuard

from benchhand_contracts.models.common.quantity_schema import Quantity, Quantity4
from benchhand_contracts.models.record.assembly_schema import Role
from benchhand_contracts.models.record.part_schema import MakeBuy
from benchhand_contracts.quantity import unit_entry
from pydantic import ValidationError

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.model import Assembly, Interfaces, Part, Record, as_json
from benchhand_core.record.rules.assembly import (
    TOO_LARGE,
    ComposedPlacement,
    Inventory,
    Occurrence,
    too_large,
)
from benchhand_core.record.rules.roles import resolve_occurrences
from benchhand_core.record.rules.step_fields import RULES as STEP_RULES
from benchhand_core.record.units import (
    UNIT_INCOMPARABLE,
    Ordering,
    Unknown,
    compare,
    reversed_interval,
    to_canonical,
)

ASSEMBLY = documents.ASSEMBLY.path

Vec = tuple[float, float, float]
JsonDict = dict[str, Any]

# The kinds and their required fields: the prototype's 10, then record/assembly 1.2.0's `place`, `bench` and `hold` (spec
# 006 FR-015); SchemaParity in tests/record/test_assembly_order.py holds them to the published record/assembly schema.
KINDS = (
    "press_fit",
    "heat_set",
    "retaining_ring",
    "insert",
    "fasten",
    "join",
    "close",
    "adjust",
    "inspect",
    "disassemble",
    "place",
    "bench",
    "hold",
)
# The installing and joining kinds (FR-015) and the acceptance kinds' feature counts are the pin's semantics, kept
# local: record/assembly 1.2.0 (contracts/record/assembly.tsp) names no such set and states no per-kind feature count.
# Its schema agrees with them where it touches them: a path only on an installing kind, edge_distance only on a
# joining one, one or two acceptance features.
INSTALLING = frozenset(
    ("press_fit", "heat_set", "retaining_ring", "insert", "fasten", "join", "close", "place")
)
JOINING = frozenset(("press_fit", "heat_set", "retaining_ring", "insert", "fasten", "join"))
# The kinds whose `part` may be a sub-build id, which installs that unit (FR-024). Kept local: record/assembly 1.2.0
# (contracts/record/assembly.tsp) lets any kind's `part` match a subassembly id, and validate states the rule.
UNIT_INSTALLING = JOINING | {"place"}
# record/assembly's sub-build key, which a sub-build key and a unit's `part` match (FR-023); a PN and an
# occurrence reference never do.
SUB_BUILD_ID = re.compile(STEP_RULES.sub_build_pattern)
ACCEPTANCE = {
    "seated": 2,
    "standoff": 2,
    "flush": 2,
    "engaged": 1,
    "torqued": 1,
    "adjusted": 1,
    "inspected": 1,
}
GEOMETRIC_ACCEPTANCE = frozenset(
    ("seated", "standoff", "flush", "engaged")
)  # measurable on the assembled model
REQUIRED = {kind: STEP_RULES.required[kind] for kind in KINDS if kind in STEP_RULES.required}
PATH_ALIGNMENT = 1e-6  # sine of the largest angle between a path's last leg and `direction`
RULE_SOURCE = types.MappingProxyType(
    {
        "kind": "policy",
        "reference": "cad-record assembly_operations order and closure rules",
        "origin": "benchhand",
        "document": "skills/cad-record/scripts/assembly_operations.py",
    }
)
ORDER_METHOD = (
    "declared assembly sequence: predecessors, parts present, closure state (cad-record assembly_operations)"
)
ORDER_COVERAGE = (
    "the declared sequence only: the receiving part present, the part not enclosed or installed twice, "
    "predecessors earlier; part paths and tool reach are assembly.access, a geometric check, not covered"
)
ORDER_CRITERION_VALUE = (
    "receiving part present, part reachable (not enclosed), installed once, predecessors earlier"
)
ORDER_TOOL = "cad-record assembly_operations.py"
PRODUCT_ORDER = "assembly.order@product"
# A cure time or temperature counts only from the adhesive's datasheet (FR-025; #334 CURE_SOURCES).
CURE_SOURCES = frozenset(("datasheet",))
CURE_UNSOURCED = "assembly.cure_unsourced"
HOLD_SHORT = "assembly.hold_short"
CURE_FIELDS = types.MappingProxyType(
    {"time": "time", "temperature": "temperature"}
)  # figure -> its dimension
OPEN_STATUS = ("unknown", "not_applicable")  # record/common's open facts


class OperationsError(ValueError):
    """Operations that cannot be normalized; `code` is intent.dual_authority (drawing.operations) or intent.schema."""

    def __init__(self, message: str, code: str = "intent.schema", subject: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.subject = subject  # the step id the message leaves out, when one step is at fault


@dataclass(frozen=True)
class Tool:
    """A tool that must reach the step: a display name (`declared` False: plain `tools`) or a `tool_access`
    entry with its optional capability, approach, reach and envelope facts."""

    name: str
    declared: bool
    capability: str | None = None
    approach: Vec | None = None
    reach: Mapping[str, Any] | None = None
    envelope: Mapping[str, Any] | None = None
    envelope_part: str | None = None  # the PN of a project part whose built geometry is the envelope (FR-053)

    @property
    def reach_known(self) -> bool:
        return isinstance(self.reach, Mapping) and self.reach.get("status") == "known"

    @property
    def envelope_artifact(self) -> tuple[str, str] | None:
        """(path below design/, sha256) of the solid a known envelope cites, else None: a name has no geometry."""
        if not isinstance(self.envelope, Mapping) or self.envelope.get("status") != "known":
            return None
        for source in self.envelope.get("sources") or ():
            if isinstance(source, Mapping) and source.get("artifact") and source.get("sha256"):
                return source["artifact"], source["sha256"]
        return None


@dataclass(frozen=True)
class AssemblyOperation:
    """One assembly step, normalized. `direction` is a unit vector in the receiving part's model frame. The
    joint facts (engagement, torque, retention, service_access, edge_distance) stay in `raw`: no order rule
    reads them, and record/evidence/joints.py judges them from the record."""

    id: str
    index: int  # position in record order
    kind: str
    part: str  # a part reference: PN or @occurrence
    into: str | None
    interface: str | None
    direction: Vec | None
    acceptance: str | None
    features: tuple[str, ...]
    predecessors: tuple[str, ...]
    closes: tuple[str, ...]
    tools: tuple[Tool, ...]
    consumables: tuple[str, ...]
    verify_joint: str | None
    inspection: str | None
    raw: Mapping[str, Any]
    path: tuple[Vec, ...] | None = (
        None  # declared insertion path: start, then via, mm offsets (receiver frame)
    )
    sub_build: str | None = None  # the key of the sub-build the step belongs to; None for the main build
    # A hold's own fields (FR-025); None on any other kind. `duration` and the cure figures stay the record's facts.
    duration: Mapping[str, Any] | None = None
    fixture: str | None = None
    orientation: Vec | None = None
    cure: Mapping[str, Any] | None = None  # {time, temperature?}, each a quantity fact
    # A place's retaining steps (FR-017): their ids, or the record's open fact (unknown or not_applicable with a
    # reason); None when the step states none.
    retained_by: tuple[str, ...] | Mapping[str, Any] | None = None

    @property
    def installs(self) -> bool:
        return self.kind in INSTALLING

    @property
    def names_unit(self) -> bool:
        """Whether the step's part is a sub-build id, never an occurrence reference (FR-024): a PN and an `@`
        reference never match the sub-build key."""
        return SUB_BUILD_ID.fullmatch(self.part) is not None

    @property
    def installs_unit(self) -> bool:
        """Whether the step installs a sub-build's unit: a place or joining step whose part is a sub-build id."""
        return self.kind in UNIT_INSTALLING and self.names_unit

    @property
    def removes(self) -> bool:
        return self.kind == "disassemble"

    @property
    def geometric_acceptance(self) -> bool:
        return self.acceptance in GEOMETRIC_ACCEPTANCE

    @property
    def tool_names(self) -> tuple[str, ...]:
        return tuple(tool.name for tool in self.tools)


@dataclass(frozen=True)
class Operations:
    """The normalized steps of one record. `authority` names the list they came from (operations, or none);
    `unknown` holds the reason when the record states them unknown or holds none."""

    authority: str
    items: tuple[AssemblyOperation, ...]
    unknown: str | None = None

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(item.id for item in self.items)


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
    items = tuple(_operation(raw, index, f"{where}/{index}") for index, raw in enumerate(data))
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


def _kind(raw: Any, where: str) -> str:
    """The step's kind, once it has every field the kind requires."""
    if not isinstance(raw, Mapping):
        raise OperationsError(f"{where} must be a mapping")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise OperationsError(f"{where}/kind must be one of {', '.join(KINDS)}")
    missing = [key for key in REQUIRED.get(kind, ()) if key not in raw]
    if missing:
        raise OperationsError(f"{where}: a {kind} operation needs {', '.join(missing)}")
    return kind


def _sub_build(raw: Mapping[str, Any], where: str) -> str | None:
    """The step's sub-build key, `^[a-z][a-z0-9_-]*$` (FR-023), or None for a step of the main build."""
    if "sub_build" not in raw:
        return None
    value = raw["sub_build"]
    if not isinstance(value, str) or SUB_BUILD_ID.fullmatch(value) is None:
        raise OperationsError(f"{where}/sub_build must be a sub-build id: lower case letters, digits, - or _")
    return value


def _kind_fields(raw: Mapping[str, Any], kind: str, where: str) -> str | None:
    """The step's sub-build key, once the step carries only fields record/assembly's schema allows its kind
    (step_fields.RULES): a bench step its own few (FR-021), no place step a joint fact or `closes` (FR-016), and a
    field that only some kinds carry (`retained_by`, `fixture`, `orientation`, the hold fields) on one of those."""
    only = STEP_RULES.only.get(kind)
    if only is not None and not set(raw) <= only:
        raise OperationsError(f"{where}: a {kind} step carries only {', '.join(sorted(only))}")
    forbidden = [key for key in STEP_RULES.forbids.get(kind, ()) if key in raw]
    forbidden += [key for key, kinds in STEP_RULES.gated.items() if key in raw and kind not in kinds]
    if forbidden:
        raise OperationsError(f"{where}/{forbidden[0]}: a {kind} step has no {forbidden[0]}")
    return _sub_build(raw, where)


def _quantity_fact(value: Any, dimension: str, where: str) -> Mapping[str, Any]:
    """A quantity fact of `dimension`: an open fact, or a known one whose value is a finite quantity of that dimension
    in a listed unit. Anything else is refused, so a figure the check can't classify never leaves a step passing or
    quietly unknown; the message names no value. A zero or negative time is a classifiable quantity: it reads, and the
    hold's `positive_time` leaves it unknown."""
    if not isinstance(value, Mapping):
        raise OperationsError(f"{where} must be a fact")
    status = value.get("status")
    if status == "known" and (refused := _reversed(value.get("value"), where)) is not None:
        raise OperationsError(refused.message, refused.code)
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
    return any(isinstance(source, Mapping) and source.get("kind") in CURE_SOURCES for source in sources)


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


def _operation(entry: Any, index: int, where: str) -> AssemblyOperation:
    """One step (assembly_operations.py:288). `raw` is a shallow copy of `entry` behind a read-only proxy, as
    at the pin (:334), so any Mapping is read as it is. The fields are read in the prototype's order, so a step
    with several faults names the same one first; the fields 1.2.0 added are read after the pin's."""
    kind = _kind(entry, where)
    raw: dict[str, Any] = dict(entry)
    acceptance, features = _acceptance(raw, where)
    tools = _tools(raw, where)
    if "edge_distance" in raw and kind not in JOINING:
        raise OperationsError(f"{where}/edge_distance: a {kind} operation makes no joint")
    sub_build = _kind_fields(raw, kind, where)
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


# --------------------------------------------------------------------------- sequence and presence


class Present(AbstractSet[str]):
    """The occurrences in place in one build at one point: its own ones, and every existing one it hasn't removed.
    `existing` is the one view of the record's existing occurrences that every build and step shares, so a build's
    state never copies them (FR-007); `own` holds no existing occurrence, and `removed` only existing ones. A set
    operation on a view gives a view of its result alone, with no existing ones."""

    __slots__ = ("existing", "own", "removed")

    def __init__(
        self,
        own: Iterable[str] = (),
        existing: frozenset[str] = frozenset(),
        removed: frozenset[str] = frozenset(),
    ) -> None:
        self.own = frozenset(own)
        self.existing = existing
        self.removed = removed

    def __contains__(self, ref: object) -> bool:
        return ref in self.own or (ref in self.existing and ref not in self.removed)

    def __iter__(self) -> Iterator[str]:
        yield from self.own
        yield from (ref for ref in self.existing if ref not in self.removed)

    def __len__(self) -> int:
        return len(self.own) + len(self.existing) - len(self.removed)

    def __hash__(self) -> int:
        return self._hash()

    def __repr__(self) -> str:
        return f"Present({set(self.own)!r}, existing={len(self.existing)}, removed={set(self.removed)!r})"


@dataclass(frozen=True)
class StepState:
    """One step in sequence with the assembly state just before it: the occurrences present and the
    enclosed ones (occurrence -> the close step that enclosed it). `part`, `into` and `closes` are resolved
    occurrence ids (the raw references without an inventory)."""

    operation: AssemblyOperation
    part: str
    into: str | None
    closes: tuple[str, ...]
    present: Present
    closed: Mapping[str, str]
    build: str | None = None  # the key of the step's build: its sub_build, None for the main build


@dataclass(frozen=True)
class Build:
    """The main build or one sub-build: #334's per-build order state (spec 006 data-model.md, Build). The
    per-step state is each StepState's `present` and `closed`; this is the build's whole.

    A unit's first install moves its present members (`moved`) and its closures into the receiving build
    (`_advance`); `assembly.never_installed` is judged per build over `starting` less `base` and the existing
    occurrences. A place's `retained_by` ids are judged against the joining steps of its own build that come later
    and before the build's unit is installed (`_place_retainers`)."""

    key: str | None  # None for the main build
    # The main build: the pin's inferred base over its own steps (FR-022). A sub-build: its first bench step's part
    # (FR-021), else #334's inferred one. None without an inventory for the main build, as at the pin.
    base: str | None
    steps: tuple[AssemblyOperation, ...]  # in record order
    # A sub-build's own occurrences: its subassembly's, and every one its steps name, never an existing one (FR-007).
    # Empty for the main build.
    members: frozenset[str]
    # In place at its start: every occurrence it owns that none of its steps installs, and every existing one.
    starting: Present
    installed: frozenset[str]  # every occurrence its steps install
    present: Present  # in place after its last step
    closed: Mapping[
        str, str
    ]  # after its last step: each enclosed occurrence -> the close step that encloses it
    unit_installs: tuple[str, ...] = ()  # the steps that install its unit, in record order
    benches: tuple[AssemblyOperation, ...] = ()  # its bench steps, in record order
    # A sub-build: the occurrences its unit's first install moved into the receiving build, none existing.
    moved: frozenset[str] = frozenset()

    @property
    def unit_installed(self) -> bool:
        return bool(self.unit_installs)


@dataclass(frozen=True)
class AssemblyState:
    steps: tuple[StepState, ...]
    # present from the start of the main build: every occurrence of it no step installs, and every existing one
    base: Present
    unresolved: Mapping[str, str] = field(
        default_factory=dict
    )  # step id -> why its references do not resolve
    ground: str | None = (
        None  # with an inventory: the main build's one base, the first uninstalled occurrence it names
    )
    floating: frozenset[str] = (
        frozenset()
    )  # with an inventory: the main build's other occurrences no step installs
    # The main build (key None), then each sub-build in the order its first step comes.
    builds: Mapping[str | None, Build] = field(default_factory=dict)
    # Each occurrence -> the builds that own it, in claim order (#334): a sub-build claims its subassembly's
    # occurrences, then what its steps name; the main build claims what it installs. No build owns an existing one.
    claims: Mapping[str, tuple[str | None, ...]] = field(default_factory=dict)
    # The existing occurrences (FR-007): present from the start of every build, never a base or a member.
    existing: frozenset[str] = frozenset()


Resolved = tuple[AssemblyOperation, str, str | None, tuple[str, ...]]


def resolve_reference(inventory: Inventory, ref: str) -> Occurrence | str:
    """The occurrence `ref` names (`@id`, or a PN placed once), or the pin's reason it names none, which lists
    the occurrences it could have named (assembly_data.py:130-146 at 412b5d9)."""
    found = inventory.resolve(ref)
    if isinstance(found, Occurrence) or inventory.too_large:
        return found
    occurrences = list(inventory.occurrences.values())
    if ref.startswith("@"):
        known = ", ".join(o.ref for o in occurrences if o.explicit) or "none"
        return f"{ref} names no occurrence; explicit occurrences: {known}"
    placed = inventory.of(ref)
    if not placed:
        return f"{ref} names no occurrence; occurrences: {', '.join(o.ref for o in occurrences)}"
    refs = ", ".join(o.ref for o in placed)
    return f"{ref} is ambiguous: it is placed {len(placed)} times; name one of {refs}"


def _resolved(
    operations: Operations, inventory: Inventory | None, unresolved: dict[str, str]
) -> list[Resolved]:
    """Each step with its part, receiver and closed parts as occurrence ids; a reference the inventory cannot
    resolve stands for itself, and its step's reason is kept in `unresolved`."""

    def resolve(ref: str, op: AssemblyOperation) -> str:
        if inventory is None:
            return ref
        found = resolve_reference(inventory, ref)
        if isinstance(found, Occurrence):
            return found.id
        unresolved.setdefault(op.id, found)
        return ref

    return [
        (
            op,
            op.part if op.names_unit else resolve(op.part, op),
            None if op.into is None else resolve(op.into, op),
            tuple(resolve(ref, op) for ref in op.closes),
        )
        for op in operations.items
    ]


def _refs(op: AssemblyOperation, part: str, into: str | None, closes: tuple[str, ...]) -> tuple[str, ...]:
    """The occurrence references a step names: its part (not a unit's id), its receiver and what it closes."""
    head = () if op.names_unit else (part,)
    return tuple(ref for ref in (*head, into, *closes) if ref is not None)


def _claimed(op: AssemblyOperation, part: str, into: str | None, closes: tuple[str, ...]) -> tuple[str, ...]:
    """What a step claims for its build (#334 `_claimed`): every occurrence it names in a sub-build, the part it
    installs in the main build."""
    if op.sub_build is not None:
        return _refs(op, part, into, closes)
    return (part,) if op.installs and not op.names_unit else ()


def _groups(inventory: Inventory | None, keys: Sequence[str]) -> dict[str, list[str]]:
    """Each sub-build key that is a subassembly id -> that subassembly's occurrences, in inventory order."""
    wanted = set(keys)
    groups: dict[str, list[str]] = {}
    for ident, subassembly in (inventory.subassembly_of if inventory is not None else {}).items():
        if subassembly in wanted:
            groups.setdefault(subassembly, []).append(ident)
    return groups


def _claims(
    resolved: list[Resolved],
    groups: Mapping[str, list[str]],
    inventory: Inventory | None,
    existing: frozenset[str] = frozenset(),
) -> dict[str, tuple[str | None, ...]]:
    """Each occurrence -> the builds that claim it, in claim order (#334 `_claims`). With an inventory, a
    reference that names no occurrence claims nothing: its step stays unknown, and validate refuses it. An existing
    occurrence is no build's (FR-007): a sub-build step that names one gives `existing.sub_build_member`."""
    claims: dict[str, dict[str | None, None]] = {}

    def claim(ref: str, key: str | None) -> None:
        # An insertion-ordered set: a repeat claim keeps its first place.
        claims.setdefault(ref, {})[key] = None

    for key, occurrences in groups.items():
        for ident in occurrences:
            claim(ident, key)
    for op, part, into, closes in resolved:
        for ref in _claimed(op, part, into, closes):
            claim(ref, op.sub_build)
    known = inventory.occurrences if inventory is not None else None
    return {
        ref: tuple(owners)
        for ref, owners in claims.items()
        if (known is None or ref in known) and ref not in existing
    }


def _members(
    claims: Mapping[str, tuple[str | None, ...]], keys: Sequence[str]
) -> dict[str | None, frozenset[str]]:
    """Each sub-build -> the occurrences it owns, in one pass over the claims."""
    owned: dict[str, set[str]] = {key: set() for key in keys}
    for ref, owners in claims.items():
        for key in owners:
            if key is not None:
                owned[key].add(ref)
    return {key: frozenset(refs) for key, refs in owned.items()}


@dataclass
class _Owned:
    """One build's own steps, its bench steps, the occurrences they name in order, and those they install; filled
    by `_by_build` in one pass over the steps."""

    steps: list[Resolved] = field(default_factory=list)
    benches: list[Resolved] = field(default_factory=list)
    named: list[str] = field(default_factory=list)
    installed: set[str] = field(default_factory=set)


def _by_build(resolved: list[Resolved]) -> dict[str | None, _Owned]:
    """The main build (None), then each sub-build in the order its first step comes, with its own steps."""
    owned: dict[str | None, _Owned] = {None: _Owned()}
    for item in resolved:
        op, part, into, closes = item
        mine = owned.setdefault(op.sub_build, _Owned())
        mine.steps.append(item)
        if op.kind == "bench":
            mine.benches.append(item)
        mine.named.extend(_refs(op, part, into, closes))
        if op.installs and not op.names_unit:
            mine.installed.add(part)
    for mine in owned.values():
        mine.named[:] = dict.fromkeys(mine.named)
    return owned


def _main_base(
    owned: Mapping[str | None, _Owned],
    members: frozenset[str],
    inventory: Inventory | None,
    existing: frozenset[str],
) -> tuple[Present, str | None, frozenset[str]]:
    """The main build's starting occurrences, its base and the rest that float: the pin's rule over its own steps
    (assembly_operations.py:400 at 412b5d9, FR-022). With an inventory every occurrence no sub-build owns counts;
    without one, every reference no sub-build claims. An existing occurrence starts in place even when a step places
    it, and is never the base nor floats (FR-007, #334)."""
    main = owned[None]
    if inventory is not None:
        everyone = set(inventory.occurrences)
    else:
        everyone = {ref for mine in owned.values() for ref in mine.named}
    uninstalled = frozenset(everyone - members - main.installed - existing)
    if inventory is None:
        return Present(uninstalled, existing), None, frozenset()
    # The record names no base. The first uninstalled occurrence the build names is the base, or the first
    # occurrence of the inventory when it names none (an empty known sequence). The rest float.
    ground = next((ref for ref in (*main.named, *inventory.occurrences) if ref in uninstalled), None)
    return Present(uninstalled, existing), ground, frozenset(uninstalled - {ground})


def _sub_base(mine: _Owned, members: frozenset[str], group: Sequence[str]) -> str | None:
    """A sub-build's base: its first bench step's part (FR-021), else #334's inference, the first uninstalled
    occurrence it names, then its subassembly's, then its other members. A bench part that names no occurrence
    stands for itself, and the bench step fails `assembly.bench_misplaced`."""
    if mine.benches:
        return mine.benches[0][1]
    starting = members - mine.installed
    return next((ref for ref in (*mine.named, *group, *sorted(members)) if ref in starting), None)


MAX_STEP_STATE = 1_000_000
"""The occurrence and closure references the per-step snapshots of one order walk may hold in total (CWE-400). A
step that changes nothing shares the snapshot before it, so only a step after a change adds one. The caps on
occurrences and steps alone still let a walk keep millions; past this bound the walk stops with
`assembly.too_large` before it makes the snapshot that would pass it."""


@dataclass
class _Run:
    """The walk's state of every build: its own occurrences in place and the existing ones it removed, beside the
    one shared view of the existing ones (`Present`); what is enclosed; each unit's installing steps; and what each
    unit's first install moved into its receiving build. `taken` holds each build's last snapshot until the build
    changes, and `retained` the references every snapshot taken holds."""

    own: dict[str | None, set[str]]
    removed: dict[str | None, set[str]]
    closed: dict[str | None, dict[str, str]]
    existing: frozenset[str]
    units: dict[str, list[str]] = field(default_factory=dict)
    moved: dict[str, frozenset[str]] = field(default_factory=dict)
    taken: dict[str | None, tuple[Present, Mapping[str, str]]] = field(default_factory=dict)
    retained: int = 0

    def present(self, key: str | None) -> Present:
        """A snapshot of the build's occurrences in place: its own and its removals are copied, never the existing."""
        return Present(self.own[key], self.existing, frozenset(self.removed[key]))

    def snapshot(self, key: str | None) -> tuple[Present, Mapping[str, str]]:
        """The build's occurrences in place and its closures, shared with the last snapshot while the build hasn't
        changed since. OperationsError `assembly.too_large` when a new one would take the walk's snapshots past
        `MAX_STEP_STATE`, before it is made."""
        kept = self.taken.get(key)
        if kept is not None:
            return kept
        self.retained += len(self.own[key]) + len(self.removed[key]) + len(self.closed[key])
        if self.retained > MAX_STEP_STATE:
            message = (
                f"{ASSEMBLY} needs more than {MAX_STEP_STATE:,} occurrence references in its per-step build "
                "states, past the fixed bound"
            )
            raise OperationsError(message, TOO_LARGE)
        kept = (self.present(key), types.MappingProxyType(dict(self.closed[key])))
        self.taken[key] = kept
        return kept

    def changed(self, key: str | None) -> None:
        """The build `key` changed: its next step takes a new snapshot."""
        self.taken.pop(key, None)

    def put(self, key: str | None, ref: str) -> None:
        """Put `ref` in place in the build: an existing occurrence is no longer removed."""
        self.changed(key)
        if ref in self.existing:
            self.removed[key].discard(ref)
        else:
            self.own[key].add(ref)

    def take(self, key: str | None, ref: str) -> None:
        """Take `ref` out of the build: an existing occurrence is recorded as removed."""
        self.changed(key)
        if ref in self.existing:
            self.removed[key].add(ref)
        else:
            self.own[key].discard(ref)


def _install_unit(op: AssemblyOperation, unit: str, run: _Run) -> None:
    """A unit install (FR-023, #334 `_walk`): its first install moves the unit's present members and its closures
    into the step's own build, the receiving one. A repeat install moves nothing (`assembly.installed_twice`), so each
    unit's members move once; an unknown unit has no state (`assembly.sub_build_unknown`). An existing occurrence
    stays where it is: it is in place in every build from the start, and the receiving build may have removed it, so
    only the unit's own occurrences move."""
    first = unit not in run.units
    run.units.setdefault(unit, []).append(op.id)
    if not first or unit not in run.own:
        return
    moved = frozenset(run.own[unit])
    run.moved[unit] = moved
    run.changed(op.sub_build)
    run.own[op.sub_build] |= moved
    for ref, closer in run.closed[unit].items():
        run.closed[op.sub_build].setdefault(ref, closer)


def _advance(resolved: Resolved, run: _Run) -> None:
    """One step's change to its own build's state. A part that is a unit's id is no occurrence: only a unit install
    moves it, and a step of another kind that names one is `assembly.sub_build_part_kind`."""
    op, part, _into, closes = resolved
    if op.installs_unit:
        _install_unit(op, part, run)
        return
    if op.installs and not op.names_unit:
        run.put(op.sub_build, part)
    if op.removes:
        run.take(op.sub_build, part)
    if op.kind == "close":
        run.changed(op.sub_build)
        closed = run.closed[op.sub_build]
        for ref in closes:
            closed.setdefault(ref, op.id)


@dataclass(frozen=True)
class _Walked:
    steps: tuple[StepState, ...]
    run: _Run


def _walk(
    resolved: list[Resolved], starting: Mapping[str | None, Present], existing: frozenset[str]
) -> _Walked:
    """Each step with its own build's state just before it, in record order, and each build's final state. Each
    build starts from its own occurrences; the existing ones stay the one shared view, and a step shares the state of
    the step before it in its build while that build hasn't changed. OperationsError `assembly.too_large` past
    `MAX_STEP_STATE`."""
    run = _Run(
        {key: set(parts.own) for key, parts in starting.items()},
        {key: set(parts.removed) for key, parts in starting.items()},
        {key: {} for key in starting},
        existing,
    )
    steps = []
    for item in resolved:
        op, part, into, closes = item
        key = op.sub_build
        present, closed = run.snapshot(key)
        steps.append(StepState(op, part, into, closes, present, closed, key))
        _advance(item, run)
    return _Walked(tuple(steps), run)


@dataclass(frozen=True)
class _Starts:
    """Each build's members, base and starting occurrences, by key."""

    members: Mapping[str | None, frozenset[str]]
    bases: Mapping[str | None, str | None]
    starting: Mapping[str | None, Present]


def _builds(owned: Mapping[str | None, _Owned], starts: _Starts, walked: _Walked) -> dict[str | None, Build]:
    run = walked.run
    return {
        key: Build(
            key,
            starts.bases[key],
            tuple(op for op, _part, _into, _closes in mine.steps),
            starts.members[key],
            starts.starting[key],
            frozenset(mine.installed),
            run.present(key),
            types.MappingProxyType(dict(run.closed[key])),
            tuple(run.units.get(key, ())) if key is not None else (),
            tuple(op for op, _part, _into, _closes in mine.benches),
            run.moved.get(key, frozenset()) if key is not None else frozenset(),
        )
        for key, mine in owned.items()
    }


def sequence(
    operations: Operations, inventory: Inventory | None = None, existing: frozenset[str] = frozenset()
) -> AssemblyState:
    """The state of each step's build before it, in record order (assembly_operations.py:400; #334's per-build
    `sequence`). With an inventory, references resolve to occurrence ids and every occurrence counts; without one,
    the raw references stand for themselves and a build's starting set is every reference it owns that none of its
    steps installs. `existing` names the existing occurrences, in place from the start of every build and no build's
    base or member (FR-007, #334's `existing`). A record without sub-builds is the pin's one build. OperationsError
    `assembly.too_large` for an inventory past the size budget, before any step state is made, and for steps whose
    states would pass `MAX_STEP_STATE`, before the state that would pass it is made."""
    _inventory_within_budget(inventory)
    unresolved: dict[str, str] = {}
    resolved = _resolved(operations, inventory, unresolved)
    owned = _by_build(resolved)
    keys = [key for key in owned if key is not None]
    groups = _groups(inventory, keys)
    claims = _claims(resolved, groups, inventory, existing)
    members = _members(claims, keys)
    base, ground, floating = _main_base(owned, frozenset().union(*members.values()), inventory, existing)
    members[None] = frozenset()
    starting: dict[str | None, Present] = {
        key: Present(frozenset(members[key] - owned[key].installed), existing) for key in keys
    }
    starting[None] = base
    bases: dict[str | None, str | None] = {
        key: _sub_base(owned[key], members[key], groups.get(key, ())) for key in keys
    }
    bases[None] = ground
    walked = _walk(resolved, starting, existing)
    builds = _builds(owned, _Starts(members, bases, starting), walked)
    return AssemblyState(
        walked.steps,
        base,
        types.MappingProxyType(unresolved),
        ground,
        floating,
        types.MappingProxyType(builds),
        types.MappingProxyType(claims),
        existing,
    )


@dataclass(frozen=True)
class BuildFacts:
    """What the build rules read from the rest of the record: its subassembly ids, and each occurrence's role as
    `roles.resolve_occurrences` resolves it (FR-021); the existing occurrences, whose part is `make_buy: existing`
    (FR-007, FR-008); and each joint's child occurrence, the part end of the joint a step's `verify_joint` names
    (FR-024). An occurrence whose part record didn't read has no sourcing and isn't existing here: the reader's own
    error on that part blocks the record. A joint whose child names no single occurrence has no child entry: the joints
    check's own error blocks it."""

    subassemblies: frozenset[str]
    roles: Mapping[str, Role]
    existing: frozenset[str] = frozenset()
    joint_children: Mapping[str, str] = field(default_factory=dict)
    # The ids of the record's joints: a unit-joining step's `verify_joint` that names none shows no part end (FR-024).
    joints: frozenset[str] = frozenset()
    # Each interface id -> the occurrences and part numbers its `from`, `to` and `pair` ends name (FR-016). None when
    # interfaces.yaml wasn't read, so no end is judged.
    interface_ends: Mapping[str, InterfaceEnds] | None = None
    # Each placed occurrence -> its part number, which a part number end of an interface names (FR-016).
    part_numbers: Mapping[str, str] = field(default_factory=dict)

    def at_interface_end(self, ends: InterfaceEnds, occurrence: str) -> bool:
        """Whether `occurrence` is at one of the ends: an `@` end resolves to it, or a part number end is its PN."""
        return occurrence in ends.occurrences or self.part_numbers.get(occurrence) in ends.part_numbers


@dataclass(frozen=True)
class InterfaceEnds:
    """What an interface's ends name: the occurrence of each `@` end that resolves, and each part number end that
    some placed occurrence has, kept as the PN, not its occurrences, so the table grows with the ends, not with the
    occurrences. `resolved` is False when some end names neither, such as a descriptive word, so the interface may
    join a part this can't name."""

    occurrences: frozenset[str]
    part_numbers: frozenset[str]
    resolved: bool


def _interface_ends(interfaces: Interfaces, placed: Inventory) -> Mapping[str, InterfaceEnds]:
    """Each interface id -> what its ends name; the first interface of a repeated id counts."""
    placed_pns = {occurrence.pn for occurrence in placed.occurrences.values()}
    ends: dict[str, InterfaceEnds] = {}
    for interface in interfaces.interfaces:
        if interface.id in ends:
            continue
        occurrences: set[str] = set()
        part_numbers: set[str] = set()
        resolved = True
        for ref in (interface.from_, interface.to, *(end.root for end in interface.pair or ())):
            found = placed.resolve(ref) if ref.startswith("@") else None
            if isinstance(found, Occurrence):
                occurrences.add(found.id)
            elif ref in placed_pns:
                part_numbers.add(ref)
            else:
                resolved = False
        ends[interface.id] = InterfaceEnds(frozenset(occurrences), frozenset(part_numbers), resolved)
    return types.MappingProxyType(ends)


def build_facts(
    assembly: Assembly, parts: Mapping[str, Part], placed: Inventory, interfaces: Interfaces | None = None
) -> BuildFacts:
    """The BuildFacts of a record whose inventory isn't refused. AssemblyTooLargeError past the size budget."""
    resolved = resolve_occurrences(assembly, parts, placed)
    roles = {ident: found.role for ident, found in resolved.items()}
    existing = frozenset(ident for ident, found in resolved.items() if found.sourcing is MakeBuy.existing)
    subassemblies = frozenset(item.id for item in assembly.subassemblies)
    children: dict[str, str] = {}
    for joint in assembly.joints:
        child = placed.resolve(joint.child)
        if isinstance(child, Occurrence):
            children.setdefault(joint.id, child.id)
    return BuildFacts(
        subassemblies,
        types.MappingProxyType(roles),
        existing,
        types.MappingProxyType(children),
        frozenset(joint.id for joint in assembly.joints),
        None if interfaces is None else _interface_ends(interfaces, placed),
        types.MappingProxyType({ident: occurrence.pn for ident, occurrence in placed.occurrences.items()}),
    )


# --------------------------------------------------------------------------- findings


@dataclass(frozen=True)
class Problem:
    """What one order rule found wrong, before it becomes a producer finding."""

    code: str
    measured: str
    consequence: str
    remedy: str
    severity: str = "critical"
    alternatives: tuple[tuple[str, str], ...] = ()  # (text, tradeoffs)


def _finding(ident: str, problem: Problem, obligation: str, subject: Mapping[str, Any]) -> JsonDict:
    """A record/common finding of the assembly.order family (assembly_operations.py:418)."""
    data: JsonDict = {
        "id": ident,
        "code": problem.code,
        "subject": dict(subject),
        "severity": problem.severity,
        "outcome": "fail",
        "measured": {"text": problem.measured},
        "criterion": {
            "property": "assembly_order",
            "operator": "equals",
            "value": ORDER_CRITERION_VALUE,
            "source": dict(RULE_SOURCE),
        },
        "method": {"name": ORDER_METHOD, "tool": ORDER_TOOL},
        "uncertainty": "none: the declared record decides it",
        "consequence": problem.consequence,
        "remedy": problem.remedy,
        "recheck": {"families": ["assembly.order"], "scope": [dict(subject)], "earliest_stage": "detail"},
        "obligation": obligation,
    }
    if problem.alternatives:
        data["alternatives"] = [
            {"text": text, "tradeoffs": tradeoffs} for text, tradeoffs in problem.alternatives
        ]
    return data


def _slug(text: str) -> str:
    out = "".join(c if c.isalnum() else "_" for c in text.lower()).strip("_")
    return out if out and out[0].isalpha() else f"op_{out}"


@dataclass(frozen=True)
class OrderReport:
    """The obligation outcomes (record/common obligation_outcome) and producer findings (record/common
    finding) of check_order; the prototype's Report (assembly_operations.py:446). `unresolved` names, in record
    order, the steps of a usable inventory whose references name no single occurrence: their outcome is
    unknown, as at the pin, and validate refuses each with `assembly.step_reference`."""

    outcomes: tuple[JsonDict, ...]
    findings: tuple[JsonDict, ...]
    unresolved: tuple[str, ...] = ()
    # Each sub-build, in build order, with an occurrence that no step of theirs installs and that isn't their base,
    # to those occurrences in record order: their `assembly.never_installed`, which names no step, so validate gives
    # one per occurrence with the sub-build as subject.
    floating_builds: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def outcome(self, obligation: str) -> JsonDict:
        for row in self.outcomes:
            if row["obligation"] == obligation:
                return row
        raise KeyError(obligation)


Installers = Mapping[tuple[str | None, str], list[AssemblyOperation]]  # (build, occurrence) -> its installers


def _predecessor_problems(op: AssemblyOperation, position: Mapping[str, int]) -> list[Problem]:
    problems = []
    for predecessor in op.predecessors:
        if predecessor not in position:
            problems.append(
                Problem(
                    "assembly.predecessor_unknown",
                    f"predecessor {predecessor} is not an operation",
                    "the declared order cannot be followed",
                    f"name an existing operation, or remove {predecessor}",
                    severity="major",
                )
            )
        elif position[predecessor] >= op.index:
            problems.append(
                Problem(
                    "assembly.order_impossible",
                    f"{op.id} comes before its predecessor {predecessor} in the sequence",
                    f"{op.id} cannot be carried out in the declared sequence",
                    f"move {op.id} after {predecessor}, or correct its predecessors",
                )
            )
    return problems


def _reached(step: StepState, context: _Context) -> tuple[str | None, ...]:
    """The occurrences a step reaches: its part and its receiver, or for a unit install its receiver and the members
    the install moves (#334 `reached`). A unit's id is no occurrence, even when an occurrence has the same id."""
    op = step.operation
    if op.installs_unit:
        return (step.into, *context.moving(step))
    return (None if op.names_unit else step.part, step.into)


def _enclosed(step: StepState, context: _Context) -> list[str]:
    """What the step reaches that an earlier close of its build encloses; a close may close into its own receiver.
    A unit's members count from the receiving build's closures (#334 test_a_main_closure_before_the_unit_install)."""
    op = step.operation
    return [
        ref
        for ref in _reached(step, context)
        if ref is not None and ref in step.closed and not (op.kind == "close" and ref == step.into)
    ]


def _closed_problems(step: StepState, enclosed: list[str]) -> list[Problem]:
    op = step.operation
    problems = []
    for ref in enclosed:
        closer = step.closed[ref]
        alternatives = (
            (f"reorder: {op.id} before {closer}", "check that nothing else needs the open state after it"),
            (
                f"split the closing part so {ref} stays reachable",
                "adds a joint, fasteners and a tolerance stack",
            ),
        )
        problems.append(
            Problem(
                "assembly.closed_before_install",
                f"{op.id} ({op.kind}) reaches {ref}, which {closer} encloses earlier in the sequence",
                f"{ref} cannot be reached once {closer} has closed it: the {op.kind} is impossible",
                f"install {ref} before {closer}, or give {ref} an access path that {closer} does not close",
                alternatives=alternatives,
            )
        )
    return problems


def _later(installers: Installers, ref: str, step: StepState) -> list[str]:
    """The steps of `step`'s own build that install `ref` after it."""
    op = step.operation
    return [other.id for other in installers.get((step.build, ref), []) if other.index > op.index]


def _into_problems(step: StepState, enclosed: list[str], installers: Installers) -> list[Problem]:
    """The receiver isn't in place. An enclosed part or receiver fails `closed_before_install` instead; for a unit
    install only an enclosed receiver does, as an enclosed member says nothing of the receiver (#334)."""
    op = step.operation
    blocked = step.into in enclosed if op.installs_unit else bool(enclosed)
    if step.into is None or step.into in step.present or blocked:
        return []
    later = _later(installers, step.into, step)
    when = f" (installed later by {', '.join(later)})" if later else " (removed earlier)"
    return [
        Problem(
            "assembly.into_absent",
            f"{op.id} puts {op.part} into {op.into}, which is not in place yet{when}",
            "the receiving part is missing at this step: the declared order is impossible",
            f"install {op.into} before {op.id}",
        )
    ]


def _presence_problems(step: StepState, enclosed: list[str], context: _Context) -> list[Problem]:
    """The part installed twice or absent. A unit's id is installed twice when an earlier step installed it; a step
    of another kind that names one is `assembly.sub_build_part_kind`, and existing equipment that a joining, close or
    bench step installs is `existing.installed`, or an adjust or an inspect acts on `existing.equipment_operated`,
    which say what is wrong instead."""
    op = step.operation
    if op.installs_unit:
        return _unit_installed_twice(step, context)
    if op.names_unit or _names_existing(step, context):
        return []
    if op.installs and step.part in step.present:
        return [
            Problem(
                "assembly.installed_twice",
                f"{op.id} installs {op.part}, which is already in place",
                "the sequence installs the same occurrence twice",
                "remove the duplicate step, or disassemble first",
                severity="major",
            )
        ]
    if not op.installs and step.part not in step.present and not enclosed:
        return [
            Problem(
                "assembly.part_absent",
                f"{op.id} ({op.kind}) needs {op.part}, which is not in place",
                f"the {op.kind} cannot be done at this step",
                f"move {op.id} after {op.part} is installed",
            )
        ]
    return []


def _closes_problems(step: StepState, installers: Installers) -> list[Problem]:
    """Each part a close encloses that is not in place; one installed later fails at that later step instead."""
    op = step.operation
    if op.kind != "close":
        return []
    return [
        Problem(
            "assembly.part_absent",
            f"{op.id} encloses {ref}, which is not in place",
            f"{ref} is missing inside the closed assembly",
            f"install {ref} before {op.id}",
        )
        for ref in step.closes
        if ref not in step.present and ref != step.part and not _later(installers, ref, step)
    ]


# --------------------------------------------------------------------------- build rules (FR-021, FR-023)

# Each rule's text names no record value: the step is the finding's subject and its pointer.
BENCH_MISPLACED = "assembly.bench_misplaced"
BENCH_SUBASSEMBLY_UNKNOWN = "assembly.bench_subassembly_unknown"
SUB_BUILD_UNKNOWN = "assembly.sub_build_unknown"
SUB_BUILD_UNFINISHED = "assembly.sub_build_unfinished"
SUB_BUILD_SHARED = "assembly.sub_build_shared"
SUB_BUILD_NOT_INSTALLED = "assembly.sub_build_not_installed"
SUB_BUILD_NESTED = "assembly.sub_build_nested"
SUB_BUILD_PART_KIND = "assembly.sub_build_part_kind"
SUB_BUILD_JOINT_END = "assembly.sub_build_joint_end"
SUB_BUILD_BASE_ABSENT = "assembly.sub_build_base_absent"
SUB_BUILD_BASE_REMOVED = "assembly.sub_build_base_removed"
EXISTING_BASE = "existing.base"
EXISTING_MEMBER = "existing.sub_build_member"
EXISTING_INSTALLED = "existing.installed"
EXISTING_OPERATED = "existing.equipment_operated"
# The kinds whose part may not be existing equipment (FR-008, data-model.md `existing.installed`).
EXISTING_REFUSED = JOINING | {"close", "bench"}
# The kinds that act on their part in place, which existing equipment isn't the build's to do (FR-008,
# `existing.equipment_operated`): an adjust, an inspect and a hold (lead ruling 2026-12-04; bhn-b120 teaches `hold`).
EXISTING_OPERATED_KINDS = frozenset(("adjust", "inspect", "hold"))
STEP_REFERENCE = "assembly.step_reference"
PLACE_UNRETAINED = "assembly.place_unretained"
RETAINED_BY_UNKNOWN = "assembly.retained_by_unknown"
RETAINED_BY_NOT_JOINING = "assembly.retained_by_not_joining"
PLACE_INTERFACE_END = "assembly.place_interface_end"
PLACE_INTERFACE_UNKNOWN = "assembly.place_interface_unknown"
UNKNOWN_INTERFACE_END = (
    "an end of the interface the place step cites is a description, not a part, so whether the placed part is at one "
    "of its ends is unknown"
)
UNDECIDED_PLACE_ROLE = (
    "the placed part's role isn't known, so whether the place step needs retained_by is undecided"
)
UNREAD_INTERFACE_ENDS = (
    "the record's interfaces aren't known, so whether the interface the place step cites has the placed part at one "
    "of its ends is unknown"
)
UNDECIDED_UNIT_JOINT_END = (
    "the record's joints weren't given, so whether the joint the unit-installing step verifies has the unit's base as "
    "its part end is unknown"
)
UNKNOWN_HOLD = "the hold's duration is not a known positive time, so the hold may not keep the part in place"
UNKNOWN_CURE = (
    "the hold's datasheet cure time is not a known positive time that can be compared with the hold, "
    "so the hold may not last the cure"
)
UNDECIDED_BENCH = (
    "the record's subassemblies and resolved roles weren't given, so whether the bench step's base is a product "
    "occurrence of a record subassembly is unknown"
)
REFUSED_BUILDS = (
    "the assembly inventory is refused, so no build state is made and the step's order is unknown"
)


@dataclass(frozen=True)
class _Context:
    """What the order rules of one record read beside a step."""

    state: AssemblyState
    position: Mapping[str, int]
    installers: Installers
    first_claims: Mapping[tuple[str | None, str], int]  # (build, occurrence) -> the index of its first claim
    pending: Mapping[int, int]  # a unit-installing step's index -> its unit's own steps still to come
    facts: BuildFacts | None
    first_installs: Mapping[str, int] = field(
        default_factory=dict
    )  # a unit -> the index of its first install
    # An installed unit's base -> (the unit, the index of its first install, the occurrences that install moved):
    # one entry per unit, so a disassemble of a base is judged in one lookup.
    unit_bases: Mapping[str, tuple[str, int, frozenset[str]]] = field(default_factory=dict)
    # Each step id -> its step state, for a place's `retained_by` (FR-018).
    steps_by_id: Mapping[str, StepState] = field(default_factory=dict)

    def build(self, step: StepState) -> Build:
        return self.state.builds[step.build]

    def moving(self, step: StepState) -> tuple[str, ...]:
        """The members a unit install moves into its build: its unit's, at that unit's first install only."""
        op = step.operation
        unit = self.state.builds.get(step.part) if op.installs_unit else None
        if unit is None or self.first_installs.get(step.part) != op.index:
            return ()
        return tuple(sorted(unit.moved))


def _installers(state: AssemblyState) -> tuple[Installers, dict[str, int]]:
    """(build, occurrence) -> the steps that put it in place in that build, and each unit -> the index of its first
    install, in one ordered pass (#334 `_installers`). A unit's first install puts each member it moves in place in
    its receiving build, so each unit's members are visited once, however often it is installed."""
    installers: dict[tuple[str | None, str], list[AssemblyOperation]] = {}
    first_installs: dict[str, int] = {}
    for step in state.steps:
        op = step.operation
        if op.installs_unit and step.part not in first_installs:
            first_installs[step.part] = op.index
            unit = state.builds.get(step.part)
            for ref in unit.moved if unit is not None else ():
                installers.setdefault((step.build, ref), []).append(op)
        elif op.installs and not op.names_unit:
            installers.setdefault((step.build, step.part), []).append(op)
    return installers, first_installs


def _unit_bases(
    state: AssemblyState, first_installs: Mapping[str, int]
) -> dict[str, tuple[str, int, frozenset[str]]]:
    """Each installed unit's base -> (the unit, its first install's index, what that install moved): one pass over
    the units, never over the steps."""
    bases: dict[str, tuple[str, int, frozenset[str]]] = {}
    for unit, index in first_installs.items():
        build = state.builds.get(unit)
        if build is not None and build.base is not None:
            bases.setdefault(build.base, (unit, index, build.moved))
    return bases


def _context(operations: Operations, state: AssemblyState, facts: BuildFacts | None) -> _Context:
    installers, first_installs = _installers(state)
    first: dict[tuple[str | None, str], int] = {}
    for step in state.steps:
        op = step.operation
        for ref in _claimed(op, step.part, step.into, step.closes):
            first.setdefault((step.build, ref), op.index)
    position = {op.id: op.index for op in operations.items}
    return _Context(
        state,
        position,
        installers,
        first,
        _pending(state),
        facts,
        first_installs,
        _unit_bases(state, first_installs),
        {step.operation.id: step for step in state.steps},
    )


def _pending(state: AssemblyState) -> dict[int, int]:
    """Each unit-installing step's index -> how many of its unit's own steps come after it, in one ordered pass:
    the unit's step count less those already passed."""
    passed: Counter[str | None] = Counter()
    pending: dict[int, int] = {}
    for step in state.steps:
        passed[step.build] += 1
        unit = state.builds.get(step.part) if step.operation.installs_unit else None
        if unit is not None:
            pending[step.operation.index] = len(unit.steps) - passed[step.part]
    return pending


def _bench_repeated(step: StepState, context: _Context) -> list[Problem]:
    if context.build(step).benches[0] is step.operation:
        return []
    return [
        Problem(
            BENCH_MISPLACED,
            "a second bench step for its sub-build: a sub-build has at most one",
            "the unit's base is named twice, so its bench setup is ambiguous",
            "keep one bench step for the sub-build and remove the others",
        )
    ]


def _bench_not_first(step: StepState, context: _Context) -> list[Problem]:
    if context.build(step).steps[0] is step.operation:
        return []
    return [
        Problem(
            BENCH_MISPLACED,
            "the bench step isn't the first step of its sub-build in record order",
            "steps of the unit come before its base is on the bench",
            "move the bench step before every other step of its sub-build",
        )
    ]


def _bench_base_unresolved(step: StepState, context: _Context) -> list[Problem]:
    if step.operation.id not in context.state.unresolved:
        return []
    return [
        Problem(
            BENCH_MISPLACED,
            "the bench step's base names no single occurrence of the assembly",
            "the unit has no base, so its bench setup can't be followed",
            "name as the base one occurrence of the record subassembly the unit builds",
        )
    ]


def _bench_base_installed(step: StepState, context: _Context) -> list[Problem]:
    if step.part not in context.build(step).installed:
        return []
    return [
        Problem(
            BENCH_MISPLACED,
            "a step of its sub-build installs the occurrence the bench step names as the base",
            "the unit's base is installed into its own unit, so the unit has no base",
            "name as the base an occurrence that no step of the sub-build installs",
        )
    ]


def _bench_not_product(step: StepState, context: _Context) -> list[Problem]:
    role = None if context.facts is None else context.facts.roles.get(step.part)
    if role is None or role is Role.product:
        return []
    return [
        Problem(
            BENCH_MISPLACED,
            "the bench step's base doesn't resolve to the product role",
            "a unit of the product is built on a base that isn't delivered",
            "name a product occurrence as the base, or correct the occurrence's role",
        )
    ]


def _bench_subassembly_unknown(step: StepState, context: _Context) -> list[Problem]:
    facts = context.facts
    if facts is None or step.operation.sub_build in facts.subassemblies:
        return []
    return [
        Problem(
            BENCH_SUBASSEMBLY_UNKNOWN,
            "the bench step's sub_build names no subassembly of the record",
            "the unit builds no subassembly, so its members and its place in the product tree are unknown",
            "set sub_build to the id of the subassembly the unit builds, or add that subassembly",
        )
    ]


def _bench_problems(step: StepState, context: _Context) -> list[Problem]:
    """FR-021: one bench per sub-build, first in it, its base one occurrence, not installed in it and a product
    occurrence, its sub_build a record subassembly."""
    return [
        *_bench_repeated(step, context),
        *_bench_not_first(step, context),
        *_bench_base_unresolved(step, context),
        *_bench_base_installed(step, context),
        *_bench_not_product(step, context),
        *_bench_subassembly_unknown(step, context),
    ]


def _unit_unknown(step: StepState, context: _Context) -> list[Problem]:
    """#334: a step installs a sub-build that no step belongs to."""
    if not step.operation.installs_unit or step.part in context.state.builds:
        return []
    return [
        Problem(
            SUB_BUILD_UNKNOWN,
            "the step installs a sub-build that no step belongs to",
            "nothing builds the unit this step puts in place",
            "give the unit's steps its sub_build key, or name an existing sub-build",
        )
    ]


def _unit_unfinished(step: StepState, context: _Context) -> list[Problem]:
    """#334: a step installs a sub-build before the unit's own last step."""
    pending = context.pending.get(step.operation.index, 0)
    if not pending:
        return []
    return [
        Problem(
            SUB_BUILD_UNFINISHED,
            f"the step installs its sub-build before {pending} of the unit's own steps",
            "the unit goes into the assembly unfinished: its later bench steps can't be done in place",
            "move the step after the last step of the sub-build it installs",
        )
    ]


def _build_name(key: str | None, own: bool) -> str:
    if key is None:
        return "the main build"
    return "its sub-build" if own else "another sub-build"


def _shared(step: StepState, context: _Context) -> list[Problem]:
    """#334: an occurrence two builds own fails at the first step of each later claimant that claims it."""
    op = step.operation
    problems = []
    for ref in _claimed(op, step.part, step.into, step.closes):
        owners = context.state.claims.get(ref, ())
        if len(owners) < 2 or owners[0] == step.build:
            continue
        if context.first_claims.get((step.build, ref)) != op.index:
            continue
        here, first = _build_name(step.build, own=True), _build_name(owners[0], own=False)
        problems.append(
            Problem(
                SUB_BUILD_SHARED,
                f"the step uses an occurrence in {here} that {first} also uses",
                f"one physical part can't be built into {len(owners)} builds",
                "keep the occurrence in one build, or add an occurrence for the other",
            )
        )
    return problems


# --------------------------------------------------------------------------- unit installation (FR-023, FR-024)


def _unit_installed_twice(step: StepState, context: _Context) -> list[Problem]:
    """#334: a unit that an earlier step already installed."""
    first = context.first_installs.get(step.part)
    if first is None or first >= step.operation.index:
        return []
    return [
        Problem(
            "assembly.installed_twice",
            "the step installs its unit, which an earlier step already installed",
            "the sequence installs the same unit twice",
            "remove the duplicate install step",
            severity="major",
        )
    ]


def _unit_nested(step: StepState, context: _Context) -> list[Problem]:
    """FR-023: a unit installed into a sub-build that is still open, one no earlier step has installed. A step of a
    sub-build after that sub-build's install is its install's `assembly.sub_build_unfinished`."""
    op = step.operation
    if not op.installs_unit or op.sub_build is None:
        return []
    installed = context.first_installs.get(op.sub_build)
    if installed is not None and installed < op.index:
        return []
    return [
        Problem(
            SUB_BUILD_NESTED,
            "the step installs a unit into a sub-build that is still open",
            "one unit goes into another on the bench, so neither build's order can be followed",
            "install the unit with a step of the build that receives the finished sub-build",
        )
    ]


def _unit_joint_end(step: StepState, context: _Context) -> list[Problem]:
    """FR-024: a joining step that installs a unit makes its joint at the unit's base, so the joint its
    `verify_joint` names has that base as its part end, the joint's child, as a step's part is the child of the
    joint it makes (the record's parent and child order). A step that names no joint of the record shows no end, so
    it fails too. Without the record's facts (a caller that isn't the validator) the end isn't judged, and the step is
    unknown (`_unit_joint_doubt`)."""
    op = step.operation
    facts = context.facts
    unit = context.state.builds.get(step.part)
    if op.kind not in JOINING or not op.installs_unit or facts is None or unit is None:
        return []
    if op.verify_joint is None or op.verify_joint not in facts.joints:
        return [
            Problem(
                SUB_BUILD_JOINT_END,
                "the step names no joint of the record, so its unit's base can't be shown to be the joint's part end",
                "the joint that holds the unit is unknown, so the unit may be joined through a member instead of its base",
                "set verify_joint to the record's joint whose child is the base occurrence of the unit the step installs",
            )
        ]
    child = facts.joint_children.get(op.verify_joint)
    if child is None or child == unit.base:
        return []
    return [
        Problem(
            SUB_BUILD_JOINT_END,
            "the joint the step verifies doesn't have its unit's base as its part end",
            "the unit is joined through one of its members instead of its base, so the joint doesn't hold the unit",
            "name as the joint's child the base occurrence of the unit the step installs",
        )
    ]


def _unit_base_absent(step: StepState, context: _Context) -> list[Problem]:
    """FR-024: the first install of a unit whose base occurrence isn't among the occurrences it moves, because an
    earlier step of the sub-build disassembled it or the unit has no base. A repeat install is
    `assembly.installed_twice`, and an existing base is `existing.base`'s, so neither is judged here."""
    op = step.operation
    unit = context.state.builds.get(step.part) if op.installs_unit else None
    if unit is None or context.first_installs.get(step.part) != op.index:
        return []
    if unit.base in context.state.existing or (unit.base is not None and unit.base in unit.moved):
        return []
    return [
        Problem(
            SUB_BUILD_BASE_ABSENT,
            "the step installs a unit whose base occurrence isn't in place in the sub-build",
            "the unit has nothing to be installed by, so its joint and placement don't hold",
            "install the unit before any step of the sub-build disassembles its base",
        )
    ]


def _unit_base_removed(step: StepState, context: _Context) -> list[Problem]:
    """FR-024: a disassemble of the base of a unit an earlier step installed, while another occurrence that install
    moved is still in place at this step."""
    if not step.operation.removes:
        return []
    found = context.unit_bases.get(step.part)
    if found is None or found[1] >= step.operation.index:
        return []
    if not any(member != step.part and member in step.present for member in found[2]):
        return []
    return [
        Problem(
            SUB_BUILD_BASE_REMOVED,
            "the step disassembles the base of an installed unit while other parts of that unit are still on it",
            "the unit's parts lose the occurrence they're built on",
            "disassemble the unit's other parts first, or don't disassemble its base",
        )
    ]


def _part_kind(step: StepState, _context: _Context) -> list[Problem]:
    """FR-024: a sub-build id as the part of a kind that installs no unit."""
    op = step.operation
    if not op.names_unit or op.kind in UNIT_INSTALLING:
        return []
    return [
        Problem(
            SUB_BUILD_PART_KIND,
            "the step's part is a sub-build id, which only a place or a joining step may install",
            "a unit is no single part, so the step can't act on it",
            "name an occurrence as the part, or install the unit with a place or a joining step",
        )
    ]


def _not_installed(step: StepState, context: _Context) -> list[Problem]:
    """#334: a sub-build that no step installs fails at its own last step."""
    if step.build is None:
        return []
    build = context.build(step)
    if build.unit_installed or build.steps[-1] is not step.operation:
        return []
    return [
        Problem(
            SUB_BUILD_NOT_INSTALLED,
            "no step installs the sub-build that this step ends",
            "the unit is built on the bench but never reaches the assembly",
            "after the sub-build's last step, add a place or joining step whose part is the sub-build id",
        )
    ]


def _unit_problems(step: StepState, context: _Context) -> list[Problem]:
    """#334's rules on a unit-installing step, then FR-023's nesting and FR-024's joint end."""
    return [
        *_unit_unknown(step, context),
        *_unit_unfinished(step, context),
        *_unit_nested(step, context),
        *_unit_joint_end(step, context),
        *_unit_base_absent(step, context),
        *_unit_base_removed(step, context),
    ]


# --------------------------------------------------------------------------- existing equipment (FR-007, FR-008)


def _names_existing(step: StepState, context: _Context) -> bool:
    """Whether a joining, close, bench, adjust, inspect or hold step's part is existing equipment."""
    kind = step.operation.kind
    refused = kind in EXISTING_REFUSED or kind in EXISTING_OPERATED_KINDS
    return refused and step.part in context.state.existing


def _installs_existing(step: StepState, context: _Context) -> bool:
    """Whether a joining, close or bench step's part is existing equipment."""
    return step.operation.kind in EXISTING_REFUSED and step.part in context.state.existing


def _existing_operated(step: StepState, context: _Context) -> list[Problem]:
    """FR-008: an adjust, an inspect or a hold whose part is existing equipment, which isn't the build's to act on."""
    if step.operation.kind not in EXISTING_OPERATED_KINDS or step.part not in context.state.existing:
        return []
    return [
        Problem(
            EXISTING_OPERATED,
            "the step names existing equipment as its part, which the build can't act on",
            "existing equipment isn't the product's, so the build doesn't adjust, inspect or hold it",
            "name a product part as the step's part",
        )
    ]


def _existing_installed(step: StepState, context: _Context) -> list[Problem]:
    """FR-008, #333's `existing.installed` narrowed: only a place or a disassemble may move existing equipment."""
    if not _installs_existing(step, context):
        return []
    return [
        Problem(
            EXISTING_INSTALLED,
            "the step joins, encloses or benches existing equipment, which only a place or a disassemble may move",
            "existing equipment is in place from the start and isn't the product's, so no joint or unit is built on it",
            "name a product part, or move the equipment with a disassemble and a later place",
        )
    ]


def _existing_base(step: StepState, context: _Context) -> list[Problem]:
    """FR-007: a bench step whose base is existing equipment. No other build's base can be: the inferred ones skip it."""
    if step.operation.kind != "bench" or step.part not in context.state.existing:
        return []
    return [
        Problem(
            EXISTING_BASE,
            "the bench step names existing equipment as its sub-build's base",
            "existing equipment stays in place, so no unit is built on it on the bench",
            "name as the base a product occurrence of the subassembly the unit builds",
        )
    ]


def _existing_member(step: StepState, context: _Context) -> list[Problem]:
    """FR-007: a sub-build step that names existing equipment would make it a member; a bench step names only its
    base, which is `existing.base`'s. An existing occurrence that a sub-build's subassembly lists stays no member
    (#334 test_existing_equipment_stays_in_the_main_build_and_off_the_bench)."""
    op = step.operation
    if step.build is None or op.kind == "bench":
        return []
    if not any(ref in context.state.existing for ref in _refs(op, step.part, step.into, step.closes)):
        return []
    return [
        Problem(
            EXISTING_MEMBER,
            "a step of a sub-build names existing equipment",
            "existing equipment stays in place and is never built on the bench, so the unit can't hold it",
            "move the step to the main build, or name a product part",
        )
    ]


def _existing_problems(step: StepState, context: _Context) -> list[Problem]:
    return [
        *_existing_base(step, context),
        *_existing_installed(step, context),
        *_existing_operated(step, context),
        *_existing_member(step, context),
    ]


def _hold_problems(op: AssemblyOperation, order: CureOrder) -> list[Problem]:
    """FR-025: each cure figure a hold carries that isn't a known fact with a datasheet source is
    `assembly.cure_unsourced`, once per figure; the text names no figure's value. A hold that doesn't surely last its
    datasheet cure time is `assembly.hold_short`. The hold's own duration is no finding: one that isn't a positive
    time leaves the step `unknown` (`_doubt`)."""
    cure = op.cure
    if cure is None:
        return []
    return [
        Problem(
            CURE_UNSOURCED,
            f"the hold's cure {name} is not a known fact with a datasheet source",
            "the hold may end before the adhesive or potting has cured: the bond can shift or fail in service",
            f"record the cure {name} from the adhesive's datasheet, with the datasheet as its source",
            severity="major",
        )
        for name in CURE_FIELDS
        if name in cure and not cure_sourced(cure[name])
    ] + _hold_short(order)


def _time_quantity(fact: Any) -> Quantity | Quantity4 | None:
    """A known, positive time fact as a quantity in the canonical time unit (spec 005 `to_canonical`), or None when it
    is not one or its conversion is not a finite number."""
    if not positive_time(fact):
        return None
    value = dict(fact["value"])
    try:
        quantity = (
            Quantity4.model_validate(value)
            if value.get("lower") is not None
            else Quantity.model_validate(value)
        )
    except ValidationError:
        return None
    canonical = to_canonical(quantity)
    return None if isinstance(canonical, Unknown) else canonical


CureOrder = tuple[Quantity | Quantity4, Quantity | Quantity4, Ordering] | Unknown | None


def _cure_order(op: AssemblyOperation) -> CureOrder:
    """The hold's duration, its datasheet cure time and how the first stands to the second (spec 005 `compare`): the
    one comparison that gives both `assembly.hold_short` and the step's outcome. None when there is no sourced cure
    time (no cure, or `assembly.cure_unsourced`'s case); UNKNOWN when either isn't a known positive time that
    converts, or `compare` gives no ordering."""
    cure = op.cure
    if cure is None or not cure_sourced(cure.get("time")):
        return None
    held, needed = _time_quantity(op.duration), _time_quantity(cure["time"])
    if held is None or needed is None:
        return Unknown(UNIT_INCOMPARABLE, UNKNOWN_CURE)
    ordering = compare(held, needed)
    if isinstance(ordering, Unknown):
        return ordering
    return held, needed, ordering


def _hours(time: Quantity | Quantity4) -> str:
    """A canonical time as hours, for the finding's text."""
    hour = unit_entry("h")
    if hour is None:  # the packaged unit table lists every unit of the contract's schema
        raise LookupError("unit h has no entry in the packaged x-units table")
    per_hour = hour.factor
    if isinstance(time, Quantity4):
        return f"{time.lower / per_hour:g} to {time.upper / per_hour:g} h"
    return f"{time.value / per_hour:g} h"


def _hold_short(order: CureOrder) -> list[Problem]:
    """FR-025, spec 005 `compare` (research R9): the hold is shorter than its datasheet cure time, or can't be shown
    to last it because their intervals overlap. An unreadable figure is no finding: it leaves the step `unknown`."""
    if order is None or isinstance(order, Unknown) or order[2] not in (Ordering.less, Ordering.overlap):
        return []
    held, needed, _ = order
    return [
        Problem(
            HOLD_SHORT,
            f"the hold lasts {_hours(held)}, the cure time is {_hours(needed)}",
            "the part leaves its fixture before it has cured: the bond can shift or fail",
            "hold for the datasheet cure time, or choose an adhesive whose datasheet cure time fits the hold",
            severity="major",
        )
    ]


def _place_unretained(step: StepState, context: _Context) -> list[Problem]:
    """FR-019: a place of a unit, or of a part that resolves to product, names its retaining steps. An open fact
    satisfies it (FR-017). Context, tooling and kit parts need none; without the part's role (a caller that isn't the
    validator) it isn't judged, and the step is unknown (`_place_doubt`)."""
    op = step.operation
    if op.retained_by is not None:
        return []
    role = None if context.facts is None else context.facts.roles.get(step.part)
    if not op.installs_unit and role is not Role.product:
        return []
    return [
        Problem(
            PLACE_UNRETAINED,
            "the place step names no step that retains what it places",
            "nothing is recorded to hold the placed part, so it can shift or fall out",
            "list the joining steps that retain it in retained_by, or record retained_by as unknown with a reason",
        )
    ]


def _retains(step: StepState, retainer: StepState, context: _Context) -> bool:
    """FR-018: `retainer` is a joining step of the place's own build, later in record order, and, in a sub-build,
    before the unit's first install."""
    op, other = step.operation, retainer.operation
    if other.kind not in JOINING or retainer.build != step.build or other.index <= op.index:
        return False
    install = None if step.build is None else context.first_installs.get(step.build)
    return install is None or other.index < install


def _place_retainers(step: StepState, context: _Context) -> list[Problem]:
    """FR-018: one problem per `retained_by` id that names no step, or a step that can't retain the place."""
    ids = step.operation.retained_by
    problems: list[Problem] = []
    for ident in ids if isinstance(ids, tuple) else ():
        retainer = context.steps_by_id.get(ident)
        if retainer is None:
            problems.append(
                Problem(
                    RETAINED_BY_UNKNOWN,
                    f"retained_by names {ident}, which is no step of the assembly",
                    "the step that holds the placed part is unknown, so nothing is shown to hold it",
                    "name the id of the joining step that retains the part",
                )
            )
        elif not _retains(step, retainer, context):
            problems.append(
                Problem(
                    RETAINED_BY_NOT_JOINING,
                    f"retained_by names {ident}, which isn't a later joining step of the place's build before "
                    "its unit is installed",
                    "the named step doesn't hold the placed part, so it can shift or fall out",
                    "name a joining step of the same build that comes later, and before the build's unit is installed",
                )
            )
    return problems


def _interface_end(
    step: StepState, context: _Context
) -> Literal["absent", "missing", "unknown", "unread"] | None:
    """FR-016: whether an interface a place cites lacks the placed part, a unit's base for a unit, at its ends:
    `absent` when every end resolves and none is it, `missing` when the record's interfaces list no interface of the
    cited id, `unknown` when an end names no occurrence (a descriptive word) and no resolved end is it, `unread` when
    the caller gave no interface facts. None when it is at an end, or when the step isn't judged: no cited interface,
    or a unit with no base."""
    op, facts = step.operation, context.facts
    if op.kind != "place" or op.interface is None:
        return None
    if facts is None or facts.interface_ends is None:
        return "unread"
    ends = facts.interface_ends.get(op.interface)
    if ends is None:
        return "missing"
    placed = unit_base(context.state, step.part) if op.names_unit else step.part
    if placed is None or facts.at_interface_end(ends, placed):
        return None
    return "absent" if ends.resolved else "unknown"


def _place_interface_missing(step: StepState, context: _Context) -> list[Problem]:
    """FR-016: one problem when the interface a place cites is in no interface of the read interfaces.yaml. It judges
    no end, so it holds for a step whose receiver names no occurrence too."""
    if _interface_end(step, context) != "missing":
        return []
    return [
        Problem(
            PLACE_INTERFACE_UNKNOWN,
            f"the interface the step cites, {step.operation.interface}, isn't in the record's interfaces",
            "no interface states the placement's fit and limits, so the step can't be checked against one",
            "cite the id of the interface between the placed part and its receiver, or add that interface",
        )
    ]


def _place_interface_end(step: StepState, context: _Context) -> list[Problem]:
    """FR-016: an interface a place cites is in the record's interfaces and, when all its ends resolve, has the
    placed part at one end."""
    end = _interface_end(step, context)
    if end == "missing":
        return _place_interface_missing(step, context)
    if end != "absent":
        return []
    return [
        Problem(
            PLACE_INTERFACE_END,
            f"the interface the step cites, {step.operation.interface}, doesn't have the placed part at either end",
            "the interface describes another pair of parts, so its fit and limits don't apply to this placement",
            "cite the interface between the placed part and its receiver, or correct the interface's ends",
        )
    ]


def _place_problems(step: StepState, context: _Context) -> list[Problem]:
    """FR-016 to FR-019 on a place step: what retains it, and the interface it cites."""
    if step.operation.kind != "place":
        return []
    return [
        *_place_unretained(step, context),
        *_place_retainers(step, context),
        *_place_interface_end(step, context),
    ]


def _problems(step: StepState, context: _Context, order: CureOrder) -> list[Problem]:
    """Every order rule on one step against its own build's state: a bench step's rules, else the pin's, then
    #334's unit rules; then a unit id's kind, a sub-build left uninstalled, existing equipment, a hold's and a place's
    own rules, and whether it shares an occurrence with another build."""
    if step.operation.kind == "bench":
        own = _bench_problems(step, context)
    else:
        own = [*_step_problems(step, context), *_unit_problems(step, context)]
    return [
        *own,
        *_part_kind(step, context),
        *_not_installed(step, context),
        *_existing_problems(step, context),
        *_hold_problems(step.operation, order),
        *_place_problems(step, context),
        *_shared(step, context),
    ]


def _step_problems(step: StepState, context: _Context) -> list[Problem]:
    """Every order rule on one step, in the prototype's order (assembly_operations.py:487-534)."""
    enclosed = _enclosed(step, context)
    return [
        *_predecessor_problems(step.operation, context.position),
        *_closed_problems(step, enclosed),
        *_into_problems(step, enclosed, context.installers),
        *_presence_problems(step, enclosed, context),
        *_closes_problems(step, context.installers),
    ]


def _unique_id(ident: str, taken: set[str]) -> str:
    """`ident`, or `ident_2`, `ident_3`... when the report already has it (`cure-left` and `cure_left` slug alike);
    the id is then taken."""
    unique, count = ident, 1
    while unique in taken:
        count += 1
        unique = f"{ident}_{count}"
    taken.add(unique)
    return unique


def _step_findings(
    op: AssemblyOperation, problems: list[Problem], obligation: str, taken: set[str]
) -> list[JsonDict]:
    """One finding per problem; an id the report already has takes a numeric suffix (`_unique_id`)."""
    subject = {"assembly_operation": op.id}
    return [
        _finding(
            _unique_id(f"{_slug(op.id)}_{problem.code.split('.')[-1]}", taken), problem, obligation, subject
        )
        for problem in problems
    ]


def _outcome(obligation: str, mine: list[JsonDict]) -> JsonDict:
    row: JsonDict = {
        "obligation": obligation,
        "outcome": "fail" if mine else "pass",
        "level": "process_planned",
        "method": ORDER_METHOD,
        "coverage": ORDER_COVERAGE,
    }
    if mine:
        row["findings"] = [f["id"] for f in mine]
    return row


def _unknown_row(obligation: str, uncertainty: str) -> JsonDict:
    return {**_outcome(obligation, []), "outcome": "unknown", "uncertainty": uncertainty}


def _place_doubt(step: StepState, context: _Context) -> str | None:
    """Why a place with no finding still can't pass: FR-019 needs the placed part's role and the caller gave none, or
    FR-016 can't tell whether the cited interface has the placed part at an end."""
    op, facts = step.operation, context.facts
    if op.retained_by is None and not op.installs_unit and (facts is None or step.part not in facts.roles):
        return UNDECIDED_PLACE_ROLE
    end = _interface_end(step, context)
    if end == "unread":
        return UNREAD_INTERFACE_ENDS
    return UNKNOWN_INTERFACE_END if end == "unknown" else None


def _unit_joint_doubt(step: StepState, context: _Context) -> str | None:
    """Why a joining step that installs a unit with no finding still can't pass: FR-024 needs the record's joints and
    the caller gave none (`_unit_joint_end` judges nothing without them)."""
    op = step.operation
    judged = op.kind in JOINING and op.installs_unit and step.part in context.state.builds
    return UNDECIDED_UNIT_JOINT_END if judged and context.facts is None else None


def _doubt(step: StepState, context: _Context, order: CureOrder) -> str | None:
    """Why a step with no finding still can't pass: a bench step whose role and subassembly facts are missing, or a
    hold whose duration isn't a known positive time (FR-025; #334 `_hold_doubt`), or whose sourced cure time can't be
    compared with it (bhn-6eef), or a place the facts given can't decide (`_place_doubt`), or a unit-installing joining
    step with no facts (`_unit_joint_doubt`). The text names no record value."""
    if step.operation.kind == "hold":
        if not positive_time(step.operation.duration):
            return UNKNOWN_HOLD
        return UNKNOWN_CURE if isinstance(order, Unknown) else None
    if step.operation.kind == "place":
        return _place_doubt(step, context)
    if step.operation.kind != "bench":
        return _unit_joint_doubt(step, context)
    facts = context.facts
    return UNDECIDED_BENCH if facts is None or step.part not in facts.roles else None


def _step_row(step: StepState, context: _Context, taken: set[str]) -> tuple[JsonDict, list[JsonDict]]:
    """One step's order outcome and its findings. A step whose references name no single occurrence still has its
    hold's own findings (the cure figures need no occurrence) and a place's cited interface missing from the read
    interfaces (no end is judged): they fail it, else it is unknown."""
    op = step.operation
    obligation = f"assembly.order@op:{op.id}"
    order = _cure_order(op)
    if op.id in context.state.unresolved and op.kind != "bench":
        problems = [*_hold_problems(op, order), *_place_interface_missing(step, context)]
        mine = _step_findings(op, problems, obligation, taken)
        if mine:
            return _outcome(obligation, mine), mine
        return _unknown_row(obligation, f"{op.id}: {context.state.unresolved[op.id]}"), []
    mine = _step_findings(op, _problems(step, context, order), obligation, taken)
    doubt = None if mine else _doubt(step, context, order)
    return (_outcome(obligation, mine) if doubt is None else _unknown_row(obligation, doubt)), mine


def _refused_builds(operations: Operations, inventory: Inventory | None) -> OrderReport | None:
    """Every step and the product unknown when a refused inventory would carry a sub-build: it may resolve a
    reference to a guess, so no build state is made from it. A record without sub-builds keeps the pin's check."""
    if inventory is None or not inventory.refused:
        return None
    if not any(op.sub_build is not None for op in operations.items):
        return None
    rows = [_unknown_row(f"assembly.order@op:{op.id}", REFUSED_BUILDS) for op in operations.items]
    rows.append(_unknown_row(PRODUCT_ORDER, REFUSED_BUILDS))
    return OrderReport(tuple(rows), ())


def check_order(
    operations: Operations, inventory: Inventory | None = None, facts: BuildFacts | None = None
) -> OrderReport:
    """`assembly.order@op:<id>` for every step, and `assembly.order@product` with an inventory (or
    `intent.assembly_operations@product` unknown when the steps are unknown): pass when the declared sequence
    is possible, else fail with its findings (assembly_operations.py:460), each step judged in its own build.
    `facts` decides a bench step's role and subassembly rules; without it a bench step with no other finding is
    unknown. OperationsError `assembly.too_large` for an inventory past the size budget (FR-055), or for steps whose
    states pass `MAX_STEP_STATE`."""
    _inventory_within_budget(inventory)
    if operations.unknown is not None:
        row = {
            "obligation": "intent.assembly_operations@product",
            "outcome": "unknown",
            "level": "process_planned",
            "method": ORDER_METHOD,
            "coverage": "no operations are recorded",
            "uncertainty": operations.unknown,
        }
        return OrderReport((row,), ())
    refused = _refused_builds(operations, inventory)
    if refused is not None:
        return refused
    state = sequence(operations, inventory, facts.existing if facts is not None else frozenset())
    context = _context(operations, state, facts)
    outcomes: list[JsonDict] = []
    findings: list[JsonDict] = []
    taken: set[str] = set()
    for step in state.steps:
        row, mine = _step_row(step, context, taken)
        outcomes.append(row)
        findings.extend(mine)
    floating: dict[str, tuple[str, ...]] = {}
    if inventory is not None:
        never = _never_installed(state, inventory, taken)
        outcomes.append(_outcome(PRODUCT_ORDER, never))
        findings.extend(never)
        floating = _floating_members(state, inventory)
    unresolved = _unresolved_steps(operations, state, inventory)
    return OrderReport(tuple(outcomes), tuple(findings), unresolved, floating)


def _unresolved_steps(
    operations: Operations, state: AssemblyState, inventory: Inventory | None
) -> tuple[str, ...]:
    """The non-bench steps whose references a usable inventory can't resolve; a refused inventory's own finding
    blocks, and a bench step's unresolved base is `assembly.bench_misplaced`."""
    if inventory is None or inventory.refused:
        return ()
    return tuple(op.id for op in operations.items if op.id in state.unresolved and op.kind != "bench")


def _sub_floating(build: Build) -> frozenset[str]:
    """The occurrences a sub-build owns that none of its steps installs and that aren't its base. Its starting own
    occurrences hold no existing one, which never floats (FR-007)."""
    return build.starting.own - {build.base}


def _floating_members(state: AssemblyState, inventory: Inventory) -> dict[str, tuple[str, ...]]:
    """Each sub-build with a floating occurrence, in build order, to those occurrences in the inventory's record
    order; one the inventory doesn't list follows, by id, so no member is dropped."""
    rank = {ident: index for index, ident in enumerate(inventory.occurrences)}
    found: dict[str, tuple[str, ...]] = {}
    for key, build in state.builds.items():
        loose = _sub_floating(build)
        if key is not None and loose:
            found[key] = tuple(sorted(loose, key=lambda ident: (rank.get(ident, len(rank)), ident)))
    return found


def _floating(state: AssemblyState) -> list[tuple[str, str | None, str]]:
    """(occurrence, its build's base, where) for every occurrence a build owns that none of its steps installs and
    that isn't its base (#334 `_never_installed`): the main build's, then each sub-build's. An existing occurrence
    never floats (FR-007)."""
    rows = [(ident, state.ground, "the assembly") for ident in sorted(state.floating)]
    for key, build in state.builds.items():
        if key is not None:
            rows += [(ident, build.base, "its sub-build") for ident in sorted(_sub_floating(build))]
    return rows


def _never_installed(state: AssemblyState, inventory: Inventory, taken: set[str]) -> list[JsonDict]:
    """A finding per occurrence of the inventory that no step of its build installs and that is not its build's
    one base: it would pass as a second base, but nothing says where it comes from (assembly_operations.py:548;
    per build, #334). The base of a build is never `never_installed`."""
    found: list[JsonDict] = []
    for occurrence_id, ground, where in _floating(state):
        occurrence = inventory.occurrences[occurrence_id]
        known = inventory.occurrences.get(ground) if ground is not None else None
        base = known.ref if known is not None else "none"
        subject: JsonDict = {"PN": occurrence.pn}
        if occurrence.explicit:
            subject["occurrence"] = occurrence.ref
        ident = _unique_id(f"{_slug(occurrence_id)}_never_installed", taken)
        ref = occurrence.ref
        problem = Problem(
            "assembly.never_installed",
            f"no operation installs {ref}, and {where} has one base (the base is {base})",
            f"{ref} is in {where} but the sequence never puts it in place, so it floats "
            f"beside the base and {where} cannot be built as recorded",
            f"add the installing operation for {ref}, or remove the occurrence from {where}",
        )
        found.append(_finding(ident, problem, PRODUCT_ORDER, subject))
    return found


# --------------------------------------------------------------------------- validate

# The validate message and action of each pin rule: fixed text, as the OrderReport's text quotes step ids and
# parts. The step is the finding's subject and its pointer.
VALIDATE_TEXT = types.MappingProxyType(
    {
        "assembly.predecessor_unknown": (
            "a predecessor of the step names no operation",
            "name an existing operation as the predecessor, or remove it",
        ),
        "assembly.order_impossible": (
            "the step comes before one of its predecessors in the sequence",
            "move the step after its predecessors, or correct its predecessors",
        ),
        "assembly.closed_before_install": (
            "the step reaches a part that an earlier close step encloses",
            "install the part before the close step, or give it an access path the close step doesn't close",
        ),
        "assembly.into_absent": (
            "the step's receiving part isn't in place at this step",
            "install the receiving part before the step",
        ),
        "assembly.installed_twice": (
            "the step installs an occurrence that is already in place",
            "remove the duplicate step, or disassemble the occurrence first",
        ),
        "assembly.part_absent": (
            "the step needs a part that isn't in place at this step",
            "install the part before the step",
        ),
        HOLD_SHORT: (
            "the hold is shorter than its datasheet cure time, or can't be shown to last it",
            "hold for the datasheet cure time, or choose an adhesive whose datasheet cure time fits the hold",
        ),
        STEP_REFERENCE: (
            "the step names a part, a receiver or a closed part that resolves to no single occurrence of the assembly",
            "name an occurrence by its @id, or a PN the assembly places exactly once",
        ),
        PLACE_UNRETAINED: (
            "the place step names no step that retains what it places",
            "list the joining steps that retain it in retained_by, or record retained_by as unknown with a reason",
        ),
        RETAINED_BY_UNKNOWN: (
            "a retained_by id of the place step names no step",
            "name the id of the joining step that retains the part",
        ),
        RETAINED_BY_NOT_JOINING: (
            "a retained_by id of the place step names no later joining step of its build before its unit is installed",
            "name a joining step of the same build that comes later, and before the build's unit is installed",
        ),
        PLACE_INTERFACE_END: (
            "the interface the place step cites doesn't have the placed part at either end",
            "cite the interface between the placed part and its receiver, or correct the interface's ends",
        ),
        PLACE_INTERFACE_UNKNOWN: (
            "the interface the place step cites isn't in the record's interfaces",
            "cite the id of the interface between the placed part and its receiver, or add that interface",
        ),
    }
)
# The build and existing-equipment rules, whose OrderReport text already names no record value.
VALUE_FREE = frozenset(
    (
        BENCH_MISPLACED,
        BENCH_SUBASSEMBLY_UNKNOWN,
        SUB_BUILD_UNKNOWN,
        SUB_BUILD_UNFINISHED,
        SUB_BUILD_SHARED,
        SUB_BUILD_NOT_INSTALLED,
        SUB_BUILD_NESTED,
        SUB_BUILD_PART_KIND,
        SUB_BUILD_JOINT_END,
        SUB_BUILD_BASE_ABSENT,
        SUB_BUILD_BASE_REMOVED,
        EXISTING_BASE,
        EXISTING_MEMBER,
        EXISTING_INSTALLED,
        EXISTING_OPERATED,
        CURE_UNSOURCED,
    )
)
UNLISTED_TEXT = ("the step breaks an assembly order rule", "correct the step against the declared sequence")
NEVER_INSTALLED = "assembly.never_installed"
# A sub-build's floating occurrence in validate: fixed text, the sub-build the finding's subject only.
SUB_BUILD_FLOATING = (
    "an occurrence of the sub-build is neither its base nor installed by any of its steps, so it floats beside the base",
    "add the sub-build step that installs the occurrence, or remove the occurrence from the sub-build's subassembly",
)


def _step_finding(step: str, code: str, text: tuple[str, str], position: Mapping[str, int]) -> Finding:
    """The producer finding of an order rule about the step `step`: fixed text, at the step's pointer."""
    message, action = text
    return error(
        code, ASSEMBLY, message, pointer=pointer("operations", position[step]), subject=step, action=action
    )


def _validate_text(item: Mapping[str, Any]) -> tuple[str, str]:
    """The message and action validate gives a producer finding: fixed text, never a record value."""
    code = item["code"]
    if code in VALUE_FREE:
        return item["measured"]["text"], item["remedy"]
    return VALIDATE_TEXT.get(code, UNLISTED_TEXT)


def _explicit_entries(assembly: Mapping[str, Any]) -> dict[str, str]:
    """The pointer of each explicit occurrence id's first entry under `occurrences`, as role_checks points."""
    entries: dict[str, str] = {}
    for index, raw in enumerate(assembly.get("occurrences") or []):
        if isinstance(raw, Mapping) and isinstance(raw.get("id"), str):
            entries.setdefault(raw["id"], pointer("occurrences", index))
    return entries


def _implicit_entries(assembly: Mapping[str, Any]) -> dict[str, str]:
    """The pointer of each part number's first entry in a subassembly's `parts` list, in record order: the entry
    of the implicit occurrence the inventory makes of it."""
    entries: dict[str, str] = {}
    for index, raw in enumerate(assembly.get("subassemblies") or []):
        parts = raw.get("parts") if isinstance(raw, Mapping) else None
        for position, pn in enumerate(parts or []):
            if isinstance(pn, str):
                entries.setdefault(pn, pointer("subassemblies", index, "parts", position))
    return entries


def _member_pointer(
    ident: str, inventory: Inventory | None, explicit: Mapping[str, str], implicit: Mapping[str, str]
) -> str | None:
    """The pointer of the entry that declares occurrence `ident`, or None when none is found."""
    occurrence = inventory.occurrences.get(ident) if inventory is not None else None
    if occurrence is None:
        return None
    return (explicit if occurrence.explicit else implicit).get(ident)


def _floating_findings(
    assembly: Mapping[str, Any], operations: Operations, report: OrderReport, inventory: Inventory | None
) -> list[Finding]:
    """One `assembly.never_installed` per floating member of a sub-build (FR-023), sub-build in build order and
    member in record order: the sub-build is the subject, and the pointer is the member's own entry, under
    `occurrences` for an explicit occurrence or in a subassembly's `parts` list for an implicit one. A member with
    no entry found falls back to the `sub_build` key of its sub-build's first step in record order, where the
    sub-build starts, so it still gets its finding."""
    first: dict[str, int] = {}
    for op in operations.items:
        if op.sub_build is not None:
            first.setdefault(op.sub_build, op.index)
    explicit, implicit = _explicit_entries(assembly), _implicit_entries(assembly)
    message, action = SUB_BUILD_FLOATING
    return [
        error(
            NEVER_INSTALLED,
            ASSEMBLY,
            message,
            pointer=_member_pointer(ident, inventory, explicit, implicit)
            or pointer("operations", first[key], "sub_build"),
            subject=key,
            action=action,
        )
        for key, members in report.floating_builds.items()
        for ident in members
    ]


def validator_findings(
    assembly: Mapping[str, Any], inventory: Inventory | None, facts: BuildFacts | None = None
) -> list[Finding]:
    """The order findings validate gives: one error per producer finding about a step, and one
    `assembly.step_reference` per step whose references a usable inventory can't resolve, each at assembly.yaml
    and that step's pointer with fixed text; then one `assembly.never_installed` per floating member of a
    sub-build, the sub-build its subject and the member's entry its pointer; or one error when the steps cannot be normalized. The main build's
    `assembly.never_installed` findings stay in the OrderReport: as at the pin, they reach the user through a
    producer packet and the evidence assessment (NeverInstalledPacketTests). `facts` decides the bench rules."""
    try:
        operations = normalize(assembly)
    except OperationsError as problem:
        return [error(problem.code, ASSEMBLY, str(problem), subject=problem.subject)]
    position = {op.id: op.index for op in operations.items}
    try:
        report = check_order(operations, inventory, facts)
    except OperationsError as problem:  # the walk's states past MAX_STEP_STATE
        return [error(problem.code, ASSEMBLY, str(problem))]
    steps = [
        _step_finding(step, item["code"], _validate_text(item), position)
        for item in report.findings
        if (step := item["subject"].get("assembly_operation")) in position
    ]
    steps += [
        _step_finding(step, STEP_REFERENCE, VALIDATE_TEXT[STEP_REFERENCE], position)
        for step in report.unresolved
        if step in position
    ]
    steps.sort(key=lambda finding: position[finding.subject or ""])
    return [*steps, *_floating_findings(assembly, operations, report, inventory)]


# --------------------------------------------------------------------------- declared interference (FR-030)


@dataclass(frozen=True)
class DeclaredInterference:
    """One pair of occurrences a `heat_set` step declares interference between: the step's part and its receiver, as
    occurrence ids.

    The Phase 4 interference check (spec 31) reads these pairs beside the interface fits (RULE-39): a placed part's
    fit comes from the interface the step cites, and the step declares only that this pair interferes."""

    step: str
    part: str
    into: str


def unit_base(state: AssemblyState, unit: str) -> str | None:
    """The base occurrence of the sub-build `unit`, as the build state resolves it (FR-021), else None. A base its
    bench step names comes only from a resolved occurrence reference: a bench part that is a bare id such as `mag-a`
    is never resolved, so it gives no base, even when an occurrence has that id."""
    build = state.builds.get(unit)
    if build is None or any(op.names_unit or op.id in state.unresolved for op in build.benches[:1]):
        return None
    return build.base


def _interference_pair(
    step: StepState, state: AssemblyState, inventory: Inventory
) -> DeclaredInterference | None:
    """The pair a `heat_set` step declares, or None when its part or receiver isn't exactly one occurrence."""
    op = step.operation
    if op.kind != "heat_set" or step.into is None or op.id in state.unresolved:
        return None
    part = unit_base(state, step.part) if op.names_unit else step.part
    if part is None or part not in inventory.occurrences or step.into not in inventory.occurrences:
        return None
    if op.names_unit and part not in state.builds[step.part].moved:
        return None
    return DeclaredInterference(op.id, part, step.into)


def declared_interference(
    assembly: Mapping[str, Any], inventory: Inventory, facts: BuildFacts | None = None
) -> tuple[DeclaredInterference, ...]:
    """The occurrence pairs whose interference the steps declare, in step order (spec 006 FR-030): each `heat_set`
    step's `part` and `into`. A sub-build id as the part stands for its unit's base occurrence (the unit's `Build.base`).
    `place`, `bench`, `hold`, `fasten` and every other kind declare none: a placed part's fit comes from the interface
    it cites.

    Fails closed. A refused or over-budget inventory gives none, and so do steps that can't be normalized. A
    `heat_set` whose part or `into` doesn't resolve to exactly one occurrence gives no pair, never a guessed one; validate
    blocks that step already: `assembly.step_reference` for a reference that names no single occurrence, and
    `assembly.sub_build_unknown` for a sub-build id that names no sub-build. A unit with no base occurrence in the
    inventory gives no pair either; its bench step's `assembly.bench_misplaced` blocks the one case a record can state.
    A unit whose base isn't among the occurrences its first install moved gives none either (an earlier step of the
    sub-build disassembled the base): validate blocks it with `assembly.sub_build_base_absent` at the installing step.
    `facts` gives the existing occurrences, as validate gives them to `sequence`: an existing base is never moved, so
    its unit gives no pair, and validate blocks it with `existing.base`.
    The Phase 4 interference check (spec 31) reads the pairs beside the interface fits (RULE-39)."""
    if inventory.refused:
        return ()
    try:
        state = sequence(normalize(assembly), inventory, facts.existing if facts is not None else frozenset())
    except OperationsError:
        return ()
    pairs = (_interference_pair(step, state, inventory) for step in state.steps)
    return tuple(pair for pair in pairs if pair is not None)


# --------------------------------------------------------------------------- place steps' retention (FR-020)

EXEMPT_ROLES = frozenset((Role.context, Role.tooling, Role.kit))


@dataclass(frozen=True)
class Placement:
    """What FR-020 reads of one `place` step. `retained_by` is the step's own statement: its ids, an open fact or
    None. `retainers` are the ids among them that FR-018 accepts. `held` is the occurrence the step holds in place: its
    part, or a unit's base. `role` is that occurrence's resolved role, None for a unit or when roles weren't given."""

    retained_by: tuple[str, ...] | Mapping[str, Any] | None
    retainers: tuple[str, ...]
    held: str | None
    role: Role | None

    @property
    def exempt(self) -> bool:
        """Whether the step is an exempt placement: no retainer stated, and a context, tooling or kit part."""
        return self.retained_by is None and self.role in EXEMPT_ROLES


def _placement(step: StepState, context: _Context, state: AssemblyState) -> Placement:
    op = step.operation
    ids = op.retained_by if isinstance(op.retained_by, tuple) else ()
    accepted = tuple(
        ident
        for ident in ids
        if (retainer := context.steps_by_id.get(ident)) is not None and _retains(step, retainer, context)
    )
    held = unit_base(state, step.part) if op.names_unit else step.part
    facts = context.facts
    role = None if facts is None or op.names_unit else facts.roles.get(step.part)
    return Placement(op.retained_by, accepted, held, role)


def placements(
    assembly: Mapping[str, Any], inventory: Inventory, facts: BuildFacts | None = None
) -> Mapping[str, Placement]:
    """Each `place` step id -> its Placement (spec 006 FR-020), as the build state resolves it. `facts` gives the
    roles and the existing occurrences, as validate gives them to `sequence`.

    Fails closed: a refused or over-budget inventory, steps that can't be normalized, and a place step whose
    references don't resolve give no entry, so no retainer is accepted and no part is held."""
    if inventory.refused:
        return {}
    try:
        operations = normalize(assembly)
        state = sequence(operations, inventory, facts.existing if facts is not None else frozenset())
    except OperationsError:
        return {}
    context = _context(operations, state, facts)
    return {
        step.operation.id: _placement(step, context, state)
        for step in state.steps
        if step.operation.kind == "place" and _holds_something(step, state, inventory)
    }


def _holds_something(step: StepState, state: AssemblyState, inventory: Inventory) -> bool:
    """Whether a place step resolves and, when it places a unit, the unit's base is an inventoried occurrence: a
    place naming a sub-build that doesn't exist holds nothing, so it gets no entry (FR-021)."""
    op = step.operation
    if op.id in state.unresolved:
        return False
    return not op.names_unit or unit_base(state, step.part) in inventory.occurrences


# --------------------------------------------------------------------------- tool envelopes (FR-053, FR-054)

ENVELOPE_PART_UNKNOWN = "assembly.envelope_part_unknown"
ENVELOPE_CONFLICT = "assembly.envelope_conflict"


Unplaced = Literal["incomplete_ancestry", "unresolved_part", "ambiguous_part", "unknown_unit"]


@dataclass(frozen=True)
class EnvelopePlacement:
    """One `tool_access` entry's envelope placement: the step and the entry's index in that step's `tool_access`,
    the operated occurrence's id, and its composed placement (outermost first; an empty chain is the identity).
    `placement` is None, and `unplaced` says why, when the entry can't be placed: None means unknown, never the
    identity. `occurrence` is empty then, unless the occurrence is known (an incomplete ancestry)."""

    step: str
    entry: int
    tool: str
    occurrence: str
    placement: ComposedPlacement | None
    unplaced: Unplaced | None = None


def _envelope_entry_findings(op: AssemblyOperation, inventory: Inventory) -> list[Finding]:
    """FR-053 on one step: each `tool_access` entry that cites a part the record doesn't hold, or both an
    `envelope` and an `envelope_part`. Fixed text: the part number and the tool name stay out of it."""
    found: list[Finding] = []
    for number, tool in enumerate(tool for tool in op.tools if tool.declared):
        if tool.envelope_part is not None and tool.envelope_part not in inventory.part_numbers:
            at = pointer("operations", op.index, "tool_access", number, "envelope_part")
            message = "the tool_access entry's envelope_part names no part of the record"
            action = "name a part number the record holds, or use envelope"
            found.append(
                error(ENVELOPE_PART_UNKNOWN, ASSEMBLY, message, pointer=at, subject=op.id, action=action)
            )
        if tool.envelope_part is not None and tool.envelope is not None:
            at = pointer("operations", op.index, "tool_access", number)
            message = "the tool_access entry has both envelope and envelope_part"
            action = "keep one of envelope and envelope_part"
            found.append(
                error(ENVELOPE_CONFLICT, ASSEMBLY, message, pointer=at, subject=op.id, action=action)
            )
    return found


def envelope_findings(assembly: Mapping[str, Any], inventory: Inventory) -> list[Finding]:
    """`assembly.envelope_part_unknown` and `assembly.envelope_conflict` (FR-053), in step order. Steps that can't
    be normalized, or an inventory past the size budget, give none here: `validator_findings` reports them."""
    if inventory.too_large:
        return []
    try:
        operations = normalize(assembly)
    except OperationsError:
        return []
    return [found for op in operations.items for found in _envelope_entry_findings(op, inventory)]


def _operated(op: AssemblyOperation, state: AssemblyState, inventory: Inventory) -> Occurrence | Unplaced:
    """The occurrence the step operates (FR-054); else why none.

    A step that installs a unit operates the unit's base as `_unit_base` resolves it: a bench part that is a bare id
    such as `mag-a` gives no base. Any other part is an occurrence reference."""
    if op.installs_unit:
        if op.part not in state.builds:
            return "unknown_unit"
        base_id = unit_base(state, op.part)
        base = None if base_id is None else inventory.occurrences.get(base_id)
        return "unresolved_part" if base is None else base
    found = inventory.resolve(op.part)
    if isinstance(found, Occurrence):
        return found
    several = not op.part.startswith("@") and len(inventory.of(op.part)) > 1
    return "ambiguous_part" if several else "unresolved_part"


def _placed_entry(
    op: AssemblyOperation, number: int, tool: Tool, operated: Occurrence | Unplaced, inventory: Inventory
) -> EnvelopePlacement:
    if isinstance(operated, str):
        return EnvelopePlacement(op.id, number, tool.name, "", None, operated)
    chain = inventory.placements.get(operated.id)
    if chain is None or operated.id in inventory.incomplete_ancestry:
        return EnvelopePlacement(op.id, number, tool.name, operated.id, None, "incomplete_ancestry")
    return EnvelopePlacement(op.id, number, tool.name, operated.id, chain)


def envelope_placements(assembly: Mapping[str, Any], inventory: Inventory) -> tuple[EnvelopePlacement, ...]:
    """Each `tool_access` entry's operated occurrence and its placement in the assembly frame (FR-054).

    Frame contract. A tool envelope's geometry is in the model frame of the step's operated part, its `part` or a
    sub-build's base occurrence, at the engaged pose; a project-part envelope (`envelope_part`) is that part's
    geometry in its own model frame, placed the same way. The engaged pose is where the geometry is authored
    relative to the operated part, so it adds no transform. The placement returned is exactly the operated
    occurrence's composed placement (FR-012) at its installed pose, taken from the inventory unchanged: a step's
    `path` offsets and its `approach` (in the receiving part's model frame, as `direction` is) don't change it.
    This function only returns it; the Phase 4 access check applies it to the geometry.

    Fail closed: a refused inventory, or one past the size budget, gives no entries (`()`); so do steps that can't
    be normalized; validate blocks those. Otherwise every declared `tool_access` entry comes back exactly once, and
    `placement` None means unknown for any consumer, with `unplaced` the reason: `incomplete_ancestry` (a
    subassembly above the operated occurrence names a missing parent, so its chain is partial), `unresolved_part`,
    `ambiguous_part` (a bare PN placed several times) or `unknown_unit` (a sub-build id no step builds). An
    unknown unit fails `assembly.sub_build_unknown`. The part-number and occurrence cases usually fail
    `assembly.step_reference`; where a kind has its own part rule, that rule reports instead, as
    `assembly.sub_build_part_kind` does for an `adjust` whose part names nothing and for a unit whose bench part is a
    bare id."""
    if inventory.refused:
        return ()
    try:
        operations = normalize(assembly)
        state = sequence(operations, inventory)
    except OperationsError:
        return ()
    found: list[EnvelopePlacement] = []
    for op in operations.items:
        declared = [tool for tool in op.tools if tool.declared]
        operated = _operated(op, state, inventory) if declared else "unresolved_part"
        found += (_placed_entry(op, n, tool, operated, inventory) for n, tool in enumerate(declared))
    return tuple(found)


# --------------------------------------------------------------------------- access plan


@dataclass(frozen=True)
class AccessRequest:
    """What a geometric access check of one step needs (assembly_operations.py:575): the operated occurrence
    (`part`), the one that travels (`moving`, None when the step moves no part) and its direction in the
    `frame` occurrence's model frame, the tools, and the occurrences present at that state as obstacles (the
    moving part and its receiver excluded for the part path; the operated part excluded for the tools).
    `path` is the declared insertion path (receiver frame), None for the default straight line along
    `direction`. `unknown` lists what keeps reach unknown."""

    operation: AssemblyOperation
    part: str
    frame: str
    direction: Vec | None
    path_obstacles: frozenset[str]
    tool_obstacles: frozenset[str]
    tools: tuple[Tool, ...]
    unknown: tuple[str, ...]
    path: tuple[Vec, ...] | None = None

    @property
    def moving(self) -> str | None:
        """The occurrence that travels: the part of a joining, close or disassemble step, else None."""
        return self.part if travels(self.operation) else None

    @property
    def removal(self) -> bool:
        """Whether the part path runs away from the receiver (along direction): a disassemble."""
        return self.operation.removes


def travels(op: AssemblyOperation) -> bool:
    """Whether the step moves its part along a path: a joining step, a place, a close or a disassemble."""
    return op.kind in JOINING or op.kind in ("place", "close", "disassemble")


def _tool_unknowns(tool: Tool) -> list[str]:
    if not tool.declared:
        return [f"tool {tool.name!r} is a name only: its reach and envelope are unknown"]
    unknown = []
    if tool.envelope_artifact is None:
        unknown.append(f"tool {tool.name!r} has no sourced envelope solid: its reach is unknown")
    if tool.approach is None:
        unknown.append(f"tool {tool.name!r} has no approach direction")
    return unknown


def _access_unknowns(op: AssemblyOperation, state: AssemblyState) -> tuple[str, ...]:
    unknown: list[str] = []
    if travels(op) and op.direction is None:
        unknown.append(f"{op.id} has no direction: its part path is unknown")
    if op.id in state.unresolved:
        unknown.append(state.unresolved[op.id])
    for tool in op.tools:
        unknown.extend(_tool_unknowns(tool))
    return tuple(unknown)


def access_plan(
    operations: Operations, inventory: Inventory | None = None, existing: frozenset[str] = frozenset()
) -> tuple[AccessRequest, ...]:
    """One AccessRequest per step, from the declared sequence (assembly_operations.py:589). `existing` names the
    existing occurrences, as validate gives them to `sequence` (`BuildFacts.existing`): each is in place from the start
    of every build, a sub-build's included, so it is an obstacle of every step it isn't removed before (FR-007).
    OperationsError `assembly.too_large` for an inventory past the size budget (FR-055)."""
    _inventory_within_budget(inventory)
    state = sequence(operations, inventory, existing)
    requests = []
    for step in state.steps:
        op = step.operation
        after = set(step.present) | ({step.part} if op.installs else set())
        path_obstacles = frozenset(after - {step.part} - ({step.into} if step.into else set()))
        request = AccessRequest(
            op,
            step.part,
            step.into or step.part,
            op.direction,
            path_obstacles,
            frozenset(after - {step.part}),
            op.tools,
            _access_unknowns(op, state),
            op.path,
        )
        requests.append(request)
    return tuple(requests)


# --------------------------------------------------------------------------- summary


def _tool_row(tool: Tool) -> JsonDict:
    artifact = tool.envelope_artifact
    row: JsonDict = {
        "name": tool.name,
        "declared": tool.declared,
        "reach_known": tool.reach_known,
        "envelope": None if artifact is None else artifact[0],
    }
    if tool.envelope_part is not None:
        # A project part's built geometry (FR-053): `envelope` is null for it.
        row["envelope_part"] = tool.envelope_part
    return row


def _plain(value: Any) -> Any:
    """A record fact as plain JSON values: its read-only mappings and tuples as dicts and lists."""
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _hold_row(op: AssemblyOperation) -> JsonDict:
    """A hold's orientation, duration and cure as the record states them, each only when present; empty for any
    other kind (assembly_operations.py `_hold_summary`)."""
    row: JsonDict = {}
    if op.orientation is not None:
        row["orientation"] = list(op.orientation)
    if op.duration is not None:
        row["duration"] = _plain(op.duration)
    if op.cure is not None:
        row["cure"] = _plain(op.cure)
    return row


def _membership_row(op: AssemblyOperation) -> JsonDict:
    """The step's sub-build, its retaining steps (their ids, or the record's open fact with its reason) and its written
    instructions, each only when the record states it (FR-017, FR-021, FR-024)."""
    row: JsonDict = {}
    if op.sub_build is not None:
        row["sub_build"] = op.sub_build
    if op.retained_by is not None:
        row["retained_by"] = _plain(op.retained_by)
    if "instructions" in op.raw:
        row["instructions"] = _plain(op.raw["instructions"])
    return row


def _summary_row(op: AssemblyOperation) -> JsonDict:
    """One step's row: its set text fields, then its direction and path, then a hold's orientation, duration and
    cure, then its non-empty lists, then its sub_build, retained_by and instructions, then its tools, in the pin's key order (assembly_operations.py:825)."""
    row: JsonDict = {"id": op.id, "kind": op.kind, "part": op.part}
    texts = {
        "into": op.into,
        "interface": op.interface,
        "acceptance": op.acceptance,
        "verify_joint": op.verify_joint,
        "inspection": op.inspection,
        "fixture": op.fixture,
    }
    row.update({key: value for key, value in texts.items() if value is not None})
    if op.direction is not None:
        row["direction"] = list(op.direction)
    if op.path is not None:
        row["path"] = [list(point) for point in op.path]
    row.update(_hold_row(op))
    lists = {
        "features": op.features,
        "predecessors": op.predecessors,
        "closes": op.closes,
        "consumables": op.consumables,
    }
    row.update({key: list(value) for key, value in lists.items() if value})
    row.update(_membership_row(op))
    if op.tools:
        row["tools"] = [_tool_row(tool) for tool in op.tools]
    return row


def summary(operations: Operations) -> list[JsonDict]:
    """The normalized semantics as JSON, for drawing recipes and guide provenance (assembly_operations.py:825)."""
    return [_summary_row(op) for op in operations.items]
