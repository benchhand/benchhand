# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The row `assembly-bench-sub-build` (IR-005, spec 006 FR-021, FR-023, FR-024 and FR-031): a prototype record's
`bench` step opens a unit built apart, and record version 3 keys that unit to a record subassembly.

The membership walk goes through the steps in record order:

- a `bench` step opens a unit, with its `part` as the unit's base and first member;
- a later step joins an open unit when its `into` is a member (its `part` then becomes a member), or when it has
  no `into` and its `part` is a member;
- a step whose `part` is an open unit's base and whose `into` is outside the unit installs the unit and closes it.

Each unit then gets a key, `sub_build`, that names a record subassembly: one that holds exactly the unit's members,
else a child subassembly written for it (parent: the subassembly that holds the base), which takes the members from
the subassemblies that list them. Every step of the unit gets `sub_build`, and the step that installs the unit takes
the key as its `part`. The joints stay as they are: a joining install's joint has the base at its part end, which
is what FR-024 asks. A bench step that already has a `sub_build` is a unit converted before, and the walk skips it,
so the row changes nothing on its own output.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from yaml.nodes import ScalarNode, SequenceNode

from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.migrate.rule import Rewrite
from benchhand_core.record.migrate.yaml_edit import ANY, Document, LayoutError, Target, value_of

KEY = re.compile(r"^[a-z][a-z0-9_-]*$")
BENCH_SUFFIX = "-bench"
STR_TAG = "tag:yaml.org,2002:str"
SUB_BUILD = "sub_build"
BLOCK_FIX = "Move the unit's members into their own subassembly by hand, then migrate again."


# --- reading ----------------------------------------------------------------------------------------------


def _text(target: Target, key: str) -> str | None:
    """The text of `key`'s scalar value in `target`, or None when it holds no text."""
    node = value_of(target.mapping, key)
    return node.value if isinstance(node, ScalarNode) and node.tag == STR_TAG else None


@dataclass
class _Step:
    target: Target
    id: str | None
    kind: str | None
    part: str | None
    into: str | None
    keyed: bool  # it has a sub_build already

    @property
    def at(self) -> str:
        return pointer(*self.target.steps)


@dataclass
class _Unit:
    """One unit built apart: its bench step, its members in the order they joined, its steps and its installer."""

    bench: _Step
    base: str
    members: dict[str, None] = field(default_factory=dict)
    steps: list[_Step] = field(default_factory=list)
    installer: _Step | None = None


def _read_steps(document: Document) -> list[_Step]:
    return [
        _Step(
            target,
            _text(target, "id"),
            _text(target, "kind"),
            _text(target, "part"),
            _text(target, "into"),
            document.has(target, SUB_BUILD),
        )
        for target in document.mappings_at(("operations", ANY))
        if isinstance(target.steps[-1], int)
    ]


@dataclass
class _Walk:
    units: list[_Unit] = field(default_factory=list)
    nested: list[tuple[_Step, _Unit, _Unit]] = field(
        default_factory=list
    )  # the step, its unit, the open unit


def _open(unit_steps: list[_Unit], step: _Step, walk: _Walk) -> None:
    assert step.part is not None  # the caller checked
    unit = _Unit(step, step.part, {step.part: None}, [step])
    walk.units.append(unit)
    unit_steps.append(unit)


def _home(open_units: list[_Unit], step: _Step) -> _Unit | None:
    """The open unit a step belongs to: the one that has its `into`, else, with no `into`, the one that has its
    `part`."""
    if step.into is not None:
        return next((unit for unit in open_units if step.into in unit.members), None)
    return next((unit for unit in open_units if step.part in unit.members), None)


def _installs(open_units: list[_Unit], step: _Step) -> _Unit | None:
    """The open unit whose base the step puts somewhere outside the unit."""
    if step.part is None or step.into is None:
        return None
    unit = next((unit for unit in open_units if unit.base == step.part), None)
    return unit if unit is not None and step.into not in unit.members else None


def _place(open_units: list[_Unit], step: _Step, walk: _Walk) -> None:
    installed = _installs(open_units, step)
    home = _home(open_units, step)
    if installed is not None:
        if home is not None:
            walk.nested.append((step, installed, home))
        installed.installer = step
        open_units.remove(installed)
    elif home is not None:
        home.steps.append(step)
        if step.part is not None:
            home.members.setdefault(step.part)


