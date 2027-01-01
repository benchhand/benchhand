# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The loaders of the v8 project files: read under the cap, parse, judge against the contract, give the model
(design-v8.4 §2, representable or not; bead bhn-yxm1r.4).

A loader never raises and never writes. It gives a :class:`Loaded`, and the two kinds of bad input are told apart
by what it holds:

- *Unrepresentable:* the file can't be one document per key. A read refusal (``record.missing``,
  ``record.path_refused``, ``record.too_large``, ``record.unreadable``) or a parse error (``save.invalid``, with
  the line and column) leaves ``document`` and ``model`` ``None``. A named save is refused and a draft keeps the
  bytes.
- *Representable but wrong:* the file parses and breaks its contract. ``document`` is kept, ``model`` is ``None``,
  and each failure is a ``record.schema`` finding at its JSON pointer, with the line and column of the nearest key
  the file names. The save goes ahead and records the failure. A rule the schema can't state, as that a side's
  limits in ``interfaces.toml`` run from the lower deviation up to the upper (``interface.limits_unordered``), is
  held the same way once the model loads, with a finding that says how to fix it.

A decision is a Markdown file whose TOML front matter sits between ``+++`` lines (design-v8.4 §1). Its findings
name the line in the file, and ``body`` is the Markdown that follows, verbatim."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding, violations
from benchhand_contracts.models.project.assembly_schema import AssemblyFile
from benchhand_contracts.models.project.decision_schema import DecisionFile
from benchhand_contracts.models.project.flow_schema import FlowFile
from benchhand_contracts.models.project.interfaces_schema import InterfacesFile
from benchhand_contracts.models.project.machines_schema import ProjectMachines
from benchhand_contracts.models.project.materials_schema import MaterialsFile
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import ContractViolation
from pydantic import BaseModel, ValidationError

from benchhand_core.config.lines import MAX_DEPTH, KeyPath, Position, depth_over, key_positions, locate
from benchhand_core.project.read import read_text
from benchhand_core.project.toml import SAVE_INVALID, parse_toml
from benchhand_core.record.errors import described
from benchhand_core.record.finding import error, pointer

RECORD_SCHEMA = "record.schema"
CONTRACTS = contract_id("project/")
FRONT_MATTER = re.compile(r"\A\+\+\+\r?\n(?P<front>(?:.*?\n)?)\+\+\+(?:\r?\n|\Z)(?P<body>.*)\Z", re.DOTALL)


@dataclass(frozen=True)
class Refusal:
    """A rule the contract can't state, broken at ``pointer``: its finding code, what is wrong and how to fix it."""

    code: str
    pointer: str
    message: str
    action: str


@dataclass(frozen=True)
class FileKind[T: BaseModel]:
    """One kind of project file: the published contract that judges it, the generated model it loads to, and the rules
    the contract can't state, which a valid model is then held to."""

    schema_id: str
    model: type[T]
    rules: Callable[[T], list[Refusal]] | None = None


LIMITS_UNORDERED = "interface.limits_unordered"


def _unordered_limits(interfaces: InterfacesFile) -> list[Refusal]:
    """Each side of a fit whose lower deviation exceeds its upper: its limits are no interval, and a press fit read by
    them would explain a depth no part has. The schema can't order two fields, so the loader holds it."""
    found = []
    for if_id, interface in interfaces.root.items():
        limits = interface.fit.limits if interface.fit is not None else None
        for name in ("a", "b"):
            side = getattr(limits, name, None) if limits is not None else None
            if side is not None and not side.lower_mm <= side.upper_mm:
                message = (
                    f"{if_id}: side {name}'s lower deviation {side.lower_mm:g} mm exceeds its upper "
                    f"{side.upper_mm:g} mm, so its limits are no interval"
                )
                action = (
                    f"Swap lower_mm and upper_mm of {if_id}'s side {name}, or correct the one that is wrong."
                )
                found.append(Refusal(LIMITS_UNORDERED, f"/{if_id}/fit/limits/{name}", message, action))
    return found


