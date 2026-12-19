# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The row `assembly-bench-unit` (IR-005, spec 006 FR-021, FR-023, FR-024 and FR-031): a prototype record's
`bench` step opens a unit built apart, and record version 3 keys that unit to a record subassembly.

The membership walk goes through the steps in record order:

- a `bench` step opens a unit, with its `part` as the unit's base and first member;
- a later step joins an open unit when its `into` is a member (its `part` then becomes a member), or when it has
  no `into` and its `part` is a member;
- a step whose `part` is an open unit's base and whose `into` is outside the unit installs the unit and closes it.

A step's `part` and `into` are read as the occurrences they name (`sub_build_record`), so `PN-0001` and `@body`
that name one occurrence are one member. A step that names no occurrence, or more than one, while a unit is open
refuses the file: the walk can't tell whether it joins the unit.

Each unit then gets a key, `sub_build`, that names a record subassembly: one that holds exactly the unit's members,
else a child subassembly written for it (parent: the subassembly that holds the base), which takes the members from
the subassemblies that list them. A member moves only when the subassembly it leaves gives it what the child's
parent gives it (placements, role and context group), so its composed placement, role and context stay as they
were; else the file is refused. A member never moves out of a subassembly with `final_assembly: true` (FR-013
makes its direct members meaningful): that refuses the file too, though a subassembly that holds exactly the
unit's members, marked or not, is keyed as it is. Every step of the unit gets `sub_build`, and the step that installs the unit takes
the key as its `part`. The joints stay as they are: a joining install's joint has the base at its part end, which
is what FR-024 asks. A bench step that already has a `sub_build` is a unit converted before, and the walk skips it,
so the row changes nothing on its own output. A file where some bench steps have a `sub_build` and others don't is
one the user has begun to key by hand: the row leaves it as it is, and the row `assembly-bench-sub-build`
(`hand_edits.py`) asks for the rest of the hand edit.

The row converts only what it can prove keeps the record, and refuses the rest, leaving the file as it was:

- a file with any YAML anchor (&) or alias (*): an alias's marks are those of the node it names, so a splice
  located through one can land in another entry;
- a file with a bench step whose root or step mapping has a merge key (<<): the walk reads a step's own keys,
  and one that comes in through the merge key would be missed (`migrate.unsupported_layout`);
- a file with a line break written as a bare carriage return (\\r not followed by \\n): the splices find lines
  by \\n (`migrate.unsupported_layout`);
- an installer that is not a `place` or a joining kind (`rules/assembly_steps.py`, UNIT_INSTALLING): a `close`
  can install an occurrence, never a sub-build.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from yaml.nodes import ScalarNode, SequenceNode

from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.formats import FormatError, parse_yaml
from benchhand_core.record.migrate.rule import Rewrite
from benchhand_core.record.migrate.sub_build_record import UnitRecord
from benchhand_core.record.migrate.yaml_edit import (
    ANY,
    MERGE_KEY,
    Document,
    LayoutError,
    Target,
    entry,
    value_of,
    yaml_string,
)
from benchhand_core.record.rules.assembly_steps import UNIT_INSTALLING

KEY = re.compile(r"^[a-z][a-z0-9_-]*$")
BENCH_SUFFIX = "-bench"
STR_TAG = "tag:yaml.org,2002:str"
SUB_BUILD = "sub_build"
BLOCK_FIX = "Move the unit's members into their own subassembly by hand, then migrate again."
MERGE_FIX = (
    "Write the keys of the merge key (<<) out in full in each step that uses it, then delete the merge key, "
    "then migrate again."
)
MERGE_TAG = "tag:yaml.org,2002:merge"
BARE_CR = re.compile(r"\r(?!\n)")
BARE_CR_FIX = "Write the file's line breaks as \\n or \\r\\n, then migrate again."
ALIAS_FIX = (
    "Expand the YAML anchors (&) and aliases (*) of this file by hand, writing each shared value out in full "
    "where it is used, then migrate again."
)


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
    part: str | None  # the canonical reference of the occurrence it names
    into: str | None
    keyed: bool  # it has a sub_build already
    unresolved: bool = False  # its part or into names no occurrence, or more than one

    @property
    def at(self) -> str:
        return pointer(*self.target.steps)


@dataclass
class _Unit:
    """One unit built apart: its bench step, its members in the order they joined, its steps and its installer."""

    bench: _Step
    base: str
    members: dict[str, _Step] = field(default_factory=dict)  # each member, and the step it joined in
    steps: list[_Step] = field(default_factory=list)
    installer: _Step | None = None


def _read_step(document: Document, target: Target, record: UnitRecord) -> _Step:
    raw = (_text(target, "part"), _text(target, "into"))
    part, into = (None if ref is None else record.resolve(ref) for ref in raw)
    unresolved = (raw[0] is not None and part is None) or (raw[1] is not None and into is None)
    keyed = document.has(target, SUB_BUILD)
    return _Step(target, _text(target, "id"), _text(target, "kind"), part, into, keyed, unresolved)