def _walk(steps: list[_Step]) -> _Walk:
    walk = _Walk()
    open_units: list[_Unit] = []
    for step in steps:
        if step.keyed:
            continue
        if step.kind == "bench" and step.id is not None and step.part is not None:
            _open(open_units, step, walk)
        else:
            _place(open_units, step, walk)
    return walk


@dataclass
class _Subassembly:
    target: Target
    id: str | None
    parts: tuple[str, ...]
    occurrences: tuple[str, ...]

    @property
    def members(self) -> frozenset[str]:
        return frozenset((*self.parts, *self.occurrences))


def _items(target: Target, key: str) -> tuple[str, ...]:
    node = value_of(target.mapping, key)
    if not isinstance(node, SequenceNode):
        return ()
    return tuple(item.value for item in node.value if isinstance(item, ScalarNode))


def _read_subassemblies(document: Document) -> list[_Subassembly]:
    return [
        _Subassembly(target, _text(target, "id"), _items(target, "parts"), _items(target, "occurrences"))
        for target in document.mappings_at(("subassemblies", ANY))
    ]


def _occurrence_ids(document: Document) -> set[str]:
    targets = document.mappings_at(("occurrences", ANY))
    return {found for target in targets if (found := _text(target, "id")) is not None}


# --- planning ---------------------------------------------------------------------------------------------


def unit_id(bench: str) -> str:
    """The default key of the unit a bench step opens: the step's id without `-bench`, then `-unit`. A one-letter
    tag that leads the id, the test project's `s-`, moves to the end after it: `s-collar-bench` gives
    `collar-unit-s`."""
    name = bench.removesuffix(BENCH_SUFFIX)
    tag, dash, rest = name.partition("-")
    if dash and len(tag) == 1 and rest:
        return f"{rest}-unit-{tag}"
    return f"{name}-unit"


@dataclass
class _Planned:
    unit: _Unit
    key: str
    child: bool  # a subassembly is written for it


@dataclass
class _Names:
    steps: set[str]
    occurrences: set[str]
    subassemblies: dict[str, _Subassembly]
    used: dict[str, _Unit] = field(default_factory=dict)


def _refusal(path: str, code: str, step: _Step, message: str, action: str) -> Finding:
    return error(code, path, message, pointer=step.at, action=action)


def _child_key(path: str, unit: _Unit, names: _Names) -> tuple[str | None, Finding | None]:
    """The key written for a new child subassembly, or the refusal that stops it."""
    bench = unit.bench
    key = unit_id(bench.id or "")
    if not KEY.match(key):
        return None, _refusal(
            path,
            "migrate.sub_build_id_invalid",
            bench,
            f"the key {key!r} derived from the bench step's id is not a lowercase name",
            "Add a sub_build to the bench step and to every step of its unit by hand, naming a subassembly, "
            "then migrate again.",
        )
    if key in names.steps or key in names.occurrences:
        what = "a step" if key in names.steps else "an occurrence"
        return None, _refusal(
            path,
            "migrate.sub_build_id_clash",
            bench,
            f"the key {key} derived for this bench step's unit is also the id of {what}",
            f"Rename {what} {key}, then migrate again.",
        )
    if key in names.subassemblies or key in names.used:
        return None, _taken(path, bench, key)
    return key, None


def _taken(path: str, bench: _Step, key: str) -> Finding:
    return _refusal(
        path,
        "migrate.sub_build_id_taken",
        bench,
        f"the key {key} for this bench step's unit is already the key of another subassembly or unit",
        f"Rename the subassembly {key}, or give one of the bench steps another id, then migrate again.",
    )


def _plan_unit(path: str, unit: _Unit, names: _Names) -> tuple[_Planned | None, Finding | None]:
    exact = next(
        (sub for sub in names.subassemblies.values() if sub.members == frozenset(unit.members)), None
    )
    if exact is not None and exact.id is not None:
        if exact.id in names.used:
            return None, _taken(path, unit.bench, exact.id)
        names.used[exact.id] = unit
        return _Planned(unit, exact.id, False), None
    key, refusal = _child_key(path, unit, names)
    if key is None:
        return None, refusal
    names.used[key] = unit
    return _Planned(unit, key, True), None


