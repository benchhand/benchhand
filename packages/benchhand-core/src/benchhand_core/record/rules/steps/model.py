# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kinds, the step and state types, and the order problem types of assembly steps (see `record.rules.assembly_steps`)."""

from __future__ import annotations

import re
import types
from collections.abc import Iterable, Iterator, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import Any

from benchhand_core.record import documents
from benchhand_core.record.rules.step_fields import RULES as STEP_RULES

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


# --------------------------------------------------------------------------- build state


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
    enclosed ones (occurrence -> the step whose `closes` enclosed it). `part`, `into` and `closes` are resolved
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
    ]  # after its last step: each enclosed occurrence -> the step whose `closes` encloses it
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
    # The steps whose part names no single occurrence: they change no build state and retain nothing (bhn-la0f7).
    unplaced: frozenset[str] = frozenset()


Resolved = tuple[AssemblyOperation, str, str | None, tuple[str, ...]]


# --------------------------------------------------------------------------- order problems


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


def unit_base(state: AssemblyState, unit: str) -> str | None:
    """The base occurrence of the sub-build `unit`, as the build state resolves it (FR-021), else None. A base its
    bench step names comes only from a resolved occurrence reference: a bench part that is a bare id such as `mag-a`
    is never resolved, so it gives no base, even when an occurrence has that id."""
    build = state.builds.get(unit)
    if build is None or any(op.names_unit or op.id in state.unresolved for op in build.benches[:1]):
        return None
    return build.base