def _read_steps(document: Document, record: UnitRecord) -> list[_Step]:
    return [
        _read_step(document, target, record)
        for target in document.mappings_at(("operations", ANY))
        if isinstance(target.steps[-1], int)
    ]


@dataclass
class _Walk:
    units: list[_Unit] = field(default_factory=list)
    nested: list[tuple[_Step, _Unit, _Unit]] = field(
        default_factory=list
    )  # the step, its unit, the open unit
    unresolved: list[_Step] = field(default_factory=list)  # a bench step, or one while a unit is open


def _open(unit_steps: list[_Unit], step: _Step, walk: _Walk) -> None:
    assert step.part is not None  # the caller checked
    unit = _Unit(step, step.part, {step.part: step}, [step])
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
            home.members.setdefault(step.part, step)


def _walk(steps: list[_Step]) -> _Walk:
    walk = _Walk()
    open_units: list[_Unit] = []
    for step in steps:
        if step.keyed:
            continue
        if step.unresolved and (open_units or step.kind == "bench"):
            walk.unresolved.append(step)
        elif step.kind == "bench" and step.id is not None and step.part is not None:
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
    parent: str | None = None  # the child's parent: the subassembly that holds the base


@dataclass
class _Names:
    steps: set[str]
    occurrences: set[str]
    subassemblies: dict[str, _Subassembly]
    record: UnitRecord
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
    return _Planned(unit, key, True, names.record.subassembly_of(unit.base)), None


def _unresolved(path: str, walk: _Walk) -> list[Finding]:
    return [
        _refusal(
            path,
            "migrate.sub_build_reference",
            step,
            "this step's part or into names no occurrence, or one placed more than once, so it can't be told "
            "whether the step belongs to an open bench unit",
            "Name the occurrence as @id or by a PN placed once, then migrate again.",
        )
        for step in walk.unresolved
    ]


def _moved_change(record: UnitRecord, member: str, parent: str | None) -> str | None:
    """What moving `member` into a child of `parent` would change, or None when it keeps all it inherits."""
    source = record.subassembly_of(member)
    before = None if source is None else record.frame(source)
    after = None if parent is None else record.frame(parent)
    if before is None or after is None:
        return "composed placement, which can't be worked out"
    changed = [
        what
        for what, old, new in (
            ("composed placement", before.placements, after.placements),
            ("role", before.role, after.role),
            ("context group", before.context_group, after.context_group),
        )
        if old != new
    ]
    return " and ".join(changed) or None


def _move_refusal(path: str, plan: _Planned, member: str, step: _Step, record: UnitRecord) -> Finding | None:
    """The refusal of moving `member` into the new child of `plan`, or None when the move keeps the record."""
    source = record.subassembly_of(member)
    if source is not None and record.definitions[source].get("final_assembly") is True:
        message = (
            f"moving {member} into the new subassembly {plan.key} would take it out of {source}, which has "
            "final_assembly: true"
        )
        fix = (
            f"Keep {member} in {source}: move the unit's other members into a subassembly by hand, or build "
            "the unit in the main build, then migrate again."
        )
        return _refusal(path, "migrate.sub_build_final_assembly", step, message, fix)
    change = _moved_change(record, member, plan.parent)
    if change is None:
        return None
    message = (
        f"moving {member} into the new subassembly {plan.key} under {plan.parent} would change its {change}"
    )
    return _refusal(path, "migrate.sub_build_move", step, message, BLOCK_FIX)


def _moves(path: str, planned: list[_Planned], record: UnitRecord) -> list[Finding]:
    """A refusal for each member a new child would take out of a `final_assembly` subassembly, or whose
    placement, role or context would change."""
    return [
        refusal
        for plan in planned
        if plan.child
        for member, step in plan.unit.members.items()
        if (refusal := _move_refusal(path, plan, member, step, record)) is not None
    ]


def _installers(path: str, walk: _Walk) -> list[Finding]:
    """A refusal for each unit whose inferred install is a kind that can't install a sub-build (FR-024)."""
    findings: list[Finding] = []
    for unit in walk.units:
        step = unit.installer
        if step is None or step.kind in UNIT_INSTALLING:
            continue
        message = (
            f"this {step.kind} step would install the unit of {unit.bench.id}, but only a place or a joining "
            "step can install a sub-build"
        )
        fix = (
            f"Install the unit of {unit.bench.id} with a place or joining step before this one, or build it in "
            "the main build, then migrate again."
        )
        findings.append(_refusal(path, "migrate.sub_build_installer", step, message, fix))
    return findings