def _nested(path: str, walk: _Walk) -> list[Finding]:
    return [
        _refusal(
            path,
            "migrate.sub_build_nested",
            step,
            f"this step installs the unit of {unit.bench.id} into {home.bench.id}'s unit, which is still open",
            "Finish the outer unit's own steps and install the inner unit after them, or build the inner unit "
            "in the main build, then migrate again.",
        )
        for step, unit, home in walk.nested
    ]


def _plan(path: str, walk: _Walk, names: _Names) -> tuple[list[_Planned], list[Finding]]:
    planned: list[_Planned] = []
    findings = _nested(path, walk)
    for unit in walk.units:
        plan, refusal = _plan_unit(path, unit, names)
        if plan is not None:
            planned.append(plan)
        if refusal is not None:
            findings.append(refusal)
    return planned, findings


# --- editing ----------------------------------------------------------------------------------------------


def _child_entry(plan: _Planned, subassemblies: list[_Subassembly]) -> dict[str, object]:
    members = list(plan.unit.members)
    parent = next((sub.id for sub in subassemblies if plan.unit.base in sub.members and sub.id), None)
    entry: dict[str, object] = {"id": plan.key, "title": f"Unit built on the bench around {plan.unit.base}"}
    if parent is not None:
        entry["parent"] = parent
    parts = [member for member in members if not member.startswith("@")]
    occurrences = [member for member in members if member.startswith("@")]
    if parts:
        entry["parts"] = parts
    if occurrences:
        entry["occurrences"] = occurrences
    return entry


def _leave(document: Document, sub: _Subassembly, moved: frozenset[str]) -> None:
    """Take `moved` out of one subassembly's lists; a list left empty goes, and a subassembly left with no
    member is refused."""
    gone = {
        key: frozenset(item for item in items if item in moved)
        for key, items in (("parts", sub.parts), ("occurrences", sub.occurrences))
    }
    kept = {
        "parts": len(sub.parts) - len(gone["parts"]),
        "occurrences": len(sub.occurrences) - len(gone["occurrences"]),
    }
    if not any(kept.values()):
        raise LayoutError(
            sub.target.steps, f"moving the unit's members would leave subassembly {sub.id} empty", BLOCK_FIX
        )
    for key, items in gone.items():
        if items and kept[key]:
            document.remove_items(sub.target, key, items)
        elif items:
            document.remove_entries(sub.target, (key,))


def _write_children(
    document: Document, planned: list[_Planned], subassemblies: list[_Subassembly], newline: str
) -> None:
    children = [plan for plan in planned if plan.child]
    root = document.root_target()
    if not children or root is None:
        return
    moved = frozenset(member for plan in children for member in plan.unit.members)
    for sub in subassemblies:
        if sub.members & moved:
            _leave(document, sub, moved)
    entries = [_child_entry(plan, subassemblies) for plan in children]
    document.append_items(root, "subassemblies", entries, newline)


def _key_steps(document: Document, planned: list[_Planned], newline: str) -> None:
    for plan in planned:
        for step in plan.unit.steps:
            document.insert_after(step.target, "kind", SUB_BUILD, plan.key, newline)
        if plan.unit.installer is not None:
            document.replace_value(plan.unit.installer.target, "part", plan.key)


def bench_sub_build(path: str, text: str) -> Rewrite:
    """Key each bench unit to a record subassembly (see the module text); a refusal leaves the text as it was."""
    document = Document.parse(text)
    walk = _walk(_read_steps(document))
    if not walk.units and not walk.nested:
        return Rewrite(text)
    steps = {step.id for step in _read_steps(document) if step.id is not None}
    subassemblies = _read_subassemblies(document)
    names = _Names(steps, _occurrence_ids(document), {sub.id: sub for sub in subassemblies if sub.id})
    planned, refusals = _plan(path, walk, names)
    if refusals:
        return Rewrite(text, tuple(refusals))
    newline = "\r\n" if "\r\n" in text else "\n"
    _key_steps(document, planned, newline)
    _write_children(document, planned, subassemblies, newline)
    return Rewrite(document.result())
