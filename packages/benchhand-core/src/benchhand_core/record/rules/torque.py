# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Torque paths (FR-019): from the parts stage on, every revolute declares its torque, a fixed joint inside a drive
train declares it too, a fixed joint that transmits names its `torque_path`, and a hardware torque path names parts
that resolve. A decision a torque path cites is checked with every other decision reference, in rules/decisions.py.

A drive train starts at every revolute whose torque isn't `none`, declared `transmitted` or undeclared, and follows
the fixed joints from the revolute's child. A joint whose parent or child doesn't resolve already has
`assembly.joint_reference`, so these rules skip it (FR-026).

A finding names the joint by its id and never quotes another record text (FR-040).
"""

from __future__ import annotations

from dataclasses import dataclass

from benchhand_contracts.models.record.assembly_schema import Torque, Type, Type2
from benchhand_contracts.models.record.common_schema import Stage

from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, error, info, pointer
from benchhand_core.record.rules.assembly import TOO_LARGE_REASON, Inventory, Joint, Occurrence
from benchhand_core.record.store import RecordRead

ASSEMBLY = documents.ASSEMBLY.path
FROM_STAGE = Stage.parts
STAGES = list(Stage)
# Torque path types that are a separate piece of hardware, which must be a modelled occurrence.
HARDWARE = frozenset({Type2.key, Type2.set_screw, Type2.pin})

UNDECLARED = "assembly.torque_undeclared"
MISSING = "assembly.torque_path_missing"
PART = "assembly.torque_path_part"
CHECK = "torque-path check"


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


def _path_parts(link: _Link, placed: Inventory) -> list[Finding]:
    """Why a torque path's hardware is not modelled."""
    joint, path = link.joint, link.joint.torque_path
    if path is None:
        return []
    where = ("joints", link.index, "torque_path")
    missing = [ref for ref in path.parts or [] if not isinstance(placed.resolve(ref), Occurrence)]
    if missing:
        message = f"{joint.id} torque_path: parts {', '.join(missing)} do not resolve to one modelled occurrence each"
        return [_error(PART, message, joint.id, *where)]
    if path.type in HARDWARE and not path.parts:
        message = f"{joint.id} torque_path: a {path.type.value} needs `parts` naming the modelled hardware occurrences"
        return [_error(PART, message, joint.id, *where)]
    return []


def _skipped(read: RecordRead, placed: Inventory) -> list[Finding]:
    """One `record.check_skipped` when the stage is unknown or assembly.yaml is past its size budget."""
    if read.product is None:
        message = f"{CHECK} skipped: {documents.PRODUCT.path} doesn't read, so the record's stage is unknown"
        return [info("record.check_skipped", documents.PRODUCT.path, message)]
    if placed.too_large:
        message = f"{CHECK} skipped: {TOO_LARGE_REASON}, so no joint end resolves"
        return [info("record.check_skipped", ASSEMBLY, message)]
    return []


def check(read: RecordRead, placed: Inventory | None) -> list[Finding]:
    """The torque findings on assembly.yaml from the parts stage on; `placed` is the assembly's inventory, or None
    when assembly.yaml did not read."""
    if read.assembly is None or placed is None or not read.assembly.joints:
        return []
    if read.product is None or placed.too_large:
        return _skipped(read, placed)
    if STAGES.index(read.product.flow.stage) < STAGES.index(FROM_STAGE):
        return []
    links = _links(read.assembly.joints, placed)
    train = _drive_train(links)
    findings: list[Finding] = []
    for link in links:
        findings.extend(_declaration(link, link.index in train))
        findings.extend(_path_parts(link, placed))
    return findings
