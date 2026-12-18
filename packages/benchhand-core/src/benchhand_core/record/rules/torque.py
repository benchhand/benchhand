# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Torque paths (FR-019): from the parts stage on, every revolute declares its torque, a fixed joint inside a drive
train declares it too, a fixed joint that transmits names its `torque_path`, a hardware torque path names parts
that resolve, and a `weld`, `braze` or `solder` path has its joining operation (FR-020): an operation on the route
of either joined part whose kind equals the path type. A joined part whose part.yaml didn't read, or that has no
part record, has a finding of its own, so a path with no joining operation on the other part is not reported
twice (FR-026). A decision a torque path cites is checked with every other decision reference, in rules/decisions.py.

A drive train starts at every revolute whose torque isn't `none`, declared `transmitted` or undeclared, and follows
the fixed joints from the revolute's child. A joint whose parent or child doesn't resolve already has
`assembly.joint_reference`, so these rules skip it (FR-026).

A finding names the joint by its id. A rejected `parts` reference is quoted once, cut to the quote bound (FR-040).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from benchhand_contracts.models.record.assembly_schema import Torque, Type, Type2
from benchhand_contracts.models.record.common_schema import FactUnknown, Stage
from benchhand_contracts.validation import quoted

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, info, pointer
from benchhand_core.record.limits import ENTRIES
from benchhand_core.record.model import Assembly, Part
from benchhand_core.record.rules import run_limits
from benchhand_core.record.rules.assembly import TOO_LARGE_REASON, Inventory, Joint, Occurrence
from benchhand_core.record.store import RecordRead

ASSEMBLY = documents.ASSEMBLY.path
FROM_STAGE = Stage.parts
STAGES = list(Stage)
# Torque path types that are a separate piece of hardware, which must be a modelled occurrence.
HARDWARE = frozenset({Type2.key, Type2.set_screw, Type2.pin})
# Torque path types made by a joining operation; the route operation's `kind` equals the type's name.
JOINING = frozenset({Type2.weld, Type2.braze, Type2.solder})

UNDECLARED = "assembly.torque_undeclared"
MISSING = "assembly.torque_path_missing"
PART = "assembly.torque_path_part"
JOINING_CODE = "assembly.torque_path_joining"
CHECK = "torque-path check"
QUOTE_MAX_CHARS = ENTRIES["record.quote_max_chars"].default
"""The most characters of a quote a finding shows: the default of the registry's entry ``record.quote_max_chars``."""
REFUSED_REASON = (
    f"{ASSEMBLY} has an occurrence, subassembly or model-frame fault, so a joint end may resolve to a guess"
)


@dataclass(frozen=True)
class _Link:
    """A joint whose parent and child both resolve, with its place in the joints list."""

    index: int
    joint: Joint
    parent: Occurrence
    child: Occurrence


def _error(code: str, message: str, subject: str, *parts: str | int) -> Finding:
    return error(code, ASSEMBLY, message, pointer=pointer(*parts), subject=subject)


def _links(joints: list[Joint], placed: Inventory) -> list[_Link]:
    """The joints whose two ends resolve; any other has `assembly.joint_reference` and no torque finding."""
    links: list[_Link] = []
    for index, joint in enumerate(joints):
        parent, child = placed.resolve(joint.parent), placed.resolve(joint.child)
        if isinstance(parent, Occurrence) and isinstance(child, Occurrence):
            links.append(_Link(index, joint, parent, child))
    return links


def _drive_train(links: list[_Link]) -> set[int]:
    """The index of every fixed joint downstream of a revolute whose torque isn't `none`. Each occurrence is
    walked once, so a loop of fixed joints ends."""
    fixed_from: dict[str, list[_Link]] = {}
    for link in links:
        if link.joint.type is Type.fixed:
            fixed_from.setdefault(link.parent.id, []).append(link)
    pending = [
        link.child.id
        for link in links
        if link.joint.type is Type.revolute and link.joint.torque is not Torque.none
    ]
    seen: set[str] = set()
    train: set[int] = set()
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        for link in fixed_from.get(node, []):
            train.add(link.index)
            pending.append(link.child.id)
    return train


def _declaration(link: _Link, in_train: bool) -> list[Finding]:
    """The torque declaration a revolute, or a fixed joint in a drive train, owes, and the path a transmitting
    fixed joint owes."""
    joint, where = link.joint, ("joints", link.index)
    if joint.type is Type.revolute and joint.torque is None:
        message = f"{joint.id} turns {link.child.ref} but declares no torque: declare `transmitted` or `none`"
        return [_error(UNDECLARED, message, joint.id, *where)]
    if joint.type is not Type.fixed:
        return []
    if joint.torque is None and in_train:
        message = f"{joint.id} is fixed inside a drive train but declares no torque: declare `transmitted` or `none`"
        return [_error(UNDECLARED, message, joint.id, *where)]
    if joint.torque is Torque.transmitted and joint.torque_path is None:
        message = f"{joint.id} transmits torque without a `torque_path`: name what carries it"
        return [_error(MISSING, message, joint.id, *where)]
    return []