PART = FileKind(CONTRACTS + "part.schema.json", PartFile)
REQUIREMENTS = FileKind(CONTRACTS + "requirements.schema.json", RequirementsFile)
MATERIALS = FileKind(CONTRACTS + "materials.schema.json", MaterialsFile)
INTERFACES = FileKind(CONTRACTS + "interfaces.schema.json", InterfacesFile, _unordered_limits)
MACHINES = FileKind(CONTRACTS + "machines.schema.json", ProjectMachines)
FLOW = FileKind(CONTRACTS + "flow.schema.json", FlowFile)
ASSEMBLY = FileKind(CONTRACTS + "assembly.schema.json", AssemblyFile)
DECISION = FileKind(CONTRACTS + "decision.schema.json", DecisionFile)

REQUIREMENTS_FILE = "requirements.toml"
MATERIALS_FILE = "materials.toml"
INTERFACES_FILE = "interfaces.toml"
MACHINES_FILE = "machines.toml"
FLOW_FILE = "flow.toml"
DECISIONS_DIR = "decisions"


def part_file(pn: str) -> str:
    """Where the part ``pn`` is, relative to the project folder."""
    return f"parts/{pn}/part.toml"


@dataclass(frozen=True)
class Loaded[T]:
    """What a loader found in one file. ``model`` is set only when the file is valid; ``document`` when it parsed;
    ``findings`` is empty only when the file is valid. ``body`` is a decision's Markdown, ``None`` for a file that
    has none. A loader of several files, the assembly, also gives ``documents``: what each file parsed to, by path,
    kept whole when the files don't merge into one document, so no parsed value is lost to a collision."""

    path: str
    document: dict[str, Any] | None
    model: T | None
    findings: tuple[Finding, ...] = ()
    body: str | None = None
    documents: Mapping[str, dict[str, Any]] = field(default_factory=dict)


def load_toml[T: BaseModel](root: Path, relative: str, kind: FileKind[T]) -> Loaded[T]:
    """The file ``relative`` below ``root`` as ``kind``."""
    text = read_text(root, relative)
    if isinstance(text, Finding):
        return Loaded(relative, None, None, (text,))
    return judge(relative, text, kind)


def load_part(root: Path, pn: str) -> Loaded[PartFile]:
    return load_toml(root, part_file(pn), PART)


def load_requirements(root: Path) -> Loaded[RequirementsFile]:
    return load_toml(root, REQUIREMENTS_FILE, REQUIREMENTS)


def load_materials(root: Path) -> Loaded[MaterialsFile]:
    return load_toml(root, MATERIALS_FILE, MATERIALS)


def load_interfaces(root: Path) -> Loaded[InterfacesFile]:
    return load_toml(root, INTERFACES_FILE, INTERFACES)


def load_machines(root: Path) -> Loaded[ProjectMachines]:
    return load_toml(root, MACHINES_FILE, MACHINES)


def load_flow(root: Path) -> Loaded[FlowFile]:
    return load_toml(root, FLOW_FILE, FLOW)


def load_decision(root: Path, relative: str) -> Loaded[DecisionFile]:
    """The decision file ``relative``, its front matter as a ``DecisionFile`` and its Markdown as ``body``."""
    text = read_text(root, relative)
    if isinstance(text, Finding):
        return Loaded(relative, None, None, (text,))
    return parse_decision(relative, text)


def parse_decision(relative: str, text: str) -> Loaded[DecisionFile]:
    """The text ``text`` of the decision file ``relative``, as :func:`load_decision` reads it."""
    match = FRONT_MATTER.match(text)
    if match is None:
        refusal = error(
            SAVE_INVALID,
            relative,
            f"{relative} has no TOML front matter between +++ lines at the top of the file",
            line=1,
            column=1,
        )
        return Loaded(relative, None, None, (refusal,))
    return judge(relative, match["front"], DECISION, line_offset=1, body=match["body"])