def _aliases(path: str, document: Document, text: str) -> list[Finding]:
    """The refusal of a file with any YAML anchor (and so any alias): the row edits no such file."""
    if not document.anchored:
        return []
    line = text.count("\n", 0, document.anchored[0]) + 1
    message = (
        f"the file has a YAML anchor (&) at line {line}, and the row converts no file with anchors or "
        "aliases (*): a splice located through an alias can land in another entry"
    )
    return [error("migrate.sub_build_alias", path, message, action=ALIAS_FIX)]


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
    findings = _unresolved(path, walk) + _nested(path, walk) + _installers(path, walk)
    for unit in walk.units:
        plan, refusal = _plan_unit(path, unit, names)
        if plan is not None:
            planned.append(plan)
        if refusal is not None:
            findings.append(refusal)
    return planned, findings + _moves(path, planned, names.record)


# --- editing ----------------------------------------------------------------------------------------------


def _child_entry(plan: _Planned) -> dict[str, object]:
    members = list(plan.unit.members)
    entry: dict[str, object] = {"id": plan.key, "title": f"Unit built on the bench around {plan.unit.base}"}
    if plan.parent is not None:
        entry["parent"] = plan.parent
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
    entries = [_child_entry(plan) for plan in children]
    document.append_items(root, "subassemblies", entries, newline)


def _key_steps(document: Document, planned: list[_Planned], newline: str) -> None:
    for plan in planned:
        for step in plan.unit.steps:
            document.insert_after(step.target, "kind", SUB_BUILD, yaml_string(plan.key), newline)
        if plan.unit.installer is not None:
            document.replace_text(plan.unit.installer.target, "part", plan.key)


def _hand_keyed(steps: list[_Step]) -> bool:
    """Some bench steps have a `sub_build` and some don't: the user has begun the hand edit."""
    keyed = {step.keyed for step in steps if step.kind == "bench"}
    return keyed == {True, False}


def _has_unkeyed_bench(data: Any) -> bool:
    """Whether the record, read with its merge keys resolved, has a bench step without a `sub_build`: the only
    case the row would edit."""
    operations = data.get("operations") if isinstance(data, dict) else None
    return isinstance(operations, list) and any(
        isinstance(step, dict) and step.get("kind") == "bench" and "sub_build" not in step for step in operations
    )


def _merge_entry(mapping: Any) -> int | None:
    """The index of a merge entry in `mapping`: a key spelled `<<`, or any key tagged as a YAML merge."""
    return next(
        (
            index
            for index, (key, _value) in enumerate(mapping.value)
            if getattr(key, "tag", None) == MERGE_TAG or getattr(key, "value", None) == MERGE_KEY
        ),
        None,
    )


def _refuse_merge_keys(document: Document, data: Any) -> None:
    """Refuse a file with a bench step whose root or step mapping has a merge key (<<): the walk reads each
    step's own keys, and a kind, part or sub_build that comes in through a merge key would be missed."""
    if not _has_unkeyed_bench(data):
        return
    targets = (document.root_target(), *document.mappings_at(("operations", ANY)))
    for target in targets:
        index = None if target is None else _merge_entry(target.mapping)
        if target is not None and index is not None:
            raise LayoutError(
                (*target.steps, str(target.mapping.value[index][0].value)),
                "this mapping has a YAML merge key (<<), and the row converts no file whose steps use one",
                MERGE_FIX,
            )


def _refuse_bare_cr(text: str) -> None:
    """Refuse a file with a line break written as a bare carriage return: the splices find lines by \\n."""
    found = BARE_CR.search(text)
    if found is not None:
        line = len(re.findall(r"\r\n?|\n", text[: found.start()])) + 1
        message = (
            f"line {line} ends in a bare carriage return (\\r), a line break the row's splices can't place"
        )
        raise LayoutError((), message, BARE_CR_FIX)


def bench_sub_build(path: str, text: str) -> Rewrite:
    """Key each bench unit to a record subassembly (see the module text); a refusal leaves the text as it was."""
    document = Document.parse(text)
    try:
        data = parse_yaml(text)
        record = UnitRecord.read(data)
    except FormatError as problem:
        raise LayoutError((), f"the file doesn't read as a record: {problem}", BLOCK_FIX) from problem
    _refuse_merge_keys(document, data)
    read = _read_steps(document, record)
    if _hand_keyed(read):
        return Rewrite(text)
    walk = _walk(read)
    if not walk.units and not walk.nested and not walk.unresolved:
        return Rewrite(text)
    _refuse_bare_cr(text)
    aliases = _aliases(path, document, text)
    if aliases:
        return Rewrite(text, tuple(aliases))
    steps = {step.id for step in read if step.id is not None}
    subassemblies = _read_subassemblies(document)
    by_id = {sub.id: sub for sub in subassemblies if sub.id}
    names = _Names(steps, _occurrence_ids(document), by_id, record)
    planned, refusals = _plan(path, walk, names)
    if refusals:
        return Rewrite(text, tuple(refusals))
    newline = "\r\n" if "\r\n" in text else "\n"
    _key_steps(document, planned, newline)
    _write_children(document, planned, subassemblies, newline)
    return Rewrite(document.result())