def _mentions(assembly: Assembly) -> Counter[str]:
    """How often each PN is named by a subassembly's `parts` or by an explicit occurrence. The inventory keeps the
    first of a PN listed twice, so only these counts show that a PN names one occurrence."""
    names = Counter(pn for subassembly in assembly.subassemblies for pn in subassembly.parts or [])
    names.update(occurrence.pn for occurrence in assembly.occurrences or [])
    return names


def _quote(ref: str) -> str:
    """`ref` as JSON text within the quote bound in force, ending in `…` when cut (FR-040)."""
    bound = run_limits.quote_max_chars(QUOTE_MAX_CHARS)
    text = quoted(ref) or ""
    return text if len(text) <= bound else text[: max(bound - 1, 0)] + "…"


def _fault(ref: str, placed: Inventory, mentions: Counter[str]) -> str | None:
    """Why `ref` names no single modelled occurrence, or None when it does."""
    if not ref.startswith("@") and mentions[ref] > 1:
        return "names more than one occurrence"
    return (
        None if isinstance(placed.resolve(ref), Occurrence) else "does not resolve to a modelled occurrence"
    )


def _path_parts(link: _Link, placed: Inventory, mentions: Counter[str]) -> list[Finding]:
    """Why a torque path's hardware is not modelled: the first reference that is no single occurrence, quoted
    within the bound, and a count of the others."""
    joint, path = link.joint, link.joint.torque_path
    if path is None:
        return []
    where = ("joints", link.index, "torque_path")
    faults = [(ref, why) for ref in path.parts or [] if (why := _fault(ref, placed, mentions)) is not None]
    if faults:
        ref, why = faults[0]
        more = f" (and {len(faults) - 1} more)" if len(faults) > 1 else ""
        message = f"{joint.id} torque_path: parts {_quote(ref)} {why}{more}"
        return [_error(PART, message, joint.id, *where)]
    if path.type in HARDWARE and not path.parts:
        message = f"{joint.id} torque_path: a {path.type.value} needs `parts` naming the modelled hardware occurrences"
        return [_error(PART, message, joint.id, *where)]
    return []


def _route_kinds(part: Part) -> set[str]:
    """The kinds of a part's route operations; none when its intent or route is absent or unknown."""
    route = part.intent.route if part.intent is not None else None
    if route is None or isinstance(route, FactUnknown):
        return set()
    return {operation.kind.root for operation in route.root}


def _joining(link: _Link, parts: dict[str, Part]) -> list[Finding]:
    """The finding for a joining path with no operation of its kind on either joined part's route. A joined part
    with no readable part record might hold the operation, and has its own finding, so the rule stays silent."""
    path = link.joint.torque_path
    if path is None or path.type not in JOINING:
        return []
    joined = [link.parent.pn, link.child.pn]
    if any(pn not in parts for pn in joined):
        return []
    if any(path.type.value in _route_kinds(parts[pn]) for pn in joined):
        return []
    message = (
        f"{link.joint.id} torque_path: a {path.type.value} needs a {path.type.value} operation on the route of "
        f"{link.parent.pn} or {link.child.pn}"
    )
    return [_error(JOINING_CODE, message, link.joint.id, "joints", link.index, "torque_path")]


def _skip(path: str, why: str) -> list[Finding]:
    return [info("record.check_skipped", path, f"{CHECK} skipped: {why}")]


def _not_run(read: RecordRead, placed: Inventory | None) -> list[Finding] | None:
    """The one skip finding, or none, when the check can't run; None when it can. The stage gate comes first, so
    nothing is said before the parts stage. The reader keeps its own finding for an unreadable document."""
    product = documents.PRODUCT.path
    if read.product is None:
        if read.assembly is None or not read.assembly.joints:
            return []
        return _skip(product, f"{product} doesn't read, so the record's stage is unknown")
    if STAGES.index(read.product.flow.stage) < STAGES.index(FROM_STAGE):
        return []
    if read.assembly is None or placed is None:
        return _skip(ASSEMBLY, f"{ASSEMBLY} doesn't read, so no joint is known")
    if not read.assembly.joints:
        return []
    if placed.refused:
        return _skip(ASSEMBLY, TOO_LARGE_REASON if placed.too_large else REFUSED_REASON)
    return None


def check(read: RecordRead, placed: Inventory | None) -> list[Finding]:
    """The torque findings on assembly.yaml from the parts stage on; `placed` is the assembly's inventory, or None
    when assembly.yaml did not read."""
    skipped = _not_run(read, placed)
    if skipped is not None or read.assembly is None or placed is None:
        return skipped or []
    links = _links(read.assembly.joints, placed)
    train = _drive_train(links)
    mentions = _mentions(read.assembly)
    findings: list[Finding] = []
    for link in links:
        findings.extend(_declaration(link, link.index in train))
        findings.extend(_path_parts(link, placed, mentions))
        findings.extend(_joining(link, read.parts))
    return findings