def judge[T: BaseModel](
    path: str, text: str, kind: FileKind[T], *, line_offset: int = 0, body: str | None = None
) -> Loaded[T]:
    """The TOML ``text`` of the file ``path`` as ``kind``. ``line_offset`` is the number of file lines above
    ``text``, so a finding names the line in the file."""
    parsed = parse_toml(path, text, line_offset=line_offset)
    if isinstance(parsed, Finding):
        return Loaded(path, None, None, (parsed,), body)
    if depth_over(parsed, MAX_DEPTH) > MAX_DEPTH:
        return Loaded(path, parsed, None, (too_deep_finding(path),), body)
    breaks = _contract_violations(path, kind, parsed)
    if breaks:
        positions = key_positions(text)
        found = tuple(
            each
            if isinstance(each, Finding)
            else _violation_finding(path, each, parsed, positions, line_offset)
            for each in breaks
        )
        return Loaded(path, parsed, None, found, body)
    try:
        model = kind.model.model_validate(parsed)
    except ValidationError as refusal:
        # The schema accepts what the model refuses: a gap in the contract, kept as a finding so the load goes on.
        return Loaded(path, parsed, None, _model_findings(path, refusal), body)
    refused = kind.rules(model) if kind.rules is not None else []
    if refused:
        positions = key_positions(text)
        found = tuple(_refusal_finding(path, each, parsed, positions, line_offset) for each in refused)
        return Loaded(path, parsed, None, found, body)
    return Loaded(path, parsed, model, (), body)


def _refusal_finding(
    path: str,
    refusal: Refusal,
    document: dict[str, Any],
    positions: dict[KeyPath, Position],
    line_offset: int,
) -> Finding:
    found = locate(positions, key_path(document, refusal.pointer))
    return error(
        refusal.code,
        path,
        f"{refusal.pointer}: {refusal.message}",
        pointer=refusal.pointer,
        line=None if found is None else found.line + line_offset,
        column=None if found is None else found.column,
        action=refusal.action,
    )


def too_deep_finding(path: str) -> Finding:
    """The one finding of a document nested past ``MAX_DEPTH``. It is judged no further and its keys aren't indexed
    for lines: the index of a deep header grows with the square of its depth, which the cap on size doesn't bound."""
    return error(
        RECORD_SCHEMA,
        path,
        f"{path} nests tables or arrays deeper than {MAX_DEPTH} levels, so it isn't checked",
        pointer="",
    )


def _contract_violations(
    path: str, kind: FileKind[Any], document: dict[str, Any]
) -> list[ContractViolation | Finding]:
    """What the contract says is wrong with ``document``. A loader never raises, so an engine error is one finding at the
    file (the engine once raised on an empty key under a ``propertyNames`` rule)."""
    try:
        return list(violations(kind.schema_id, document))
    except Exception as refusal:  # noqa: BLE001 - the engine's own errors are not a stable set
        message = f"{path} can't be judged against its contract ({type(refusal).__name__}), so it isn't valid"
        return [error(RECORD_SCHEMA, path, message, pointer="")]


def _violation_finding(
    path: str,
    violation: ContractViolation,
    document: dict[str, Any],
    positions: dict[KeyPath, Position],
    line_offset: int,
) -> Finding:
    found = locate(positions, key_path(document, violation.pointer))
    return error(
        RECORD_SCHEMA,
        path,
        f"{violation.pointer or '/'}: {described(violation)}",
        pointer=violation.pointer,
        line=None if found is None else found.line + line_offset,
        column=None if found is None else found.column,
    )


def _model_findings(path: str, refusal: ValidationError) -> tuple[Finding, ...]:
    return tuple(
        error(
            RECORD_SCHEMA,
            path,
            f"{pointer(*each['loc']) or '/'}: {each['msg']}",
            pointer=pointer(*each["loc"]),
        )
        for each in refusal.errors(include_input=False, include_url=False, include_context=False)
    )


def key_path(document: Any, json_pointer: str) -> KeyPath:
    """The key path in ``document`` of ``json_pointer``: an index where the document holds a list, else a key. It
    stops at the last step the document has."""
    steps: list[str | int] = []
    node: Any = document
    for token in json_pointer.split("/")[1:]:
        key = token.replace("~1", "/").replace("~0", "~")
        try:
            step: str | int = int(key) if isinstance(node, list) else key
            node = _child(node, step)
        except (KeyError, IndexError, ValueError, TypeError):
            break
        steps.append(step)
    return tuple(steps)


def _child(node: Any, step: str | int) -> Any:
    return node[step]
